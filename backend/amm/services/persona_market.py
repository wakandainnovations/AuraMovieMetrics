"""What surrounded a film at its release, for the persona rating (P25): how much was expected of
it, what it clashed with, how fresh its type was and how its lead's image breaks went.

The rating is made before anything is shown to an audience. So the expected level comes only from
the budget and the lead's earlier films, never from trailers, teasers, songs or posts about it.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from amm.services.aura_history import letters, norm_name
from amm.services.freshness import History
from amm.services.image_break import for_film
from amm.services.persona_reception import without_film
from amm.services.persona_signals import is_big
from amm.services.persona_source import Film
from amm.services.persona_terms import Facts, Market
from amm.services.persona_traits import _r, shrink
from amm.taxonomy.archetypes import ArchetypeTaxonomy
from amm.taxonomy.persona_rating import PersonaRatingTaxonomy
from amm.taxonomy.personas import Persona, PersonaTaxonomy

HYPE_LABELS = {
    "budget": "Budget",
    "hero_scale": "Hero scale",
}


def film_key(title: str, release: date) -> tuple[str, int]:
    return norm_name(title), release.year


@dataclass
class Surroundings:
    """The film history, indexed for as-of lookups. Shared by every persona and every film."""

    films: list[Film]  # every film known, release order; as-of cuts are made per lookup
    tax: PersonaTaxonomy
    cfg: PersonaRatingTaxonomy
    today: date | None = None  # the as-of day of a film with no release date yet
    _by_lead: dict[str, list[Film]] = field(default_factory=dict)
    _by_lang: dict[str, list[Film]] = field(default_factory=dict)
    _scale: dict[tuple[str, date], float | None] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.films = sorted(self.films, key=lambda f: (f.release, f.key))
        by_lead: dict[str, list[Film]] = defaultdict(list)
        by_lang: dict[str, list[Film]] = defaultdict(list)
        for f in self.films:
            by_lang[f.language].append(f)
            for n in f.leads[:2]:
                by_lead[letters(n)].append(f)
        self._by_lead, self._by_lang = dict(by_lead), dict(by_lang)

    def day(self, facts: Facts) -> date | None:
        """The day a film is judged on: its release, or today when none is set."""
        return facts.release or self.today

    def hero_scale(self, lead: str | None, release: date) -> float | None:
        """Mean budget of the lead's last films before this one."""
        if not lead:
            return None
        k = (letters(lead), release)
        if k not in self._scale:
            xs = [f.budget for f in self._by_lead.get(k[0], []) if f.budget and f.release < release]
            xs = xs[-self.cfg.hype.hero_films :]
            self._scale[k] = sum(xs) / len(xs) if xs else None
        return self._scale[k]

    def reference(self, languages: Sequence[str], release: date) -> list[Film]:
        """The films of a market in the years before a release."""
        lo = release - timedelta(days=round(365.25 * self.cfg.hype.reference_years))
        out: list[Film] = []
        for lang in languages:
            fs = self._by_lang.get(lang, [])
            ds = [f.release for f in fs]
            out += fs[bisect_left(ds, lo) : bisect_left(ds, release)]
        return out

    def clash_with(self, facts: Facts, languages: Sequence[str], key: str | None) -> list[str]:
        if facts.release is None:
            return []
        days = self.tax.traits.clash.days
        return [
            g.title
            for lang in languages
            for g in self._by_lang.get(lang, [])
            if g.key != key
            and abs((g.release - facts.release).days) <= days
            and norm_name(g.title) != norm_name(facts.title)
            and is_big(g, self.tax)
        ]

    def hype(self, facts: Facts, key: str | None) -> dict[str, Any] | None:
        """The expected level: a weighted mean of percentiles in the film's own market."""
        c = self.cfg.hype
        day = self.day(facts)
        if day is None:
            return None
        ref = [f for f in self.reference([facts.language], day) if f.key != key]
        scale = self.hero_scale(facts.leads[0] if facts.leads else None, day)
        rows: list[tuple[str, float | None, list[float], str]] = [
            ("budget", facts.budget, [f.budget for f in ref if f.budget], "${:,.0f}"),
            (
                "hero_scale",
                scale,
                [
                    x
                    for f in ref
                    if f.leads and (x := self.hero_scale(f.leads[0], f.release)) is not None
                ],
                "${:,.0f} mean budget of the lead's last films",
            ),
        ]
        parts: list[dict[str, Any]] = []
        missing: list[str] = []
        for cid, x, vals, fmt in rows:
            if x is None or len(vals) < c.min_reference:
                missing.append(HYPE_LABELS[cid])
                continue
            pct = (sum(v < x for v in vals) + 0.5 * sum(v == x for v in vals)) / len(vals)
            parts.append(
                {
                    "id": cid,
                    "label": HYPE_LABELS[cid],
                    "value": round(x, 1),
                    "percentile": _r(pct),
                    "weight": c.components[cid],  # type: ignore[index]
                    "why": f"{fmt.format(x)}: above {pct:.0%} of {len(vals)} "
                    f"{facts.language.title()} films in the {c.reference_years} years before",
                }
            )
        w = sum(p["weight"] for p in parts)
        if not w:
            return {"level": None, "components": [], "missing": missing}
        return {
            "level": sum(p["weight"] * p["percentile"] for p in parts) / w,
            "components": parts,
            "missing": missing,
        }


def persona_market(facts: Facts, persona: Persona) -> list[str]:
    """The languages whose releases compete for this audience's attention."""
    return [facts.language] if facts.language in persona.languages else list(persona.languages)


def surround(
    facts: Facts,
    key: str | None,
    sur: Surroundings,
    persona: Persona,
    traits: Mapping[str, Any],
    history: History,
    atax: ArchetypeTaxonomy,
) -> Market:
    langs = persona_market(facts, persona)
    m = Market(clash_with=sur.clash_with(facts, langs, key))
    m.hype = sur.hype(facts, key)
    if facts.tags and (day := sur.day(facts)) is not None:
        lw = sur.tax.language_weights(persona)
        got = [
            (lw.get(x, 1.0), *history.markets[x].score(facts.tags, day))
            for x in langs
            if x in history.markets
        ]
        scored = [(w, i) for w, i, _ in got if i is not None]
        if got:
            states = got[0][2]
            m.fresh = {
                "index": _r(sum(w * i for w, i in scored) / sum(w for w, _ in scored))
                if scored
                else None,
                "archetypes": [
                    {"id": t["id"], "label": atax.label(t["id"]), "status": s.status,
                     "index": _r(s.index), "gap_months": _r(s.gap_months, 1)}
                    for t, s in zip(facts.tags, states, strict=True)
                ],
            }  # fmt: skip
    if facts.leads:
        m.image_break = for_film(traits.get("image_break") or {}, facts.leads[0], facts.tags, atax)
    return m


# --------------------------------------------------------------------------------------------
# The film's own posts out of the persona's traits
# --------------------------------------------------------------------------------------------
def without_entity(
    traits: Mapping[str, Any], entity: str | None, tax: PersonaTaxonomy
) -> dict[str, Any]:
    """Traits with one film's posts taken out of the people tables and the cross-language rows:
    what its audience said about this very film must not predict it."""
    out = dict(traits)
    if not entity:
        return out
    base = float((traits["base"].get("sentiment") or {}).get("weighted") or 0.0)
    pk, mc = tax.shrinkage.posts_k, tax.min_counts

    def fix(row: dict[str, Any], sent: Mapping[str, Any], min_n: int) -> dict[str, Any] | None:
        sums = row.get("by_entity") or {}
        own = sums.get(entity)
        if not own or sent.get("status") != "ok":
            return None
        n, ws, w, w2 = (sum(v[i] for v in sums.values()) - own[i] for i in range(4))
        if n < min_n or w <= 1e-9 or w2 <= 1e-12:
            return {"status": "not_enough_data", "delta": None, "own_posts": own[0]}
        d = shrink(ws / w - base, w * w / w2, pk)
        return {"status": "ok", "delta": _r(d), "net": _r(ws / w), "own_posts": own[0]}

    def person(row: dict[str, Any], min_n: int) -> dict[str, Any]:
        s = fix(row, row["sentiment"], min_n)
        if s is None:
            return row
        now = f"{s['delta']:+.2f} against the base" if s["delta"] is not None else "too few left"
        note = f" This film's own {s['own_posts']} posts are left out: sentiment {now}."
        return {**row, "sentiment": s, "rationale": row["rationale"] + note}

    out["people"] = {
        k: {
            **t,
            "index": [
                person(r, mc.supporting_posts if k == "supporting" else mc.person_posts)
                for r in t.get("index", [])
            ],
        }
        for k, t in traits.get("people", {}).items()
    }
    out["segments"] = {
        k: {**s, "heroes_index": [person(r, mc.person_posts) for r in s.get("heroes_index", [])]}
        for k, s in (traits.get("segments") or {}).items()
    }
    if traits.get("fanbase"):
        out["fanbase"] = without_film(traits["fanbase"], entity)
    cl = traits.get("cross_language") or {}
    rows = []
    for r in cl.get("languages", []):
        s = fix(r, r, mc.cross_language_posts)
        if s is not None:
            r = {**r, "status": s["status"], "delta": s["delta"],
                 "rationale": f"{r['rationale']} This film's own {s['own_posts']} posts are left "
                 "out."}  # fmt: skip
        rows.append(r)
    out["cross_language"] = {**cl, "languages": rows}
    return out


def log_similarity(a: float | None, b: float | None, scale: float) -> float | None:
    return math.exp(-abs(math.log(a / b)) / scale) if a and b else None
