"""Persona traits (P23): what one regional audience rewarded and punished in the window.

Pure functions over `SourceData` (persona_source) after the signal pass (persona_signals):
nothing here reads a database or calls a model, so every trait is testable on hand-made rows.

Conventions, for every trait:

- Two targets, always separate: **rating** (P22 truth order) and **hit** (hit_flop_avg mapped by
  `truth.hit_values`). Every effect is computed for both.
- An effect is the group mean minus the persona's base rate, **shrunk** towards 0 for small n:
  `delta = (mean - base) · n / (n + k)`. Below the minimum count it is `not_enough_data` and has
  no number.
- `flat` treats the window evenly; `weighted` applies the recency half-life (and its shrinkage
  uses the effective n, (Σw)² / Σw²). Composite personas weight each language by its market size
  in both. Films flagged for rating-side bombing count at a lower weight in rating traits.
- Each trait stores its inputs (n, means, base), and a short rationale.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

from amm.services.persona_reception import fanbase, reception
from amm.services.persona_signals import (
    FanWarResult,
    Gazetteer,
    composite_weights,
    film_in,
    is_big,
    membership,
    recency_weight,
    sign,
)
from amm.services.persona_source import Film, Post, RoleHistory, SourceData, truth
from amm.taxonomy.personas import Persona, PersonaTaxonomy

NED = "not_enough_data"
ARCHETYPE_MEMBER = 0.3


def _r(x: float | None, nd: int = 3) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def wmean(vals: Sequence[float], ws: Sequence[float]) -> float | None:
    tw = float(sum(ws))
    if not vals or tw <= 0:
        return None
    return float(sum(v * w for v, w in zip(vals, ws, strict=True)) / tw)


def n_eff(ws: Sequence[float]) -> float:
    s2 = float(sum(w * w for w in ws))
    return float(sum(ws)) ** 2 / s2 if s2 > 0 else 0.0


def shrink(delta: float | None, n: float, k: float) -> float | None:
    """Shrink an effect towards 0: delta · n / (n + k)."""
    if delta is None:
        return None
    return delta * n / (n + k) if n + k > 0 else 0.0


# --------------------------------------------------------------------------------------------
# Film rows (one per persona film, with its weights)
# --------------------------------------------------------------------------------------------
@dataclass
class FilmRow:
    film: Film
    rating: float | None
    rating_source: str | None
    hit: float | None
    wc: float  # composite (language market) weight
    wr: float  # recency weight
    wb: float  # rating-bombing weight (rating traits only)

    def w(self, target: str, weighted: bool) -> float:
        base = self.wc * (self.wb if target == "rating" else 1.0)
        return base * (self.wr if weighted else 1.0)

    def value(self, target: str) -> float | None:
        return self.rating if target == "rating" else self.hit


@dataclass
class Base:
    rating_mean: float | None
    rating_mean_w: float | None
    rating_sd: float
    hit_rate: float | None
    hit_rate_w: float | None
    hit_sd: float
    sent_net: float | None
    sent_net_w: float | None
    sent_sd: float

    def get(self, target: str, weighted: bool) -> float | None:
        if target == "rating":
            return self.rating_mean_w if weighted else self.rating_mean
        if target == "hit":
            return self.hit_rate_w if weighted else self.hit_rate
        return self.sent_net_w if weighted else self.sent_net

    def sd(self, target: str) -> float:
        return {"rating": self.rating_sd, "hit": self.hit_sd}.get(target, self.sent_sd)


def film_effect(
    rows: Sequence[FilmRow], base: Base, target: str, k: float, min_n: int
) -> dict[str, Any]:
    """The group's effect on one target, flat and recency-weighted, shrunk."""
    have = [r for r in rows if r.value(target) is not None]
    n = len(have)
    out: dict[str, Any] = {"n": n}
    if n < min_n:
        out["status"] = NED
        return out
    vals = [float(r.value(target)) for r in have]  # type: ignore[arg-type]
    for weighted, key in ((False, "flat"), (True, "weighted")):
        ws = [r.w(target, weighted) for r in have]
        m = wmean(vals, ws)
        b = base.get(target, weighted)
        raw = None if m is None or b is None else m - b
        ne = n if not weighted else n_eff(ws)
        out[key] = {
            "mean": _r(m),
            "base": _r(b),
            "raw_delta": _r(raw),
            "delta": _r(shrink(raw, ne, k)),
            "n_eff": _r(ne, 1),
        }
    out["delta"] = out["weighted"]["delta"]
    # enough films in the group, but the persona itself has too few for a base rate
    out["status"] = "ok" if out["delta"] is not None else NED
    return out


# --------------------------------------------------------------------------------------------
# Post stats
# --------------------------------------------------------------------------------------------
@dataclass
class PostRow:
    post: Post
    w: float  # composite x recency
    wc: float


def post_stats(rows: Sequence[PostRow], base: Base | None, k: float, min_n: int) -> dict[str, Any]:
    """Opinion-post counts and net sentiment (positive - negative over labelled posts)."""
    lab = [r for r in rows if r.post.polarity is not None]
    pos = sum(1 for r in lab if sign(r.post.polarity) > 0)
    neg = sum(1 for r in lab if sign(r.post.polarity) < 0)
    out: dict[str, Any] = {
        "posts": len(rows),
        "labelled": len(lab),
        "positive": pos,
        "negative": neg,
        "neutral": len(lab) - pos - neg,
    }
    if len(lab) < min_n:
        out["status"] = NED
        return out
    s = [float(sign(r.post.polarity)) for r in lab]
    for weighted, key in ((False, "flat"), (True, "weighted")):
        ws = [r.w if weighted else r.wc for r in lab]
        net = wmean(s, ws)
        b = base.get("sentiment", weighted) if base else None
        raw = None if net is None or b is None else net - b
        ne = n_eff(ws) if weighted else len(lab)
        out[key] = {
            "net": _r(net),
            "base": _r(b),
            "raw_delta": _r(raw),
            "delta": _r(shrink(raw, ne, k)),
            "positive_share": _r(wmean([1.0 if v > 0 else 0.0 for v in s], ws)),
        }
    out["status"] = "ok"
    out["net"] = out["weighted"]["net"]
    out["delta"] = out["weighted"]["delta"]
    return out


# --------------------------------------------------------------------------------------------
# The context a persona's traits are computed in
# --------------------------------------------------------------------------------------------
@dataclass
class Ctx:
    tax: PersonaTaxonomy
    persona: Persona
    data: SourceData
    gaz: Gazetteer
    films: list[FilmRow]
    home: list[PostRow]  # opinion posts about the persona's films
    cross: list[PostRow]  # opinion posts from its regions about other languages' films
    fans: list[PostRow]  # fan posts (home)
    member_posts: list[Post]  # every home / cross candidate (any kind)
    base: Base
    fanwar: FanWarResult
    bombing: dict[str, dict[str, Any]]
    clash: dict[str, list[str]]
    roles: dict[str, RoleHistory]
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def as_of(self) -> date:
        return self.data.as_of

    def trend_cut(self) -> date:
        return self.as_of - timedelta(days=int(self.tax.recency.trend_months * 30.4375))


def build_ctx(
    tax: PersonaTaxonomy,
    persona: Persona,
    data: SourceData,
    gaz: Gazetteer,
    fanwar: FanWarResult,
    bombing: dict[str, dict[str, Any]],
    clash: dict[str, list[str]],
) -> Ctx:
    """Films in the window (release < as_of: the leakage guard), posts by membership, weights."""
    hl = tax.recency.half_life_months
    lw = tax.language_weights(persona)
    films = [
        f for f in data.films if film_in(f, persona) and data.window_start <= f.release < data.as_of
    ]
    wcs = composite_weights(films, lambda f: f.language, lw)
    rows: list[FilmRow] = []
    for f, wc in zip(films, wcs, strict=True):
        r, src = truth(f, tax)
        hit = tax.truth.hit_values.get(f.hit_label or "")
        wb = tax.rating_bombing.weight if f.key in bombing else 1.0
        rows.append(FilmRow(f, r, src, hit, wc, recency_weight(f.release, data.as_of, hl), wb))
    member = [p for p in data.posts if membership(p, persona) is not None]
    home_all = [p for p in member if membership(p, persona) == "home"]
    pcw = composite_weights(home_all, lambda p: p.language, lw)
    wc_of = {p.uid: w for p, w in zip(home_all, pcw, strict=True)}

    def prow(p: Post) -> PostRow:
        wc = wc_of.get(p.uid, 1.0)
        return PostRow(p, wc * recency_weight(p.at, data.as_of, hl), wc)

    home = [prow(p) for p in home_all if p.kind == "opinion"]
    fans = [prow(p) for p in home_all if p.kind == "fan"]
    cross = [prow(p) for p in member if p.kind == "opinion" and membership(p, persona) == "cross"]

    def _base_of(target: str) -> tuple[float | None, float | None, float]:
        have = [r for r in rows if r.value(target) is not None]
        if len(have) < tax.min_counts.persona_films:
            return None, None, 1.0
        vals = [float(r.value(target)) for r in have]  # type: ignore[arg-type]
        m = wmean(vals, [r.w(target, False) for r in have])
        mw = wmean(vals, [r.w(target, True) for r in have])
        sd = float(np.std(vals)) or 1.0
        return m, mw, sd

    rm, rmw, rsd = _base_of("rating")
    hm, hmw, hsd = _base_of("hit")
    lab = [r for r in home if r.post.polarity is not None]
    s = [float(sign(r.post.polarity)) for r in lab]
    base = Base(
        rm,
        rmw,
        rsd,
        hm,
        hmw,
        hsd,
        wmean(s, [r.wc for r in lab]) if s else None,
        wmean(s, [r.w for r in lab]) if s else None,
        float(np.std(s)) if len(s) > 1 and np.std(s) > 0 else 1.0,
    )
    return Ctx(
        tax,
        persona,
        data,
        gaz,
        rows,
        home,
        cross,
        fans,
        member,
        base,
        fanwar,
        bombing,
        clash,
        data.roles,
    )


# --------------------------------------------------------------------------------------------
# Base rate
# --------------------------------------------------------------------------------------------
def base_trait(c: Ctx) -> dict[str, Any]:
    rated = [r for r in c.films if r.rating is not None]
    hits = [r for r in c.films if r.film.hit_label]
    labels = Counter(r.film.hit_label for r in hits)
    vals = [float(r.rating) for r in rated]  # type: ignore[arg-type]
    enough = len(rated) >= c.tax.min_counts.persona_films
    return {
        "rating": {
            "n": len(rated),
            "status": "ok" if enough else NED,
            "flat": _r(c.base.rating_mean),
            "weighted": _r(c.base.rating_mean_w),
            "sd": _r(c.base.rating_sd) if enough else None,
            "median": _r(float(np.median(vals))) if vals else None,
            "p25": _r(float(np.percentile(vals, 25))) if vals else None,
            "p75": _r(float(np.percentile(vals, 75))) if vals else None,
            "sources": dict(Counter(r.rating_source for r in rated)),
            "bombing_downweighted": sum(1 for r in rated if r.wb < 1),
        },
        "hit": {
            "n": len(hits),
            "status": "ok" if len(hits) >= c.tax.min_counts.persona_films else NED,
            "flat": _r(c.base.hit_rate),
            "weighted": _r(c.base.hit_rate_w),
            "shares": {
                k: _r(labels.get(k, 0) / len(hits)) if hits else None
                for k in ("hit", "avg", "flop")
            },
            "counts": {k: labels.get(k, 0) for k in ("hit", "avg", "flop")},
        },
        "sentiment": {
            "n": sum(1 for r in c.home if r.post.polarity is not None),
            "flat": _r(c.base.sent_net),
            "weighted": _r(c.base.sent_net_w),
        },
        "rationale": (
            f"{len(rated)} rated films (mean {_fmt(c.base.rating_mean)}, recency-weighted "
            f"{_fmt(c.base.rating_mean_w)}); {len(hits)} with a hit label "
            f"({labels.get('hit', 0)} hit, {labels.get('avg', 0)} average, "
            f"{labels.get('flop', 0)} flop)."
        ),
    }


def _fmt(x: float | None, nd: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{nd}f}"


# --------------------------------------------------------------------------------------------
# Generic grouped film effects (genres, format levels, clashes)
# --------------------------------------------------------------------------------------------
def group_effects(
    c: Ctx, key_of: Callable[[Film], Iterable[str]], min_n: int | None = None
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[FilmRow]] = defaultdict(list)
    for r in c.films:
        for k in key_of(r.film):
            groups[k].append(r)
    fk = c.tax.shrinkage.films_k
    mn = min_n or c.tax.min_counts.films
    out = {}
    for g, rows in groups.items():
        out[g] = {
            "films": len(rows),
            "rating": film_effect(rows, c.base, "rating", fk, mn),
            "hit": film_effect(rows, c.base, "hit", fk, mn),
        }
    return out


def _effect_text(label: str, e: dict[str, Any]) -> str:
    parts = []
    for t, unit in (("rating", "rating points"), ("hit", "hit rate")):
        x = e[t]
        if x.get("status") != "ok":
            parts.append(f"{t}: not enough data ({x['n']} films)")
            continue
        d = x["weighted"]["delta"]
        if t == "hit":
            parts.append(
                f"hit rate {x['weighted']['mean']:.0%} vs {x['weighted']['base']:.0%} "
                f"({d * 100:+.0f} pts, n={x['n']})"
            )
        else:
            parts.append(
                f"mean {x['weighted']['mean']:.2f} vs {x['weighted']['base']:.2f} "
                f"({d:+.2f} {unit}, n={x['n']})"
            )
    return f"{label}: " + "; ".join(parts) + "."


def genre_traits(c: Ctx) -> dict[str, Any]:
    eff = group_effects(c, lambda f: f.genres)
    cut = c.trend_cut()
    total = len(c.films) or 1
    # posts per genre (through the linked film's genre)
    by_genre: dict[str, list[PostRow]] = defaultdict(list)
    for r in c.home:
        for g in r.post.genres:
            by_genre[g].append(r)
    pk = c.tax.shrinkage.posts_k
    rows = []
    for g, e in eff.items():
        fs = [r.film for r in c.films if g in r.film.genres]
        recent = sum(1 for f in fs if f.release >= cut)
        posts = post_stats(by_genre.get(g, []), c.base, pk, c.tax.min_counts.posts)
        rows.append(
            {
                "key": f"genre:{g}",
                "genre": g,
                **e,
                "volume": {
                    "films": len(fs),
                    "share": _r(len(fs) / total),
                    "last_12m": recent,
                    "earlier": len(fs) - recent,
                },
                "posts": posts,
                "rationale": _effect_text(g, e)
                + f" {len(fs)} releases in the window"
                + f" ({len(fs) / total:.0%} of the persona's films)",
            }
        )
    rows.sort(key=lambda x: -x["films"])
    for g, ps in by_genre.items():  # genres only known from posts (tracked releases)
        if g not in eff:
            rows.append(
                {
                    "key": f"genre:{g}",
                    "genre": g,
                    "films": 0,
                    "rating": {"n": 0, "status": NED},
                    "hit": {"n": 0, "status": NED},
                    "volume": {"films": 0, "share": 0.0, "last_12m": 0, "earlier": 0},
                    "posts": post_stats(ps, c.base, pk, c.tax.min_counts.posts),
                    "rationale": f"{g}: no rated film in the window; post sentiment only.",
                }
            )
    return {"genres": rows}


def genre_pairs(c: Ctx) -> list[dict[str, Any]]:
    def pairs(f: Film) -> list[str]:
        gs = sorted(set(f.genres))
        return [f"{a}-{b}".lower() for i, a in enumerate(gs) for b in gs[i + 1 :]]

    eff = group_effects(c, pairs, c.tax.traits.min_genre_pair_films)
    return [
        {"key": f"pair:{k}", "label": k, **e, "rationale": _effect_text(k, e)}
        for k, e in sorted(eff.items(), key=lambda kv: -kv[1]["films"])
        if e["films"] >= c.tax.traits.min_genre_pair_films
    ]


def archetype_traits(
    c: Ctx, tags_of: Callable[[str], list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Effects by film archetype (P24 tags). A film counts for every archetype that holds at least
    `ARCHETYPE_MEMBER` of its weight."""

    def ids(f: Film) -> list[str]:
        return [t["id"] for t in tags_of(f.key) if t["weight"] >= ARCHETYPE_MEMBER]

    return [
        {"key": f"archetype:{k}", "id": k, **e, "rationale": _effect_text(k.replace("_", " "), e)}
        for k, e in sorted(group_effects(c, ids).items(), key=lambda kv: -kv[1]["films"])
    ]


def format_traits(c: Ctx) -> dict[str, Any]:
    t = c.tax.traits

    def runtime(f: Film) -> list[str]:
        if not f.runtime:
            return []
        return [lab for lo, hi, lab in t.runtime_bands if lo <= f.runtime < hi]

    defs: dict[str, tuple[str, Callable[[Film], list[str]]]] = {
        "runtime": ("Runtime", runtime),
        "songs": (
            "Songs released before the film",
            lambda f: [] if f.has_songs is None else ["with songs" if f.has_songs else "no songs"],
        ),
        "certificate": ("Certificate", lambda f: [f.cbfc] if f.cbfc else []),
        "remake": (
            "Remake",
            lambda f: [] if f.remake is None else ["remake" if f.remake else "original"],
        ),
        "release_timing": (
            "Release timing",
            lambda f: (
                []
                if not f.event_type
                else ["festival / holiday" if f.event_type in t.festival_event_types else "regular"]
            ),
        ),
    }
    out: dict[str, Any] = {}
    for key, (label, fn) in defs.items():
        eff = group_effects(c, fn)
        out[key] = {
            "label": label,
            "levels": [
                {
                    "key": f"{key}:{lvl}",
                    "level": lvl,
                    **e,
                    "rationale": _effect_text(f"{label}: {lvl}", e),
                }
                for lvl, e in sorted(eff.items(), key=lambda kv: -kv[1]["films"])
            ],
        }
    return out


def clash_traits(c: Ctx) -> dict[str, Any]:
    def k(f: Film) -> list[str]:
        return ["clash" if c.clash.get(f.key) else "no clash"]

    eff = group_effects(c, k)
    films = [
        {
            "film": r.film.title,
            "release": r.film.release.isoformat(),
            "with": c.clash[r.film.key],
            "big": is_big(r.film, c.tax),
            "rating": r.rating,
            "hit_label": r.film.hit_label,
        }
        for r in c.films
        if c.clash.get(r.film.key)
    ]
    cl = c.tax.traits.clash
    return {
        "definition": f"another film with budget ≥ ${cl.min_budget_usd:,.0f} "
        f"or ≥ {cl.min_screens} screens "
        f"in the same language within ±{cl.days} days",
        "levels": [
            {"key": f"release:{lvl}", "level": lvl, **e, "rationale": _effect_text(lvl, e)}
            for lvl, e in eff.items()
        ],
        "films": films,
    }


# --------------------------------------------------------------------------------------------
# Likes / dislikes per target, and where rating and hit disagree
# --------------------------------------------------------------------------------------------
def taste_candidates(traits: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for g in traits["genres"]:
        if g["films"]:
            out.append(
                {
                    "key": g["key"],
                    "label": g["genre"],
                    "kind": "genre",
                    "rating": g["rating"],
                    "hit": g["hit"],
                    "rationale": g["rationale"],
                }
            )
    for p in traits["genre_pairs"]:
        out.append(
            {
                "key": p["key"],
                "label": p["label"],
                "kind": "genre_pair",
                "rating": p["rating"],
                "hit": p["hit"],
                "rationale": p["rationale"],
            }
        )
    for fk, f in traits["format"].items():
        for lv in f["levels"]:
            out.append(
                {
                    "key": lv["key"],
                    "label": f"{f['label']}: {lv['level']}",
                    "kind": fk,
                    "rating": lv["rating"],
                    "hit": lv["hit"],
                    "rationale": lv["rationale"],
                }
            )
    for lv in traits["release_context"]["levels"]:
        out.append(
            {
                "key": lv["key"],
                "label": f"Release: {lv['level']}",
                "kind": "release",
                "rating": lv["rating"],
                "hit": lv["hit"],
                "rationale": lv["rationale"],
            }
        )
    return out


def likes_dislikes(cands: list[dict[str, Any]], top_n: int) -> dict[str, Any]:
    likes: dict[str, list[dict[str, Any]]] = {}
    dislikes: dict[str, list[dict[str, Any]]] = {}
    for t in ("rating", "hit"):
        ok = [x for x in cands if x[t].get("status") == "ok" and x[t]["delta"] is not None]
        ranked = sorted(ok, key=lambda x: -x[t]["delta"])

        def item(x: dict[str, Any], t: str = t) -> dict[str, Any]:
            e = x[t]
            return {
                "key": x["key"],
                "label": x["label"],
                "kind": x["kind"],
                "target": t,
                "delta": e["delta"],
                "delta_flat": e["flat"]["delta"],
                "n": e["n"],
                "mean": e["weighted"]["mean"],
                "base": e["weighted"]["base"],
                "evidence": x["rationale"],
            }

        likes[t] = [item(x) for x in ranked if x[t]["delta"] > 0][:top_n]
        dislikes[t] = [item(x) for x in reversed(ranked) if x[t]["delta"] < 0][:top_n]
    return {"likes": likes, "dislikes": dislikes}


def disagreements(cands: list[dict[str, Any]], base: Base, z: float) -> list[dict[str, Any]]:
    out = []
    for x in cands:
        r, h = x["rating"], x["hit"]
        if r.get("status") != "ok" or h.get("status") != "ok":
            continue
        zr, zh = r["delta"] / base.rating_sd, h["delta"] / base.hit_sd
        if abs(zr) >= z and abs(zh) >= z and (zr > 0) != (zh > 0):
            text = (
                "rewarded at the box office, not in ratings"
                if zh > 0
                else "rated well, not rewarded at the box office"
            )
            out.append(
                {
                    "key": x["key"],
                    "label": x["label"],
                    "kind": x["kind"],
                    "rating_delta": r["delta"],
                    "hit_delta": h["delta"],
                    "rating_z": _r(zr),
                    "hit_z": _r(zh),
                    "n_rating": r["n"],
                    "n_hit": h["n"],
                    "text": f"{x['label']}: {text} (rating {r['delta']:+.2f}, "
                    f"hit rate {h['delta'] * 100:+.0f} pts).",
                }
            )
    out.sort(key=lambda d: -(abs(d["rating_z"]) + abs(d["hit_z"])))
    return out


# --------------------------------------------------------------------------------------------
# People: heroes, directors, music directors, supporting cast
# --------------------------------------------------------------------------------------------
ROLE_OF = {
    "heroes": "lead",
    "directors": "director",
    "music_directors": "music_director",
    "supporting": "supporting",
}


def _films_by_person(c: Ctx, role: str) -> dict[str, list[FilmRow]]:
    """name → the films they did in this role, release order."""
    out: dict[str, list[FilmRow]] = defaultdict(list)
    for r in c.films:
        f = r.film
        names = {
            "lead": f.leads,
            "director": [f.director] if f.director else [],
            "music_director": [f.music_director] if f.music_director else [],
        }.get(role) or ([n for n, _ in f.supporting] if role == "supporting" else [])
        for n in dict.fromkeys(names):
            out[n].append(r)
    return out


def person_row(
    c: Ctx,
    role: str,
    name: str,
    films: list[FilmRow],
    posts: list[PostRow],
    fan_n: int,
    min_films: int,
    min_posts: int,
) -> dict[str, Any]:
    t = c.tax
    k, pk = t.shrinkage.films_k, t.shrinkage.posts_k
    rating = film_effect(films, c.base, "rating", k, min_films)
    hit = film_effect(films, c.base, "hit", k, min_films)
    sent = post_stats(posts, c.base, pk, min_posts)
    cut = c.trend_cut()
    rec_p = [r for r in posts if r.post.at.date() >= cut]
    old_p = [r for r in posts if r.post.at.date() < cut]
    tr_recent = post_stats(rec_p, c.base, pk, max(3, min_posts // 2))
    tr_old = post_stats(old_p, c.base, pk, max(3, min_posts // 2))
    rec_f = [float(r.rating) for r in films if r.rating is not None and r.film.release >= cut]
    old_f = [float(r.rating) for r in films if r.rating is not None and r.film.release < cut]
    comps: dict[str, float] = {}
    if rating.get("status") == "ok":
        comps["rating"] = rating["delta"] / c.base.rating_sd
    if hit.get("status") == "ok":
        comps["hit"] = hit["delta"] / c.base.hit_sd
    if sent.get("status") == "ok" and sent["delta"] is not None:
        comps["sentiment"] = sent["delta"] / c.base.sent_sd
    sw: dict[str, float] = {str(k_): v for k_, v in t.traits.support_weights.items()}
    support = (
        sum(sw[k_] * v for k_, v in comps.items()) / sum(sw[k_] for k_ in comps) if comps else None
    )
    rivals = c.fanwar.rival.get(name, []) if role == "lead" else []
    status = "ok" if comps else NED
    trend = {
        "posts_last_12m": len(rec_p),
        "posts_earlier": len(old_p),
        "net_last_12m": tr_recent.get("net"),
        "net_earlier": tr_old.get("net"),
        "rating_last_12m": _r(float(np.mean(rec_f))) if rec_f else None,
        "rating_earlier": _r(float(np.mean(old_f))) if old_f else None,
    }
    if trend["net_last_12m"] is not None and trend["net_earlier"] is not None:
        trend["net_change"] = _r(trend["net_last_12m"] - trend["net_earlier"])
    row: dict[str, Any] = {
        "key": f"{role}:{name}",
        "name": name,
        "films": len(films),
        "titles": [r.film.title for r in films][-6:],
        "mean_rating": rating.get("flat", {}).get("mean") if rating.get("status") == "ok" else None,
        "hit_rate": hit.get("flat", {}).get("mean") if hit.get("status") == "ok" else None,
        "rating": rating,
        "hit": hit,
        "opinion_posts": sent["posts"],
        "positive": sent["positive"],
        "negative": sent["negative"],
        "net_sentiment": sent.get("net"),
        "sentiment": sent,
        "fandom_posts": fan_n,
        "rival_fan_negativity": len(rivals),
        "rival_fandoms": dict(c.fanwar.rival_of.get(name, Counter()).most_common(3))
        if role == "lead"
        else {},
        "trend": trend,
        "support": _r(support),
        "components": {k_: _r(v) for k_, v in comps.items()},
        "status": status,
    }
    bits = [f"{len(films)} films"]
    if rating.get("status") == "ok":
        bits.append(f"rating {rating['delta']:+.2f} vs base")
    if hit.get("status") == "ok":
        bits.append(f"hit rate {hit['delta'] * 100:+.0f} pts")
    bits.append(f"{sent['posts']} opinion posts")
    if sent.get("status") == "ok":
        bits.append(f"net sentiment {sent['net']:+.2f}")
    if fan_n:
        bits.append(f"{fan_n} fan posts")
    if rivals:
        bits.append(f"{len(rivals)} rival-fan negative posts kept out")
    row["rationale"] = (
        f"{name}: " + ", ".join(bits) + ("." if status == "ok" else "; not enough data.")
    )
    return row


def entity_sums(rows: Sequence[PostRow]) -> dict[str, list[float]]:
    """Per tracked film: [labelled posts, Σw·sign, Σw, Σw²], so P25 can take a film's own posts
    out of a person's or a language's sentiment when it rates that same film."""
    out: dict[str, list[float]] = {}
    for r in rows:
        if r.post.polarity is None:
            continue
        a = out.setdefault(r.post.entity or "", [0, 0.0, 0.0, 0.0])
        a[0] += 1
        a[1] += r.w * sign(r.post.polarity)
        a[2] += r.w
        a[3] += r.w * r.w
    return {k: [v[0], *(round(x, 4) for x in v[1:])] for k, v in out.items()}


def person_index(row: dict[str, Any], posts: Sequence[PostRow]) -> dict[str, Any]:
    """The part of a person's row a film rating needs. Every person with data has one; the table
    `rows` are cut for display."""

    def short(e: dict[str, Any]) -> dict[str, Any]:
        return {"status": e["status"], "delta": e.get("delta")}

    return {
        "key": row["key"],
        "name": row["name"],
        "support": row["support"],
        "films": row["films"],
        "opinion_posts": row["opinion_posts"],
        "rating": short(row["rating"]),
        "hit": short(row["hit"]),
        "sentiment": short(row["sentiment"]),
        "flags": row.get("flags", []),
        "rationale": row["rationale"],
        "by_entity": entity_sums(posts) if row["sentiment"]["status"] == "ok" else {},
    }


def people_traits(
    c: Ctx, posts: list[PostRow] | None = None, fans: list[PostRow] | None = None
) -> dict[str, Any]:
    t = c.tax
    posts = c.home if posts is None else posts
    fans = c.fans if fans is None else fans
    by_person: dict[str, list[PostRow]] = defaultdict(list)
    for r in posts:
        for n in r.post.people:
            by_person[n].append(r)
    fan_by: Counter[str] = Counter()
    for r in fans:
        for n in r.post.people:
            fan_by[n] += 1
    out: dict[str, Any] = {}
    mc = t.min_counts
    for table, role in ROLE_OF.items():
        names = {n for n, p in c.gaz.people.items() if role in p.roles}
        filmography = _films_by_person(c, role)
        rows = []
        index = []
        hidden = 0
        for n in names:
            films = filmography.get(n, [])
            ps = by_person.get(n, [])
            if not films and not ps and not fan_by.get(n):
                continue
            sup = role == "supporting"
            row = person_row(
                c,
                role,
                n,
                films,
                ps,
                fan_by.get(n, 0),
                mc.supporting_films if sup else mc.person_films,
                mc.supporting_posts if sup else mc.person_posts,
            )
            if role in ("lead", "supporting"):
                row["gender"] = c.data.genders.get(n)
            if role == "lead":
                bill = [r.film.leads.index(n) + 1 for r in films if n in r.film.leads]
                row["best_billing"] = min(bill) if bill else None
            if sup:
                h = c.roles.get(n)
                row["flags"] = h.flags(t) if h else []
                row["role_history"] = (
                    {"films": h.films, "supporting": h.supporting, "comedy": h.comedy}
                    if h
                    else None
                )
                row["billing"] = sorted(
                    {b for r in films for nn, b in r.film.supporting if nn == n}
                )[:3]
            if row["status"] != "ok":
                hidden += 1
                continue
            rows.append(row)
            index.append(person_index(row, ps))
        rows.sort(key=lambda x: (-(x["support"] or -99), -x["opinion_posts"]))

        def top_ok(x: dict[str, Any], role: str = role) -> bool:
            if role == "lead" and x.get("best_billing") not in (1, 2) and x["films"]:
                return False
            return bool(
                x["films"] >= mc.top_person_films or x["opinion_posts"] >= mc.top_person_posts
            )

        top = [x for x in rows if top_ok(x)]
        shown = rows[: t.traits.table_rows]
        if role == "lead":  # heroines keep their own places in the table
            women = [x for x in rows if x.get("gender") == "female"][: t.traits.table_rows]
            others = [x for x in rows if x.get("gender") != "female"][: t.traits.table_rows]
            shown = sorted(
                women + others, key=lambda x: (-(x["support"] or -99), -x["opinion_posts"])
            )
        out[table] = {
            "rows": shown,
            "index": sorted(index, key=lambda x: str(x["name"])),
            "shown": len(shown),
            "with_data": len(rows),
            "not_enough_data": hidden,
            "top": [
                {
                    "key": x["key"],
                    "name": x["name"],
                    "support": x["support"],
                    "films": x["films"],
                    "opinion_posts": x["opinion_posts"],
                    "rationale": x["rationale"],
                }
                for x in top[: t.traits.top_n]
            ],
            "top_rule": f"billed 1st/2nd (heroes) and ≥ {mc.top_person_films} films "
            f"or ≥ {mc.top_person_posts} opinion posts",
        }
    return out


# --------------------------------------------------------------------------------------------
# Cross-language taste
# --------------------------------------------------------------------------------------------
def cross_language(c: Ctx) -> dict[str, Any]:
    t = c.tax
    by_lang: dict[str, list[PostRow]] = defaultdict(list)
    for r in c.cross:
        if r.post.language:
            by_lang[r.post.language].append(r)
    films = {f.key: f for f in c.data.films}
    rows = []
    for lang, ps in sorted(by_lang.items(), key=lambda kv: -len(kv[1])):
        st = post_stats(ps, c.base, t.shrinkage.posts_k, t.min_counts.cross_language_posts)
        ent = Counter(r.post.entity for r in ps if r.post.entity)
        top = []
        for e, n in ent.most_common(5):
            eps = [r for r in ps if r.post.entity == e]
            es = post_stats(eps, c.base, t.shrinkage.posts_k, 5)
            ek = c.data.entities.get(e)
            f = films.get(ek.film_key) if ek and ek.film_key else None
            top.append(
                {
                    "film": e,
                    "posts": n,
                    "net": es.get("net"),
                    "rating": truth(f, t)[0] if f else None,
                    "hit_label": f.hit_label if f else None,
                }
            )
        rows.append(
            {
                "key": f"cross:{lang}",
                "language": lang,
                **st,
                "by_entity": entity_sums(ps) if st.get("status") == "ok" else {},
                "films_talked_about": len(ent),
                "top_films": top,
                "rationale": (
                    f"{st['posts']} opinion posts from this audience's regions about {lang} films"
                    + (
                        f", net {st['net']:+.2f} vs {_fmt(c.base.sent_net_w)} for its own films"
                        if st.get("status") == "ok"
                        else "; not enough data"
                    )
                    + "."
                ),
            }
        )
    # dubbed / pan-India releases: rated films that list this persona's language after another
    dubbed: list[dict[str, Any]] = []
    for f in c.data.films:
        if not (c.data.window_start <= f.release < c.data.as_of):
            continue
        if f.language not in c.persona.languages and set(f.languages[1:]) & set(
            c.persona.languages
        ):
            rt, _ = truth(f, t)
            dubbed.append(
                {
                    "film": f.title,
                    "source_language": f.language,
                    "languages": f.languages,
                    "rating": rt,
                    "hit_label": f.hit_label,
                }
            )
    rd = [float(d["rating"]) for d in dubbed if d["rating"] is not None]
    return {
        "languages": rows,
        "dubbed_releases": dubbed,
        "dubbed_summary": {
            "n": len(dubbed),
            "mean_rating": _r(float(np.mean(rd))) if rd else None,
            "base": _r(c.base.rating_mean),
            "hit_share": _r(sum(1 for d in dubbed if d["hit_label"] == "hit") / len(dubbed))
            if dubbed
            else None,
        },
    }


# --------------------------------------------------------------------------------------------
# Themes, emotions, aspects
# --------------------------------------------------------------------------------------------
def theme_hits(p: Post, tax: PersonaTaxonomy) -> dict[str, str]:
    """theme id → evidence (llm | topic | keyword). Keywords count only for a post the LLM has
    not tagged."""
    out: dict[str, str] = {}
    kw = p.kw.get("themes", [])
    for th in tax.themes:
        if th.id in p.tags.get("themes", []):
            out[th.id] = "llm"
        elif p.topic and p.topic in th.topics:
            out[th.id] = "topic"
        elif not p.tags.get("llm") and th.id in kw:
            out[th.id] = "keyword"
    return out


def post_emotions(p: Post) -> list[str]:
    ems = p.tags.get("emotions") if p.tags.get("llm") else None
    return list(ems) if ems is not None else list(p.kw.get("emotions", []))


def _examples(rows: list[PostRow], k: int) -> list[dict[str, Any]]:
    pos = sorted(
        (r for r in rows if sign(r.post.polarity) > 0 and r.post.text),
        key=lambda r: -r.post.engagement,
    )
    neg = sorted(
        (r for r in rows if sign(r.post.polarity) < 0 and r.post.text),
        key=lambda r: -r.post.engagement,
    )
    out: list[dict[str, Any]] = []
    for i in range(k):
        for src in (pos, neg):
            if len(out) < k and i < len(src):
                out.append(src[i].post.to_example())
    return out


def theme_traits(c: Ctx, posts: list[PostRow] | None = None) -> list[dict[str, Any]]:
    t = c.tax
    posts = c.home if posts is None else posts
    by: dict[str, list[PostRow]] = defaultdict(list)
    how: dict[str, Counter[str]] = defaultdict(Counter)
    for r in posts:
        for tid, ev in theme_hits(r.post, t).items():
            by[tid].append(r)
            how[tid][ev] += 1
    gap = t.traits.theme_reward_gap
    out = []
    for th in t.themes:
        rows = by.get(th.id, [])
        st = post_stats(rows, c.base, t.shrinkage.posts_k, t.min_counts.theme_posts)
        cert = None
        if th.certificates:
            certs = set(th.certificates)

            def certified(f: Film, certs: set[str] = certs) -> list[str]:
                return ["yes"] if f.cbfc in certs else []

            eff = group_effects(c, certified)
            cert = {
                "certificates": th.certificates,
                **eff.get(
                    "yes",
                    {"films": 0, "rating": {"n": 0, "status": NED}, "hit": {"n": 0, "status": NED}},
                ),
            }
        if st.get("status") != "ok":
            verdict, text = (
                NED,
                f"{th.label}: {st['posts']} posts, too few to say how this audience reacts.",
            )
        else:
            d = st["delta"]
            verdict = "rewards" if d >= gap else "punishes" if d <= -gap else "neutral"
            rel = (
                "more positive than"
                if verdict == "rewards"
                else "more negative than"
                if verdict == "punishes"
                else "about as positive as"
            )
            text = (
                f"Posts that bring up {th.label.lower()} are {rel} this audience's average "
                f"(net {st['net']:+.2f} vs {_fmt(c.base.sent_net_w)}, {st['positive']} positive / "
                f"{st['negative']} negative of {st['labelled']} labelled)."
            )
        if cert and cert["rating"].get("status") == "ok":
            text += (
                f" Films certified {'/'.join(th.certificates)}: "
                f"rating {cert['rating']['delta']:+.2f}"
            )
            if cert["hit"].get("status") == "ok":
                text += f", hit rate {cert['hit']['delta'] * 100:+.0f} pts"
            text += f" (n={cert['films']})."
        out.append(
            {
                "key": f"theme:{th.id}",
                "id": th.id,
                "label": th.label,
                "verdict": verdict,
                **st,
                "evidence_sources": dict(how.get(th.id, {})),
                "certificate": cert,
                "examples": _examples(rows, t.traits.examples),
                "rationale": text,
            }
        )
    return out


def emotion_traits(c: Ctx, posts: list[PostRow] | None = None) -> list[dict[str, Any]]:
    t = c.tax
    posts = c.home if posts is None else posts
    by: dict[str, list[PostRow]] = defaultdict(list)
    with_any = 0
    for r in posts:
        ems = post_emotions(r.post)
        with_any += bool(ems)
        for e in ems:
            by[e].append(r)
    out = []
    for e, rows in sorted(by.items(), key=lambda kv: -len(kv[1])):
        st = post_stats(rows, c.base, t.shrinkage.posts_k, t.min_counts.emotion_posts)
        out.append(
            {
                "key": f"emotion:{e}",
                "emotion": e,
                **st,
                "share": _r(len(rows) / with_any) if with_any else None,
                "rationale": f"{len(rows)} posts express {e} "
                f"({len(rows) / with_any:.0%} of posts with an emotion)"
                + (f", net {st['net']:+.2f}" if st.get("status") == "ok" else "")
                + ".",
            }
        )
    return out


def aspect_traits(c: Ctx, posts: list[PostRow] | None = None) -> dict[str, Any]:
    t = c.tax
    posts = c.home if posts is None else posts
    by: dict[str, list[PostRow]] = defaultdict(list)
    for r in posts:
        if r.post.topic:
            by[r.post.topic].append(r)
    tot = sum(len(v) for v in by.values()) or 1
    topics = [
        {
            "key": f"topic:{k}",
            "topic": k,
            "share": _r(len(v) / tot),
            **post_stats(v, c.base, t.shrinkage.posts_k, t.min_counts.posts),
        }
        for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))
    ]
    fb: dict[str, Counter[str]] = defaultdict(Counter)
    films: dict[str, set[str]] = defaultdict(set)
    for f in c.data.feedback:
        if f.language in c.persona.languages:
            fb[f.aspect][f.polarity] += f.post_count
            if f.film:
                films[f.aspect].add(f.film)
    feedback = []
    for a, cnt in sorted(fb.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(cnt.values())
        feedback.append(
            {
                "key": f"aspect:{a}",
                "aspect": a,
                "liked": cnt.get("liked", 0),
                "disliked": cnt.get("disliked", 0),
                "liked_share": _r(cnt.get("liked", 0) / n) if n else None,
                "films": len(films[a]),
            }
        )
    return {"topics": topics, "feedback": feedback}


# --------------------------------------------------------------------------------------------
# Sub-audiences
# --------------------------------------------------------------------------------------------
def segment_traits(c: Ctx) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    t = c.tax
    out: dict[str, Any] = {}
    per_key: dict[str, dict[str, tuple[float, int, str]]] = defaultdict(
        dict
    )  # key → seg → (net, n, label)
    for seg in t.segments:
        rows = [r for r in c.home if seg.id in r.post.segments]
        fans = [r for r in c.fans if seg.id in r.post.segments]
        st = post_stats(rows, c.base, t.shrinkage.posts_k, seg.min_posts)
        block: dict[str, Any] = {
            "id": seg.id,
            "label": seg.label,
            "description": seg.description,
            **st,
        }
        if st.get("status") != "ok":
            block["rationale"] = (
                f"{seg.label}: {st['posts']} opinion posts (needs {seg.min_posts})."
            )
            out[seg.id] = block
            continue
        gen: dict[str, list[PostRow]] = defaultdict(list)
        for r in rows:
            for g in r.post.genres:
                gen[g].append(r)
        genres = []
        for g, ps in gen.items():
            s = post_stats(ps, c.base, t.shrinkage.posts_k, max(5, t.min_counts.posts // 2))
            genres.append({"key": f"genre:{g}", "genre": g, **s})
            if s.get("status") == "ok":
                per_key[f"genre:{g}"][seg.id] = (s["net"], s["labelled"], g)
        genres.sort(key=lambda x: -(x.get("delta") or -9))
        ppl = people_traits(c, rows, fans)
        for r in ppl["heroes"]["rows"]:
            if r["sentiment"].get("status") == "ok":
                per_key[r["key"]][seg.id] = (
                    r["net_sentiment"],
                    r["sentiment"]["labelled"],
                    r["name"],
                )
        themes = theme_traits(c, rows)
        for th in themes:
            if th.get("status") == "ok":
                per_key[th["key"]][seg.id] = (th["net"], th["labelled"], th["label"])
        block |= {
            "genres": genres[: t.traits.table_rows],
            "heroes": ppl["heroes"]["rows"][:15],
            "heroes_index": ppl["heroes"]["index"],
            "themes": themes,
            "emotions": emotion_traits(c, rows)[:8],
            "topics": aspect_traits(c, rows)["topics"][:10],
            "rationale": f"{seg.label}: {st['posts']} opinion posts, net {st['net']:+.2f}.",
        }
        out[seg.id] = block
    splits: list[dict[str, Any]] = []
    agree: list[dict[str, Any]] = []
    gap = t.traits.split_min_gap
    for key, segs in per_key.items():
        if len(segs) < 2:
            continue
        items = sorted(segs.items(), key=lambda kv: kv[1][0])
        lo, hi = items[0], items[-1]
        gp = hi[1][0] - lo[1][0]
        label = next(iter(segs.values()))[2]
        entry = {
            "key": key,
            "label": label,
            "gap": _r(gp),
            "segments": {s: {"net": _r(v[0]), "n": v[1]} for s, v in segs.items()},
        }
        if gp >= gap:
            entry["text"] = (
                f"{label}: {t.segment(hi[0]).label} posts net {hi[1][0]:+.2f} (n={hi[1][1]}) vs "
                f"{t.segment(lo[0]).label} {lo[1][0]:+.2f} (n={lo[1][1]})."
            )
            splits.append(entry)
        elif gp <= gap / 2:
            entry["text"] = f"{label}: every sub-audience with data agrees (within {gp:.2f})."
            agree.append(entry)
    splits.sort(key=lambda x: -float(x["gap"] or 0))
    agree.sort(key=lambda x: -sum(int(v["n"]) for v in x["segments"].values()))
    return out, splits[:20], agree[:20]


# --------------------------------------------------------------------------------------------
# Flags + coverage
# --------------------------------------------------------------------------------------------
def flags_trait(c: Ctx, bursts: list[Any]) -> dict[str, Any]:
    k = c.tax.traits.examples
    member = {p.uid for p in c.member_posts}
    rival_posts = [p for p in c.member_posts if p.kind == "rival"]
    by_hero = []
    for hero, ps in sorted(c.fanwar.rival.items(), key=lambda kv: -len(kv[1])):
        mine = [p for p in ps if p.uid in member]
        if not mine:
            continue
        by_hero.append(
            {
                "hero": hero,
                "kind": c.fanwar.kinds.get(hero, "hero"),
                "posts": len(mine),
                "rival_fandoms": dict(c.fanwar.rival_of.get(hero, Counter()).most_common(3)),
                "examples": [
                    p.to_example()
                    | {
                        "author_fan_of": sorted(
                            h
                            for h, n in c.fanwar.fandom.get(p.author or "", {}).items()
                            if n >= c.tax.fan_war.min_fan_posts
                        )
                    }
                    for p in sorted(mine, key=Post.readable_first_key)[:k]
                ],
            }
        )
    mb = [b for b in bursts if any(p.uid in member for p in b.posts)]
    return {
        "rival_fan": {
            "posts": len(rival_posts),
            "by_hero": by_hero[:20],
            "rule": "negative opinion posts about a hero or film by loyal fans of another one "
            f"(≥ {c.tax.fan_war.min_fan_posts} fan posts for it, fans of at most "
            f"{c.tax.fan_war.max_fandoms} heroes / films)",
        },
        "bursts": {
            "clusters": len(mb),
            "posts": sum(len(b.posts) for b in mb),
            "items": [b.evidence(k) for b in mb[:20]],
            "rule": (
                f"≥ {c.tax.bursts.min_cluster} near-duplicate posts "
                f"(Jaccard ≥ {c.tax.bursts.similarity}) within "
                f"{c.tax.bursts.window_hours:g} h, ≥ {c.tax.bursts.low_history_share:.0%} "
                "by authors with ≤ "
                f"{c.tax.bursts.low_history_max_posts} posts"
            ),
        },
        "rating_bombing": {
            "films": [
                ev for key, ev in c.bombing.items() if any(r.film.key == key for r in c.films)
            ],
            "rule": (
                f"rating_10 ≥ {c.tax.rating_bombing.residual} below the leave-one-out fit on "
                "hit label, revenue/budget "
                "and genuine sentiment, with a vote band "
                f"≥ {c.tax.rating_bombing.vote_band_factor:g}x its budget "
                f"tercile's median; weight {c.tax.rating_bombing.weight} in rating traits"
            ),
        },
    }


def coverage(
    c: Ctx, seg_counts: dict[str, int], link_stats: dict[str, int], tagged: int
) -> dict[str, Any]:
    kinds = Counter(p.kind for p in c.member_posts if membership(p, c.persona) == "home")
    rated = [r for r in c.films if r.rating is not None]
    with_posts = {r.post.film_key for r in c.home if r.post.film_key}
    langs = set(c.persona.languages)
    rows_total = 0
    for tinfo in c.data.counts.get("tables", {}).values():
        rows_total += sum(
            n for lang, n in tinfo.get("rows_by_language", {}).items() if lang in langs
        )
    return {
        "films": len(c.films),
        "rated_films": len(rated),
        "hit_labelled_films": sum(1 for r in c.films if r.hit is not None),
        "rating_sources": dict(Counter(r.rating_source for r in rated)),
        "films_with_posts": len(with_posts & {r.film.key for r in c.films}),
        "share_films_with_posts": _r(len(with_posts & {r.film.key for r in c.films}) / len(c.films))
        if c.films
        else None,
        "post_rows_in_window": rows_total,
        "candidate_posts": sum(kinds.values()),
        "genuine_opinion_posts": len(c.home),
        "opinion_with_text": sum(1 for r in c.home if r.post.text),
        "fan_posts": len(c.fans),
        "cross_language_posts": len(c.cross),
        "excluded": kinds.get("excluded", 0),
        "dropped_invalid": kinds.get("dropped", 0),
        "other": kinds.get("other", 0),
        "fan_war_dropped": kinds.get("rival", 0),
        "burst_dropped": kinds.get("burst", 0),
        "posts_per_segment": {
            s.id: sum(1 for r in c.home if s.id in r.post.segments) for s in c.tax.segments
        },
        "llm_tagged_posts": sum(1 for r in c.home if r.post.tags.get("llm")),
        "llm_tag_pool": tagged,
        "link_methods": link_stats,
        "unresolved_aliases": c.gaz.unresolved_aliases,
        "languages": {
            lang: sum(1 for r in c.films if r.film.language == lang) for lang in c.persona.languages
        },
        "language_weights": c.tax.language_weights(c.persona),
        "note": "Posts mostly cover films tracked from 2026-11 on; rating likes come mostly "
        "from the rated films, "
        "posts supply people, genre and mood signals.",
    }


# --------------------------------------------------------------------------------------------
# Everything
# --------------------------------------------------------------------------------------------
def compute_films(c: Ctx) -> dict[str, Any]:
    """The traits that rest on film metadata and outcomes: all that P25's backtest needs."""
    t = c.tax
    traits: dict[str, Any] = {
        "persona": {
            "id": c.persona.id,
            "label": c.persona.label,
            "languages": c.persona.languages,
            "regions": c.persona.regions,
            "composite": c.persona.composite,
        },
        "as_of": c.as_of.isoformat(),
        "window": {"start": c.data.window_start.isoformat(), "end": c.as_of.isoformat()},
        "recency_half_life_months": t.recency.half_life_months,
        "base": base_trait(c),
    }
    traits |= genre_traits(c)
    traits["genre_pairs"] = genre_pairs(c)
    traits["format"] = format_traits(c)
    traits["release_context"] = clash_traits(c)
    cands = taste_candidates(traits)
    traits |= likes_dislikes(cands, t.traits.top_n)
    traits["rating_vs_hit"] = disagreements(cands, c.base, t.traits.disagreement_z)
    traits["people"] = people_traits(c)
    return traits


def compute(
    c: Ctx, bursts: list[Any], seg_counts: dict[str, int], link_stats: dict[str, int], tagged: int
) -> dict[str, Any]:
    traits = compute_films(c)
    traits["cross_language"] = cross_language(c)
    traits["themes"] = theme_traits(c)
    traits["emotions"] = emotion_traits(c)
    traits["aspects"] = aspect_traits(c)
    traits["reception"] = reception(c)
    traits["fanbase"] = fanbase(c)
    segs, splits, agree = segment_traits(c)
    traits["segments"] = segs
    traits["segment_splits"] = splits
    traits["segment_agreements"] = agree
    traits["flags"] = flags_trait(c, bursts)
    traits["coverage"] = coverage(c, seg_counts, link_stats, tagged)
    return traits
