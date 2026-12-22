"""Freshness (P24): is an archetype overdue or saturated for a persona, and does that predict
anything? Pure functions over the film history and its tags; no database, no LLM.

A roulette number that has not come up is not more likely next spin; an audience, though, has a
memory. So "overdue" is a hypothesis here, tested on ~20 years of releases before it may count.

- `Market`: one language's releases. `state(archetype, as_of)` = the months since its last known
  hit, the release counts of the last 12 and 36 months, the saturation against its usual share,
  the freshness index and a status. Only releases strictly before `as_of` are seen, and a hit only
  once it could have been known (`known_after_days`).
- An archetype with no known hit yet is **unproven**, not overdue: it has no index.
- `score_film`: the weighted freshness of a film's archetypes on a date.
- `outcomes`: per film, rating and hit residuals against the base rate of *earlier* films, and
  the same residual after taking out its archetypes' own earlier record.
- `validate`: slope of the residual on freshness (language-centred, market-weighted for the
  composite persona), a cluster-bootstrap CI, and the weight: 0 unless credible.

A composite persona (South Indian) has no single memory: each film is scored in its own
language's market, and the board averages the languages by market size.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

from amm.services.archetype_tags import Tag, TagStore
from amm.services.persona_signals import composite_weights
from amm.services.persona_source import Film, truth
from amm.services.persona_traits import _r
from amm.taxonomy.archetypes import ArchetypeTaxonomy
from amm.taxonomy.personas import Persona, PersonaTaxonomy

MONTH = 30.4375
TARGETS = ("rating", "hit")


def _days(months: float) -> int:
    return round(months * MONTH)


# --------------------------------------------------------------------------------------------
# One language's market
# --------------------------------------------------------------------------------------------
@dataclass
class State:
    archetype: str
    status: str  # overdue | saturated | neutral | unproven
    index: float | None
    gap_months: float | None
    gap_score: float | None
    saturation: float
    n12: int
    n36: int
    share12: float | None
    share36: float | None
    usual_share: float | None
    films: int
    last_hit: Film | None

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "index": _r(self.index),
            "gap_months": _r(self.gap_months, 1),
            "gap_score": _r(self.gap_score),
            "saturation": _r(self.saturation),
            "releases_12m": self.n12,
            "releases_36m": self.n36,
            "share_12m": _r(self.share12),
            "share_36m": _r(self.share36),
            "usual_share": _r(self.usual_share),
            "films": self.films,
            "last_hit": {"title": self.last_hit.title, "release": self.last_hit.release.isoformat()}
            if self.last_hit
            else None,
        }


class Market:
    """The tagged releases of one language, indexed for as-of lookups."""

    def __init__(self, films: Sequence[Film], tags: TagStore, atax: ArchetypeTaxonomy) -> None:
        self.cfg = atax.freshness
        self.atax = atax
        fs = sorted((f for f in films if tags.get(f.key)), key=lambda f: (f.release, f.key))
        self.films = fs
        self.tags: dict[str, list[Tag]] = {f.key: tags.get(f.key) for f in fs}
        self.dates = [f.release for f in fs]
        self.arch_dates: dict[str, list[date]] = defaultdict(list)
        self.hits: dict[str, list[Film]] = defaultdict(list)
        self.hit_dates: dict[str, list[date]] = defaultdict(list)
        for f in fs:
            for t in self.tags[f.key]:
                if t["weight"] < self.cfg.member_weight:
                    continue
                self.arch_dates[t["id"]].append(f.release)
                if f.hit_label in self.cfg.success_labels:
                    self.hits[t["id"]].append(f)
                    self.hit_dates[t["id"]].append(f.release)

    def state(self, aid: str, as_of: date) -> State:
        c, sat = self.cfg, self.cfg.saturation
        ds = self.arch_dates.get(aid, [])
        end, end_all = bisect_left(ds, as_of), bisect_left(self.dates, as_of)
        usual = end / end_all if end_all else None

        def window(months: int) -> tuple[int, float | None, float]:
            lo = as_of - timedelta(days=_days(months))
            n = end - bisect_left(ds, lo, 0, end)
            total = end_all - bisect_left(self.dates, lo, 0, end_all)
            if not usual:
                return n, (n / total if total else None), 0.0
            k = sat.pseudo_films
            share = (n + k * usual) / (total + k) if total + k else usual
            score = (share / usual - 1) / (sat.full_lift - 1)
            return n, (n / total if total else None), min(1.0, max(0.0, score))

        n12, share12, s12 = window(12)
        n36, share36, s36 = window(36)
        saturation = sat.windows[12] * s12 + sat.windows[36] * s36
        # a hit counts once its outcome could have been known
        i = bisect_right(
            self.hit_dates.get(aid, []), as_of - timedelta(days=max(1, c.known_after_days))
        )
        last = self.hits[aid][i - 1] if i else None
        if last is None:
            return State(aid, "unproven", None, None, None, saturation, n12, n36, share12,
                         share36, usual, end, None)  # fmt: skip
        gap = (as_of - last.release).days / MONTH
        gap_score = min(1.0, gap / c.full_at_months)
        index = gap_score * (1 - sat.penalty * saturation)
        return State(aid, self.status(index, saturation), index, gap, gap_score, saturation, n12,
                     n36, share12, share36, usual, end, last)  # fmt: skip

    def status(self, index: float, saturation: float) -> str:
        if saturation >= self.cfg.saturated_at:
            return "saturated"
        return "overdue" if index >= self.cfg.overdue_at else "neutral"

    def score(self, tags: Sequence[Tag], as_of: date) -> tuple[float | None, list[State]]:
        """The weighted freshness of these archetypes on a date; None when too little of the
        film is in archetypes with a known hit."""
        states = [self.state(t["id"], as_of) for t in tags]
        num = den = 0.0
        for t, st in zip(tags, states, strict=True):
            if st.index is not None:
                num += t["weight"] * st.index
                den += t["weight"]
        total = sum(t["weight"] for t in tags)
        if not total or den / total < self.cfg.min_proven_weight:
            return None, states
        return num / den, states


def markets(films: Sequence[Film], tags: TagStore, atax: ArchetypeTaxonomy) -> dict[str, Market]:
    by: dict[str, list[Film]] = defaultdict(list)
    for f in films:
        by[f.language].append(f)
    return {lang: Market(fs, tags, atax) for lang, fs in by.items()}


# --------------------------------------------------------------------------------------------
# Outcomes against the base rate of earlier films
# --------------------------------------------------------------------------------------------
@dataclass
class Outcome:
    film: Film
    primary: str | None  # the heaviest archetype
    tags: list[Tag]
    index: float | None
    residual: dict[str, float] = field(default_factory=dict)  # target → value minus base
    adjusted: dict[str, float] = field(default_factory=dict)  # … minus the archetypes' own record
    base: dict[str, float] = field(default_factory=dict)


def _value(f: Film, target: str, tax: PersonaTaxonomy) -> float | None:
    if target == "rating":
        return truth(f, tax)[0]
    return tax.truth.hit_values.get(f.hit_label or "")


def outcomes(
    films: Sequence[Film], market: Market, tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> list[Outcome]:
    """One language's films in release order. Everything a film is compared with was released,
    and its outcome known, before it."""
    v = atax.validation
    lag = timedelta(days=max(1, atax.freshness.known_after_days))
    fs = sorted(films, key=lambda f: (f.release, f.key))
    start = atax.tagging.start + timedelta(days=_days(v.warmup_months))
    vals = {
        t: [(f.release, x) for f in fs if (x := _value(f, t, tax)) is not None] for t in TARGETS
    }
    dates = {t: [d for d, _ in vals[t]] for t in TARGETS}
    nums = {t: np.array([x for _, x in vals[t]], dtype=float) for t in TARGETS}
    out: list[Outcome] = []
    for f in fs:
        tags = market.tags.get(f.key, [])
        o = Outcome(f, tags[0]["id"] if tags else None, tags, None)
        if tags and f.release >= start:
            o.index = market.score(tags, f.release)[0]
        for t in TARGETS:
            x = _value(f, t, tax)
            if x is None:
                continue
            hi = bisect_right(dates[t], f.release - lag)
            lo = bisect_left(dates[t], f.release - timedelta(days=_days(v.base_window_months)))
            if hi - lo < v.min_base_films:
                lo = 0  # too few in the window: every earlier film
            if hi - lo < v.min_base_films:
                continue
            o.base[t] = float(nums[t][lo:hi].mean())
            o.residual[t] = x - o.base[t]
        out.append(o)
    # each archetype's own earlier record, shrunk; released only when known
    for t in TARGETS:
        acc: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])  # Σw·residual, Σw
        waiting = [o for o in out if t in o.residual]
        j = 0
        for o in waiting:
            while waiting[j].film.release <= o.film.release - lag:
                for g in waiting[j].tags:
                    a = acc[g["id"]]
                    a[0] += g["weight"] * waiting[j].residual[t]
                    a[1] += g["weight"]
                j += 1
            prior = sum(
                g["weight"] * acc[g["id"]][0] / (acc[g["id"]][1] + v.archetype_k)
                for g in o.tags
                if acc[g["id"]][1] > 0
            )
            o.adjusted[t] = o.residual[t] - prior
    return out


# --------------------------------------------------------------------------------------------
# Does it predict anything?
# --------------------------------------------------------------------------------------------
def _slope(stats: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Within-language weighted slope from sums (…, language, [w, wx, wy, wxx, wxy])."""
    w, wx, wy, wxx, wxy = (stats[..., i] for i in range(5))
    safe = np.where(w > 0, w, 1.0)
    sxx = np.where(w > 0, wxx - wx * wx / safe, 0.0).sum(-1)
    sxy = np.where(w > 0, wxy - wx * wy / safe, 0.0).sum(-1)
    return np.where(sxx > 1e-9, sxy / np.where(sxx > 1e-9, sxx, 1.0), np.nan)


def effect(
    x: Sequence[float],
    y: Sequence[float],
    w: Sequence[float],
    langs: Sequence[str],
    clusters: Sequence[Any],
    reps: int,
    seed: int,
    ci: float,
) -> dict[str, float] | None:
    """Slope of y on x (the change in y from freshness 0 to 1) and its cluster-bootstrap CI.
    None when x does not vary."""
    xa, ya, wa = (np.asarray(a, dtype=float) for a in (x, y, w))
    _, li = np.unique(np.asarray(langs), return_inverse=True)
    _, ci_ = np.unique(np.asarray([str(c) for c in clusters]), return_inverse=True)
    nl, nc = int(li.max()) + 1, int(ci_.max()) + 1
    per = np.zeros((nc, nl, 5))
    for k, col in enumerate((wa, wa * xa, wa * ya, wa * xa * xa, wa * xa * ya)):
        np.add.at(per[:, :, k], (ci_, li), col)
    point = float(_slope(per.sum(0)))
    if np.isnan(point):
        return None
    rng = np.random.default_rng(seed)
    counts = rng.multinomial(nc, np.full(nc, 1 / nc), size=reps).astype(float)
    boot = _slope(np.einsum("rc,clk->rlk", counts, per))
    boot = boot[~np.isnan(boot)]
    if len(boot) < reps * 0.9:
        return None
    lo, hi = np.quantile(boot, [(1 - ci) / 2, (1 + ci) / 2])
    return {"effect": point, "ci_low": float(lo), "ci_high": float(hi), "clusters": nc}


def validate_target(
    outs: Sequence[Outcome],
    target: str,
    atax: ArchetypeTaxonomy,
    lang_weights: dict[str, float],
) -> dict[str, Any]:
    v = atax.validation
    use = [o for o in outs if o.index is not None and target in o.residual]
    out: dict[str, Any] = {
        "target": target,
        "n": len(use),
        "weight": 0.0,
        "credible": False,
        "effect": None,
        "ci_low": None,
        "ci_high": None,
        "adjusted_effect": None,
    }
    if len(use) < v.min_films:
        out["status"] = "not_enough_data"
        out["reason"] = f"{len(use)} scored films; {v.min_films} needed."
        return out
    x = [float(o.index or 0) for o in use]
    w = composite_weights(use, lambda o: o.film.language, lang_weights)
    langs = [o.film.language for o in use]
    clusters = [(o.primary, o.film.year, o.film.language) for o in use]
    args = (w, langs, clusters, v.bootstrap, v.seed, v.ci)
    raw = effect(x, [o.residual[target] for o in use], *args)
    adj = effect(x, [o.adjusted[target] for o in use], *args)
    if raw is None or adj is None:
        out["status"] = "not_enough_data"
        out["reason"] = "Freshness does not vary enough across these films."
        return out
    positive = raw["ci_low"] > 0
    same_sign = adj["effect"] > 0 or not v.require_adjusted_sign
    credible = positive and same_sign
    late = [o.residual[target] for o in use if (o.index or 0) >= atax.freshness.overdue_at]
    rest = [o.residual[target] for o in use if (o.index or 0) < atax.freshness.overdue_at]
    out |= {
        "status": "ok",
        "effect": _r(raw["effect"]),
        "ci_low": _r(raw["ci_low"]),
        "ci_high": _r(raw["ci_high"]),
        "clusters": raw["clusters"],
        "adjusted_effect": _r(adj["effect"]),
        "adjusted_ci_low": _r(adj["ci_low"]),
        "adjusted_ci_high": _r(adj["ci_high"]),
        "overdue": {"n": len(late), "mean_residual": _r(float(np.mean(late))) if late else None},
        "rest": {"n": len(rest), "mean_residual": _r(float(np.mean(rest))) if rest else None},
        "center": _r(float(np.average(x, weights=w))),
        "credible": credible,
        "weight": _r(min(v.max_weight["rating" if target == "rating" else "hit"], raw["effect"]))
        if credible
        else 0.0,
    }
    if credible:
        out["reason"] = "The interval is wholly above 0 and survives each type's own record."
    elif positive:
        out["reason"] = "Vanishes once each type's own earlier record is taken out."
    elif raw["ci_high"] < 0:
        out["reason"] = "History points the other way: overdue types did worse."
    else:
        out["reason"] = "The interval includes 0."
    return out


# --------------------------------------------------------------------------------------------
# A persona's history, board, validation and spot checks
# --------------------------------------------------------------------------------------------
@dataclass
class History:
    """The tagged film history every persona of a build shares."""

    films: list[Film]
    tags: TagStore
    markets: dict[str, Market]
    outcomes: dict[str, list[Outcome]]
    stats: dict[str, Any] = field(default_factory=dict)

    def tagged(self, langs: Sequence[str]) -> int:
        return sum(len(self.markets[x].films) for x in langs if x in self.markets)


def build_history(
    films: Sequence[Film],
    tags: TagStore,
    tax: PersonaTaxonomy,
    atax: ArchetypeTaxonomy,
    before: date,
) -> History:
    """`before` is the leakage guard: a film released on or after it is dropped here too."""
    fs = [f for f in films if f.release < before]
    ms = markets(fs, tags, atax)
    outs = {
        lang: outcomes([f for f in fs if f.language == lang], m, tax, atax)
        for lang, m in ms.items()
    }
    return History(fs, tags, ms, outs)


def board(
    h: History, persona: Persona, tax: PersonaTaxonomy, atax: ArchetypeTaxonomy, as_of: date
) -> list[dict[str, Any]]:
    """Every archetype the persona's languages have released, freshest first, unproven last."""
    lw = tax.language_weights(persona)
    rows = []
    for a in atax.archetypes:
        states = {
            lang: h.markets[lang].state(a.id, as_of)
            for lang in persona.languages
            if lang in h.markets
        }
        states = {lang: s for lang, s in states.items() if s.films}
        if not states:
            continue
        if len(persona.languages) == 1:
            row: dict[str, Any] = next(iter(states.values())).to_json()
        else:
            proven = {lang: s for lang, s in states.items() if s.index is not None}
            tot = sum(lw.get(x, 0) for x in proven)
            weights = {x: (lw.get(x, 0) / tot if tot else 1 / len(proven)) for x in proven}

            def avg(k: str, p: dict[str, State] = proven, ws: dict[str, float] = weights) -> float:
                return sum(ws[x] * float(getattr(s, k)) for x, s in p.items())

            hits = {x: s.last_hit for x, s in proven.items() if s.last_hit is not None}
            last_lang = max(hits, key=lambda x: hits[x].release) if hits else None
            idx = avg("index") if proven else None
            sat = avg("saturation") if proven else 0.0
            last = hits[last_lang] if last_lang else None
            row = {
                "status": next(iter(h.markets.values())).status(idx, sat)
                if idx is not None
                else "unproven",
                "index": _r(idx),
                "gap_months": _r((as_of - last.release).days / MONTH, 1) if last else None,
                "gap_score": _r(avg("gap_score")) if proven else None,
                "saturation": _r(sat),
                "releases_12m": sum(s.n12 for s in states.values()),
                "releases_36m": sum(s.n36 for s in states.values()),
                "share_12m": None,
                "share_36m": None,
                "usual_share": None,
                "films": sum(s.films for s in states.values()),
                "last_hit": {
                    "title": last.title,
                    "release": last.release.isoformat(),
                    "language": last_lang,
                }
                if last
                else None,
                "by_language": {
                    x: {
                        "status": s.status,
                        "index": _r(s.index),
                        "gap_months": _r(s.gap_months, 1),
                        "releases_12m": s.n12,
                    }
                    for x, s in states.items()
                },
            }
        rows.append(
            {"key": f"archetype:{a.id}", "id": a.id, "label": a.label, **row}
            | {"rationale": _why(a.label, row)}
        )
    rows.sort(key=lambda r: (r["index"] is None, -(r["index"] or 0), -r["releases_36m"]))
    return rows


def _why(label: str, r: dict[str, Any]) -> str:
    vol = f"{r['releases_12m']} releases in 12 months, {r['releases_36m']} in 36"
    if r["last_hit"] is None:
        return (
            f"{label}: no hit on record among {r['films']} films, so it cannot be overdue; {vol}."
        )
    share = (
        f" ({r['share_12m']:.0%} of releases; usually {r['usual_share']:.0%})"
        if r.get("share_12m") is not None and r.get("usual_share") is not None
        else ""
    )
    where = f", {r['last_hit']['language'].title()}" if r["last_hit"].get("language") else ""
    return (
        f"{label}: last hit {r['last_hit']['title']} ({r['last_hit']['release'][:7]}{where}), "
        f"{r['gap_months']:.0f} months ago; {vol}{share}."
    )


def spot_checks(
    h: History, persona_id: str, tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> list[dict[str, Any]]:
    """The user's example films, scored on their own release date with earlier films only."""
    out: list[dict[str, Any]] = []
    by_key = {f.key: f for f in h.films}
    for c in atax.spot_checks:
        if c.persona != persona_id:
            continue
        f = by_key.get(c.film)
        if f is None or f.language not in h.markets:
            out.append({"film": c.film, "title": c.label, "status": "not_in_data"})
            continue
        m = h.markets[f.language]
        tags = h.tags.get(f.key)
        idx, states = m.score(tags, f.release)
        named = m.state(c.archetype, f.release)
        out.append(
            {
                "film": c.film,
                "title": f.title,
                "release": f.release.isoformat(),
                "language": f.language,
                "status": "ok" if tags else "not_tagged",
                "index": _r(idx),
                "overdue": idx is not None and idx >= atax.freshness.overdue_at,
                "archetypes": [
                    {**t, "label": atax.label(t["id"]), **s.to_json()}
                    for t, s in zip(tags, states, strict=True)
                ],
                "expected": {
                    "id": c.archetype,
                    "label": atax.label(c.archetype),
                    "tagged": any(t["id"] == c.archetype for t in tags),
                    **named.to_json(),
                },
            }
        )
    return out


def freshness_trait(
    h: History, persona: Persona, tax: PersonaTaxonomy, atax: ArchetypeTaxonomy, as_of: date
) -> dict[str, Any]:
    langs = [x for x in persona.languages if x in h.markets]
    films = [f for f in h.films if f.language in persona.languages]
    tagged = h.tagged(langs)
    base: dict[str, Any] = {
        "taxonomy_version": atax.version,
        "as_of": as_of.isoformat(),
        "history": {
            "from": atax.tagging.start.isoformat(),
            "films": len(films),
            "tagged": tagged,
            "manual": sum(1 for f in films if h.tags.source.get(f.key) == "override"),
            "by_language": dict(Counter(f.language for f in films)),
        },
    }
    if not tagged:
        return base | {
            "status": "not_tagged",
            "note": "No film has archetypes yet: run `amm archetypes tag`.",
            "board": [],
            "validation": {},
            "weight": {"rating": 0.0, "hit": 0.0},
            "active": False,
            "spot_checks": [],
        }
    outs = [o for lang in langs for o in h.outcomes[lang]]
    lw = tax.language_weights(persona)
    val = {t: validate_target(outs, t, atax, lw) for t in TARGETS}
    weight = {t: val[t]["weight"] for t in TARGETS}
    active = any(w > 0 for w in weight.values())
    names = {"rating": "ratings", "hit": "box office"}
    tests = len(TARGETS) * len(tax.enabled)
    on = [names[t] for t in TARGETS if weight[t] > 0]
    note = (
        f"History supports an overdue bonus for {persona.label} {' and '.join(on)}: "
        + ", ".join(
            f"95% CI {val[t]['ci_low']:+.2f} to {val[t]['ci_high']:+.2f}, n={val[t]['n']}"
            for t in TARGETS
            if weight[t] > 0
        )
        + f". This is one of {tests} tests across the personas, so a pass by chance is possible."
        if active
        else f"Freshness does not credibly predict {persona.label} ratings or hits, so its weight "
        "is 0. The board is shown for information only."
    )
    f = atax.freshness
    return base | {
        "status": "ok",
        "note": note,
        "active": active,
        "weight": weight,
        "center": {t: val[t].get("center") for t in TARGETS},
        "validation": val,
        "board": board(h, persona, tax, atax, as_of),
        "spot_checks": spot_checks(h, persona.id, tax, atax),
        "rule": (
            f"Freshness rises with the months since the type's last hit, up to {f.full_at_months:g}"
            f", and falls by up to {f.saturation.penalty:.0%} when the type takes "
            f"{f.saturation.full_lift:g}x its usual share of releases. Overdue from "
            f"{f.overdue_at:g}; a type with no hit on record is unproven, not overdue."
        ),
    }
