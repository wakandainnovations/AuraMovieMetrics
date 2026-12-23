"""The terms of a persona rating (P25). Pure functions: a persona's traits and a film's facts in,
explained points out; no database, no LLM.

- Every term has a value for two targets: **rating** in IMDb-style points on top of the persona's
  base rate, **hit** as a logit that shifts the persona's own hit / average / flop shares.
- A term is a sum of *parts* (one genre, one person, one theme), each with its reason. The term
  weight (fitted per persona, else persona_rating.yaml) and the quality gate scale all its parts,
  so the parts always add up to the term and the terms to the rating.
- `film_terms(…, segment)` gives a sub-audience its own mood, genre and people sentiment, themes,
  emotions and priorities where it has enough posts, and the persona's pooled value where not.
- Films from history go through the same code (no craft, no measured emotions), which is what makes
  the fitted weights valid for a film we analysed.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from amm.services.aura_history import letters
from amm.services.persona_source import Film
from amm.services.persona_traits import _r
from amm.taxonomy.persona_rating import FITTED, PersonaRatingTaxonomy
from amm.taxonomy.personas import PersonaTaxonomy

TARGETS = ("rating", "hit")
CLASSES = ("hit", "avg", "flop")
GATED = ("support", "buzz", "freshness")
LABELS = {
    "base": "Base rate",
    "mood": "Sub-audience mood",
    "craft": "Craft and quality",
    "taste": "Taste fit",
    "support": "People support",
    "image_break": "Image break",
    "themes": "Sensitive themes",
    "cross_language": "Cross-language taste",
    "buzz": "Pre-release buzz",
    "hype": "Hype against delivery",
    "context": "Release context",
    "freshness": "Freshness",
}
Tag = dict[str, Any]


# --------------------------------------------------------------------------------------------
# A film, as the terms see it
# --------------------------------------------------------------------------------------------
@dataclass
class Facts:
    title: str
    release: date | None
    language: str
    genres: list[str] = field(default_factory=list)
    leads: list[str] = field(default_factory=list)
    director: str | None = None
    music_director: str | None = None
    supporting: list[str] = field(default_factory=list)
    runtime: float | None = None
    has_songs: bool | None = None
    cbfc: str | None = None
    cbfc_note: str = ""
    remake: bool | None = None
    event_type: str | None = None
    budget: float | None = None
    tags: list[Tag] = field(default_factory=list)
    themes: dict[str, dict[str, Any]] = field(default_factory=dict)  # id → {strength, why}
    emotions: dict[str, float] = field(default_factory=dict)  # audience emotion → share
    scores: dict[str, float] = field(default_factory=dict)  # measured 0-100 scores
    craft_points: float | None = None  # rating points from P22's map; None = not analysed
    craft_why: str = ""

    def to_json(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["release"] = self.release.isoformat() if self.release else None
        return out


def archetype_themes(
    tags: Sequence[Tag], cfg: PersonaRatingTaxonomy, label: Callable[[str], str] = str
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for t in tags:
        for theme, w in cfg.themes.archetypes.get(t["id"], {}).items():
            s = float(w) * float(t["weight"])
            if s > out.get(theme, {}).get("strength", 0.0):
                out[theme] = {"strength": round(s, 3), "why": f"from the type: {label(t['id'])}"}
    return out


def facts_of(f: Film, tags: Sequence[Tag], cfg: PersonaRatingTaxonomy) -> Facts:
    """A historical film's metadata. Its rating, hit label and revenue are never copied."""
    return Facts(
        title=f.title,
        release=f.release,
        language=f.language,
        genres=list(f.genres),
        leads=list(f.leads),
        director=f.director,
        music_director=f.music_director,
        supporting=[n for n, _ in f.supporting],
        runtime=f.runtime,
        has_songs=f.has_songs,
        cbfc=f.cbfc,
        remake=f.remake,
        event_type=f.event_type,
        budget=f.budget,
        tags=list(tags),
        themes=archetype_themes(tags, cfg),
    )


@dataclass
class Market:
    """What surrounds the film: computed from the film history by services/persona_lens."""

    clash_with: list[str] = field(default_factory=list)
    fresh: dict[str, Any] | None = None  # {index, archetypes: [{label, status, …}]}
    image_break: dict[str, Any] | None = None  # image_break.for_film
    hype: dict[str, Any] | None = None  # {level, components}
    buzz: dict[str, Any] | None = None  # {posts, labelled, net, …}; None = not used
    buzz_why: str = ""

    def to_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


# --------------------------------------------------------------------------------------------
# Terms
# --------------------------------------------------------------------------------------------
@dataclass
class Part:
    id: str
    label: str
    rating: float
    hit: float
    why: str
    points: float = 0.0  # final rating points
    logit: float = 0.0  # final hit logit


@dataclass
class Term:
    id: str
    parts: list[Part] = field(default_factory=list)
    cap: float | None = None
    why: str = ""
    status: str = "ok"  # ok | no_data | off
    weights: dict[str, float] = field(default_factory=lambda: {"rating": 1.0, "hit": 1.0})
    gate: float | None = None
    rating: float = 0.0
    hit: float = 0.0

    def raw(self, target: str) -> float:
        x = sum(getattr(p, target) for p in self.parts)
        return clip(x, self.cap) if self.cap is not None else x

    def finish(
        self, weights: Mapping[str, Mapping[str, float]], gate: float, logit_cap: float
    ) -> None:
        """Weight, cap and gate the term; spread the result over its parts."""
        for t in TARGETS:
            w = float(weights[t].get(self.id, 1.0)) if self.id in FITTED else self.weights[t]
            self.weights[t] = w
            total = sum(getattr(p, t) for p in self.parts)
            cap = None if self.cap is None else self.cap * (1 if t == "rating" else logit_cap)
            v = (total if cap is None else clip(total, cap)) * w
            if self.id in GATED and v > 0:
                v *= gate
                self.gate = gate
            setattr(self, t, v)
            k = v / total if abs(total) > 1e-12 else 0.0
            for p in self.parts:
                setattr(p, "points" if t == "rating" else "logit", getattr(p, t) * k)


def clip(x: float, cap: float) -> float:
    return max(-cap, min(cap, x))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(-40.0, min(40.0, x))))


def logit(p: float) -> float:
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def ok(e: Mapping[str, Any] | None) -> bool:
    return bool(e) and e.get("status") == "ok" and e.get("delta") is not None  # type: ignore[union-attr]


def _pts(x: float) -> str:
    return f"{x:+.2f}"


# --------------------------------------------------------------------------------------------
# Hit / average / flop
# --------------------------------------------------------------------------------------------
def base_shares(traits: Mapping[str, Any]) -> dict[str, float]:
    """The persona's own hit / average / flop shares, one pseudo-film each so none is 0."""
    c = traits["base"]["hit"]["counts"]
    n = sum(c[k] for k in CLASSES) + 3
    return {k: (c[k] + 1) / n for k in CLASSES}


def hit_probs(eta: float, shares: Mapping[str, float]) -> dict[str, float]:
    """An ordered model: a positive shift moves probability from flop to average to hit. At 0 it
    gives the persona's own shares back."""
    flop = sigmoid(logit(shares["flop"]) - eta)
    upto_avg = sigmoid(logit(shares["flop"] + shares["avg"]) - eta)
    return {"hit": 1 - upto_avg, "avg": upto_avg - flop, "flop": flop}


# --------------------------------------------------------------------------------------------
# Lookups over the traits
# --------------------------------------------------------------------------------------------
class PersonIndex:
    """People tables by letters-only name ("Sam C.S." = "Sam C S")."""

    def __init__(self, traits: Mapping[str, Any]) -> None:
        self.tables: dict[str, dict[str, dict[str, Any]]] = {
            k: {letters(r["name"]) or r["name"]: r for r in t.get("index") or t.get("rows", [])}
            for k, t in traits.get("people", {}).items()
        }

    def get(self, table: str, name: str | None) -> dict[str, Any] | None:
        if not name:
            return None
        return self.tables.get(table, {}).get(letters(name) or name)


def _levels(rows: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(r["level"]): r for r in rows}


# --------------------------------------------------------------------------------------------
# One film under one audience
# --------------------------------------------------------------------------------------------
class FilmTerms:
    """Computes the terms of a film for a persona, pooled or for one sub-audience."""

    def __init__(
        self,
        traits: Mapping[str, Any],
        facts: Facts,
        market: Market,
        cfg: PersonaRatingTaxonomy,
        tax: PersonaTaxonomy,
        segment: Mapping[str, Any] | None = None,
        people: PersonIndex | None = None,
        mood_center: float = 0.0,
    ) -> None:
        self.t, self.f, self.m, self.cfg, self.tax = traits, facts, market, cfg, tax
        self.seg = segment
        self.people = people or PersonIndex(traits)
        self.ppn = cfg.points.per_net
        self.lpp = cfg.points.logit_per_point
        p = float(traits["base"]["hit"].get("weighted") or 0.5)
        self.hit_scale = 1 / max(p * (1 - p), 0.1)  # hit-share delta → logit
        self.seg_mood = float((segment or {}).get("delta") or 0.0)
        self.mood_center = mood_center

    # -- helpers -------------------------------------------------------------------------------
    def _effect(self, e: Mapping[str, Any], w: float) -> tuple[float, float]:
        r, h = e.get("rating"), e.get("hit")
        return (
            w * float(r["delta"]) if ok(r) else 0.0,  # type: ignore[index]
            w * float(h["delta"]) * self.hit_scale if ok(h) else 0.0,  # type: ignore[index]
        )

    def _part(self, id_: str, label: str, points: float, why: str) -> Part:
        """A part known in rating points only; its hit logit follows."""
        return Part(id_, label, points, points * self.lpp, why)

    def _seg_rel(self, row: Mapping[str, Any] | None) -> float | None:
        """A sub-audience's sentiment for something against its own overall mood."""
        if self.seg is None or not ok(row):
            return None
        return float(row["delta"]) - self.seg_mood  # type: ignore[index]

    # -- terms ---------------------------------------------------------------------------------
    def mood(self) -> Term:
        """A sub-audience's overall warmth, centred so that all of them together change nothing."""
        t = Term("mood", cap=self.cfg.segments.mood_cap)
        x = self.seg_mood - self.mood_center
        if abs(x) > 1e-9:
            who = str(self.seg["label"]) if self.seg else "Everyone else"
            why = f"{who}: posts are {x:+.2f} net against the mean of all sub-audiences."
            t.parts.append(self._part("mood", "Overall warmth", self.ppn * x, why))
        return t

    def craft(self) -> Term:
        t = Term("craft", why=self.f.craft_why)
        x = self.f.craft_points
        if x is None:
            t.status = "no_data"
            t.why = t.why or "No scorecard: craft is unknown."
            return t
        t.parts.append(
            Part("craft", "Craft", x, x * self.cfg.craft.hit_logit_per_point, self.f.craft_why)
        )
        return t

    def taste(self) -> Term:
        c, f = self.cfg.taste, self.f
        t = Term("taste", cap=c.cap)
        own = {g.lower() for g in f.genres}
        eff = [
            (g["key"], g["genre"], g, g["rationale"])
            for g in self.t["genres"]
            if g["genre"].lower() in own
        ]
        eff += [
            (p["key"], p["label"], p, p["rationale"])
            for p in self.t["genre_pairs"]
            if set(p["label"].split("-")) <= own
        ]
        eff = [x for x in eff if ok(x[2]["rating"]) or ok(x[2]["hit"])]
        for key, label, e, why in eff:
            r, h = self._effect(e, c.genre / len(eff))
            t.parts.append(Part(key, label, r, h, why))
        arch = {a["id"]: a for a in self.t.get("archetypes", [])}
        for tag in f.tags:
            a = arch.get(tag["id"])
            if a and (ok(a["rating"]) or ok(a["hit"])):
                r, h = self._effect(a, c.archetype * float(tag["weight"]))
                label = tag["id"].replace("_", " ").capitalize()
                t.parts.append(Part(a["key"], label, r, h, a["rationale"]))
        for fmt, level in self._format_levels():
            block = self.t["format"].get(fmt)
            lv = _levels(block["levels"]).get(level) if block else None
            if lv and (ok(lv["rating"]) or ok(lv["hit"])):
                r, h = self._effect(lv, c.format)
                note = f" {f.cbfc_note}" if fmt == "certificate" and f.cbfc_note else ""
                t.parts.append(
                    Part(lv["key"], f"{block['label']}: {level}", r, h, lv["rationale"] + note)
                )
        if self.seg is not None:
            by = {g["genre"].lower(): g for g in self.seg.get("genres", [])}
            rel = [(g, x) for g in sorted(own) if (x := self._seg_rel(by.get(g))) is not None]
            for g, x in rel:
                t.parts.append(
                    self._part(
                        f"segment_genre:{g}",
                        f"{g.capitalize()} for {self.seg['label'].lower()}",
                        self.ppn * x / len(rel),
                        f"{self.seg['label']} posts on {g} films are {x:+.2f} net against its "
                        "own average.",
                    )
                )
        t.parts += self._emotions() + self._aspects()
        if not t.parts:
            t.status, t.why = "no_data", "No genre, type or format of this film has enough data."
        return t

    def _format_levels(self) -> list[tuple[str, str]]:
        f, out = self.f, []
        if f.runtime:
            out += [
                ("runtime", lab)
                for lo, hi, lab in self.tax.traits.runtime_bands
                if lo <= f.runtime < hi
            ]
        if f.has_songs is not None:
            out.append(("songs", "with songs" if f.has_songs else "no songs"))
        if f.cbfc:
            out.append(("certificate", f.cbfc))
        if f.remake is not None:
            out.append(("remake", "remake" if f.remake else "original"))
        return out

    def _emotions(self) -> list[Part]:
        c = self.cfg.taste
        rows = (self.seg or {}).get("emotions") or self.t.get("emotions") or []
        have = {e["emotion"]: e for e in rows if ok(e)}
        both = {k: v for k, v in self.f.emotions.items() if k in have and v > 0}
        n = sum(int(e["posts"]) for e in have.values())
        if not both or not n:
            return []
        mean = sum(e["delta"] * e["posts"] for e in have.values()) / n
        parts = [
            self._part(
                f"emotion:{k}",
                f"Emotion: {k}",
                c.emotion_per_net * share * (have[k]["delta"] - mean),
                f"{share:.0%} of the film makes the audience feel {k}; posts that express it are "
                f"{have[k]['delta'] - mean:+.2f} net against this audience's average emotion.",
            )
            for k, share in sorted(both.items(), key=lambda kv: -kv[1])
        ]
        return _cap_parts(parts, c.emotion_cap)

    def topic_shares(self) -> dict[str, float]:
        """How much of this audience's talk goes to each aspect we can score."""
        rows = (self.seg or {}).get("topics") or self.t.get("aspects", {}).get("topics") or []
        n = {r["topic"]: int(r["posts"]) for r in rows if r["topic"] in self.cfg.aspects}
        tot = sum(n.values())
        return {k: n.get(k, 0) / tot for k in self.cfg.aspects} if tot else {}

    def aspect_scores(self) -> dict[str, float]:
        out = {}
        for k, a in self.cfg.aspects.items():
            xs = [self.f.scores[s] for s in a.scores if s in self.f.scores]
            if xs:
                out[k] = sum(xs) / len(xs)
        return out

    def _aspects(self) -> list[Part]:
        c = self.cfg.taste
        scores, share = self.aspect_scores(), self.topic_shares()
        if len(scores) < 2 or not share:
            return []
        mean = sum(scores.values()) / len(scores)
        tot = sum(share[k] for k in scores) or 1.0
        parts = []
        for k, x in scores.items():
            s = share[k] / tot
            lab = self.cfg.aspects[k].label
            parts.append(
                self._part(
                    f"aspect:{k}",
                    lab.capitalize(),
                    c.aspect_per_100 * (s - 1 / len(scores)) * (x - mean) / 100,
                    f"{lab.capitalize()} is {s:.0%} of what this audience talks about (an even "
                    f"split is {1 / len(scores):.0%}); we scored it {x:.0f}, against {mean:.0f} "
                    "across this film's aspects.",
                )
            )
        return _cap_parts(parts, c.aspect_cap)

    def support(self) -> Term:
        c, f = self.cfg.support, self.f
        t = Term("support", cap=c.cap)
        named: list[tuple[str, str, str | None, float]] = [
            ("lead_1", "heroes", f.leads[0] if f.leads else None, c.roles["lead_1"]),
            ("lead_2", "heroes", f.leads[1] if len(f.leads) > 1 else None, c.roles["lead_2"]),
            ("director", "directors", f.director, c.roles["director"]),
            ("music_director", "music_directors", f.music_director, c.roles["music_director"]),
        ]
        sup = [
            (n, r)
            for n in [*f.leads[2:], *f.supporting][: c.supporting_max]
            if (r := self.people.get("supporting", n) or self.people.get("heroes", n))
        ]
        named += [
            ("supporting", "supporting", n, c.roles["supporting"] / max(1, len(sup)))
            for n, _ in sup
        ]
        unknown = []
        for role, table, name, w in named:
            if not name:
                continue
            row = self.people.get(table, name) or (
                self.people.get("heroes", name) if role == "supporting" else None
            )
            if row is None:
                unknown.append(name)
                continue
            pts, lgt, why = self._person(row)
            what = {
                "lead_1": "lead",
                "lead_2": "second lead",
                "music_director": "music director",
            }.get(role, role)
            if role == "supporting" and "comedian" in (row.get("flags") or []):
                what = "comedian"
            t.parts.append(Part(row["key"], f"{row['name']} ({what})", w * pts, w * lgt, why))
        if unknown:
            t.why = "Not enough data on " + ", ".join(unknown) + "."
        if not t.parts:
            t.status = "no_data"
        return t

    def _person(self, row: Mapping[str, Any]) -> tuple[float, float, str]:
        """(points, logit, why). Rival fans' negativity was taken out of the sentiment in P23."""
        c = self.cfg.support
        r, h = self._effect(row, 1.0)
        films = ok(row["rating"]) or ok(row["hit"])
        sent = float(row["sentiment"]["delta"]) if ok(row["sentiment"]) else None
        note = ""
        if self.seg is not None:
            rows = self.seg.get("heroes_index") or self.seg.get("heroes", [])
            mine = {letters(x["name"]): x for x in rows}
            x = mine.get(letters(row["name"]))
            rel = self._seg_rel(x["sentiment"]) if x else None
            if rel is not None:
                sent, note = rel, f" {self.seg['label']} posts: {rel:+.2f} against its own mood."
        s = self.ppn * (sent or 0.0)
        if films:
            r, h = r + c.sentiment * s, h + c.sentiment * s * self.lpp
        else:  # known only from posts
            r, h = c.post_only * s, c.post_only * s * self.lpp
        return r, h, str(row["rationale"]) + note

    def image_break(self) -> Term:
        t = Term("image_break", cap=self.cfg.image_break_cap)
        b = self.m.image_break
        if b is None:
            t.status, t.why = "no_data", "The lead has no usual type with enough films on record."
            return t
        t.why = str(b["rationale"])
        if not b["is_break"]:
            t.status = "off"
            t.why = f"{b['hero']} is in their usual kind of film. " + t.why
            return t
        t.parts.append(
            Part(
                "image_break",
                f"{b['hero']} outside their image",
                float(b["rating"] or 0),
                float(b["hit"] or 0) * self.hit_scale,
                t.why,
            )
        )
        return t

    def themes(self) -> Term:
        c = self.cfg.themes
        t = Term("themes", cap=c.cap)
        pooled = {x["id"]: x for x in self.t.get("themes", [])}
        mine = {x["id"]: x for x in (self.seg or {}).get("themes", [])}
        silent = []
        for tid, x in sorted(self.f.themes.items(), key=lambda kv: -kv[1]["strength"]):
            s = float(x["strength"])
            if s < c.min_strength:
                continue
            row, net = pooled.get(tid), None
            if (rel := self._seg_rel(mine.get(tid))) is not None:
                row, net = mine[tid], rel
            elif ok(row):
                net = float(row["delta"])  # type: ignore[index]
            if row is None or net is None:
                silent.append(tid.replace("_", " "))
                continue
            if row["verdict"] == "neutral":
                net = 0.0
            t.parts.append(
                self._part(
                    f"theme:{tid}",
                    str(row["label"]),
                    c.per_net * s * net,
                    f"{row['label']} at {s:.0%} strength ({x['why']}). {row['rationale']}",
                )
            )
        if silent:
            t.why = "Too few posts to say how this audience takes " + ", ".join(silent) + "."
        if not t.parts:
            t.status = "no_data" if silent else "off"
            t.why = t.why or "No sensitive theme is strong in this film."
        return t

    def cross_language(self) -> Term:
        c, langs = self.cfg.cross_language, self.t["persona"]["languages"]
        t = Term("cross_language", cap=c.cap)
        if self.f.language in langs:
            t.status, t.why = "off", "A film in this audience's own language."
            return t
        row = next(
            (
                x
                for x in self.t.get("cross_language", {}).get("languages", [])
                if x["language"] == self.f.language
            ),
            None,
        )
        if row is None or not ok(row):
            t.status = "no_data"
            t.why = (
                f"Too few posts by this audience about {self.f.language.title()} films "
                f"({row['posts'] if row else 0}): no adjustment."
            )
            return t
        t.parts.append(
            self._part(
                row["key"],
                f"{self.f.language.title()} films",
                c.per_net * float(row["delta"]),
                str(row["rationale"]),
            )
        )
        return t

    def buzz(self) -> Term:
        c, b = self.cfg.buzz, self.m.buzz
        t = Term("buzz", cap=c.cap)
        if b is None:
            t.status, t.why = "off", self.m.buzz_why
            return t
        if b["labelled"] < c.min_posts:
            t.status = "no_data"
            t.why = (
                f"{b['labelled']} labelled pre-release posts by this audience; "
                f"{c.min_posts} needed."
            )
            return t
        t.parts.append(
            self._part(
                "buzz",
                "Pre-release posts",
                c.per_net * float(b["delta"]),
                f"{b['posts']} pre-release posts by this audience: {b['positive_share']:.0%} "
                f"positive, {b['negative_share']:.0%} negative; {b['delta']:+.2f} net against its "
                "average (shrunk for few posts).",
            )
        )
        return t

    def craft_level(self) -> float:
        """Where base + craft falls in the persona's own ratings, 0-1."""
        x = self.f.craft_points
        if x is None:
            return self.cfg.craft.unknown_level
        sd = float(self.t["base"]["rating"].get("sd") or 1.0) or 1.0
        return 0.5 * (1 + math.erf(x / sd / math.sqrt(2)))

    def gate(self) -> float:
        g = self.cfg.gate
        ramp = min(1.0, max(0.0, (self.craft_level() - g.lo) / (g.hi - g.lo)))
        return g.floor + (1 - g.floor) * ramp

    def hype(self) -> tuple[Term, dict[str, Any]]:
        """The disappointment or sleeper term, and the gauge (expected against delivered)."""
        c = self.cfg.hype
        level = (self.m.hype or {}).get("level")
        got = self.craft_level()
        known = self.f.craft_points is not None
        gauge = {
            "expected": _r(level),
            "delivered": _r(got),
            "delivered_known": known,
            "components": (self.m.hype or {}).get("components", []),
        }
        t = Term("disappointment", cap=c.cap)
        if level is None:
            t.status, t.why = "no_data", "Nothing known before release sets an expectation."
            return t, gauge | {"verdict": "unknown"}
        gap = level - got
        parts = (self.m.hype or {}).get("components", [])
        words = (
            f"expected level {level:.0%} (from {', '.join(x['label'].lower() for x in parts)}), "
            f"delivered {got:.0%}"
        )
        if abs(gap) <= c.dead_zone:
            t.status, t.why = "off", f"Delivery is close to the expectation: {words}."
            return t, gauge | {"verdict": "as_expected"}
        over = abs(gap) - c.dead_zone
        if gap > 0:
            t.parts.append(
                Part("disappointment", "Falls short of the hype", -over, -over, words + ".")
            )
            return t, gauge | {"verdict": "disappointment"}
        t = Term("sleeper", cap=c.cap)
        t.parts.append(Part("sleeper", "Beats a low expectation", over, over, words + "."))
        return t, gauge | {"verdict": "sleeper"}

    def context(self) -> Term:
        t = Term("context", cap=self.cfg.context_cap)
        rel = _levels(self.t["release_context"]["levels"])
        lv = rel.get("clash" if self.m.clash_with else "no clash")
        if lv and (ok(lv["rating"]) or ok(lv["hit"])):
            r, h = self._effect(lv, 1.0)
            label = f"Clash with {', '.join(self.m.clash_with[:3])}" if self.m.clash_with else (
                "No clash"
            )  # fmt: skip
            t.parts.append(Part(lv["key"], label, r, h, lv["rationale"]))
        elif self.m.clash_with:
            t.why = f"Clashes with {', '.join(self.m.clash_with[:3])}; too few clashes to judge."
        if self.f.event_type:
            fest = self.f.event_type in self.tax.traits.festival_event_types
            level = "festival / holiday" if fest else "regular"
            e = _levels(self.t["format"]["release_timing"]["levels"]).get(level)
            if e and (ok(e["rating"]) or ok(e["hit"])):
                r, h = self._effect(e, 1.0)
                t.parts.append(Part(e["key"], f"Timing: {level}", r, h, e["rationale"]))
        if not t.parts:
            t.status = "no_data"
        return t

    def freshness(self) -> Term:
        t = Term("freshness")
        fr = self.t.get("freshness") or {}
        w = fr.get("weight") or {}
        fresh = self.m.fresh
        if not any(w.get(k) for k in TARGETS):
            t.status = "off"
            t.why = str(fr.get("note") or "Freshness is not validated for this audience.")
            return t
        if fresh is None or fresh.get("index") is None:
            t.status, t.why = "no_data", "No type of this film has a hit on record to date it by."
            return t
        idx = float(fresh["index"])
        center = fr.get("center") or {}
        types = ", ".join(f"{a['label']} {a['status']}" for a in fresh["archetypes"])
        t.parts.append(
            Part(
                "freshness",
                "Overdue or saturated type",
                float(w.get("rating") or 0) * (idx - float(center.get("rating") or 0.5)),
                float(w.get("hit") or 0) * (idx - float(center.get("hit") or 0.5)) * self.hit_scale,
                f"Freshness {idx:.2f} ({types}); an average film scores "
                f"{float(center.get('rating') or 0.5):.2f}. {fr.get('note') or ''}",
            )
        )
        return t

    def all(self) -> tuple[list[Term], dict[str, Any]]:
        hype, gauge = self.hype()
        terms = [
            self.mood(), self.craft(), self.taste(), self.support(), self.image_break(),
            self.themes(), self.cross_language(), self.buzz(), hype, self.context(),
            self.freshness(),
        ]  # fmt: skip
        return terms, gauge


def _cap_parts(parts: list[Part], cap: float) -> list[Part]:
    total = sum(p.rating for p in parts)
    if abs(total) > cap:
        k = cap / abs(total)
        for p in parts:
            p.rating, p.hit = p.rating * k, p.hit * k
    return parts


# --------------------------------------------------------------------------------------------
# Scores
# --------------------------------------------------------------------------------------------
Weights = dict[str, dict[str, float]]


def default_weights(cfg: PersonaRatingTaxonomy) -> Weights:
    return {
        "rating": {str(k): v for k, v in cfg.weights.rating.items()},
        "hit": {str(k): v for k, v in cfg.weights.hit.items()},
    }


@dataclass
class Scored:
    """One audience's result: the base plus its finished terms (not clamped)."""

    id: str
    label: str
    share: float
    base: float
    terms: list[Term]
    gauge: dict[str, Any]
    shares: dict[str, float]
    gate: float

    @property
    def points(self) -> float:
        return self.base + sum(t.rating for t in self.terms)

    @property
    def rating(self) -> float:
        return min(10.0, max(1.0, self.points))

    @property
    def eta(self) -> float:
        return sum(t.hit for t in self.terms)

    @property
    def probs(self) -> dict[str, float]:
        return hit_probs(self.eta, self.shares)


def score_audience(
    traits: Mapping[str, Any],
    facts: Facts,
    market: Market,
    cfg: PersonaRatingTaxonomy,
    tax: PersonaTaxonomy,
    weights: Weights,
    segment: Mapping[str, Any] | None = None,
    share: float = 1.0,
    people: PersonIndex | None = None,
    mood_center: float = 0.0,
) -> Scored:
    ft = FilmTerms(traits, facts, market, cfg, tax, segment, people, mood_center)
    terms, gauge = ft.all()
    gate = ft.gate()
    for t in terms:
        # caps are written in rating points; in logits the same cap is worth its hit-share scale
        t.finish(weights, gate, logit_cap=ft.hit_scale * 0.25)
    return Scored(
        id=str(segment["id"]) if segment else "general",
        label=str(segment["label"]) if segment else "Everyone else",
        share=share,
        base=float(traits["base"]["rating"]["weighted"]),
        terms=terms,
        gauge=gauge,
        shares=base_shares(traits),
        gate=gate,
    )


def segment_shares(traits: Mapping[str, Any], cfg: PersonaRatingTaxonomy) -> dict[str, float]:
    """Each described sub-audience's share of the persona's genuine posts (YAML overrides); what
    is left is "general". Sub-audiences overlap, so shares above 1 are scaled back to 1."""
    cov = traits.get("coverage") or {}
    n = int(cov.get("genuine_opinion_posts") or 0)
    out = {}
    for sid, block in (traits.get("segments") or {}).items():
        if block.get("status") != "ok":
            continue
        given = cfg.segments.shares.get(sid)
        x = given if given is not None else (int(block["posts"]) / n if n else 0.0)
        if x > 0:
            out[sid] = float(x)
    tot = sum(out.values())
    return {k: v / tot for k, v in out.items()} if tot > 1 else out


def combine(audiences: Sequence[Scored]) -> list[dict[str, Any]]:
    """The persona's breakdown: every term and part as the share-weighted mean of the audiences."""
    order: list[str] = []
    acc: dict[str, dict[str, Any]] = {}
    for a in audiences:
        for t in a.terms:
            key = "hype" if t.id in ("disappointment", "sleeper") else t.id
            if key not in acc:
                order.append(key)
                acc[key] = {"rating": 0.0, "hit": 0.0, "parts": {}, "why": [], "status": set(),
                            "weights": t.weights, "gate": t.gate, "kind": t.id}  # fmt: skip
            x = acc[key]
            x["rating"] += a.share * t.rating
            x["hit"] += a.share * t.hit
            x["status"].add(t.status)
            if t.gate is not None:
                x["gate"] = t.gate
            if t.why and t.why not in x["why"]:
                x["why"].append(t.why)
            for p in t.parts:
                q = x["parts"].setdefault(p.id, {"label": p.label, "rating": 0.0, "hit": 0.0,
                                                 "why": p.why, "share": 0.0})  # fmt: skip
                q["rating"] += a.share * p.points
                q["hit"] += a.share * p.logit
                q["share"] += a.share
    eta = sum(a.share * a.eta for a in audiences)
    shares = audiences[0].shares
    now = hit_probs(eta, shares)["hit"]
    out = []
    for k in order:
        x = acc[k]
        status = "ok" if "ok" in x["status"] else sorted(x["status"])[0]
        if k == "mood" and abs(x["rating"]) < 0.005:
            continue  # centred: it only separates the sub-audiences
        parts = sorted(x["parts"].items(), key=lambda kv: -abs(kv[1]["rating"]))
        out.append(
            {
                "id": k,
                "kind": x["kind"],
                "label": LABELS[k],
                "status": status,
                "points": _r(x["rating"]),
                "hit_points": _r(now - hit_probs(eta - x["hit"], shares)["hit"]),
                "logit": _r(x["hit"]),
                "weight": {t: _r(v) for t, v in x["weights"].items()},
                "gate": _r(x["gate"]),
                "why": " ".join(x["why"][:1]),
                "parts": [
                    {
                        "id": i,
                        "label": p["label"],
                        "points": _r(p["rating"]),
                        "logit": _r(p["hit"]),
                        "why": p["why"],
                        "audience_share": _r(p["share"], 2),
                    }
                    for i, p in parts
                ],
            }
        )
    return out


def features(s: FilmTerms) -> dict[str, dict[str, float]]:
    """Unweighted term values for the fit, gated and capped as they are when scored."""
    terms, _ = s.all()
    ones: Weights = {t: dict.fromkeys(FITTED, 1.0) for t in TARGETS}
    out: dict[str, dict[str, float]] = {t: dict.fromkeys(FITTED, 0.0) for t in TARGETS}
    gate = s.gate()
    for t in terms:
        if t.id in FITTED:
            t.finish(ones, gate, logit_cap=s.hit_scale * 0.25)
            out["rating"][t.id], out["hit"][t.id] = t.rating, t.hit
    return out


def percentile(values: Sequence[float], x: float) -> float | None:
    return round(100.0 * float(np.mean([v <= x for v in values])), 0) if values else None
