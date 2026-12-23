"""Hero image break (P24): how a persona receives a lead actor's films *outside* their usual
archetypes, against the films inside them (a mass hero in a quiet drama). Pure functions.

- "Usual" is judged film by film from the actor's **earlier** films only: the archetypes that
  held at least `usual_share` of them. A film with at most `outside_max_overlap` of its weight in
  the usual archetypes is an image break; an actor with no usual archetype yet has none.
- The effect is mean residual outside minus mean residual inside, per target. A residual is the
  film's outcome against the persona's base rate from earlier films (services/freshness). It is
  shrunk towards 0 by the balanced sample size 2·out·in / (out + in).
- Per sub-audience the outcome is the net sentiment of its opinion posts linked to those films.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from amm.services.archetype_tags import Tag
from amm.services.aura_history import letters
from amm.services.freshness import TARGETS, History, Outcome
from amm.services.persona_signals import sign
from amm.services.persona_source import Post
from amm.services.persona_traits import NED, _r, shrink
from amm.taxonomy.archetypes import ArchetypeTaxonomy, ImageBreakCfg
from amm.taxonomy.personas import Persona


def usual(films: Sequence[Sequence[Tag]], cfg: ImageBreakCfg) -> list[tuple[str, float]]:
    """The archetypes with at least `usual_share` of these films' weight, largest first."""
    if len(films) < cfg.min_prior_films:
        return []
    w: dict[str, float] = defaultdict(float)
    for tags in films:
        for t in tags:
            w[t["id"]] += t["weight"]
    out = [(k, v / len(films)) for k, v in w.items() if v / len(films) >= cfg.usual_share]
    out.sort(key=lambda x: (-x[1], x[0]))
    return out[: cfg.max_usual]


def overlap(tags: Sequence[Tag], usual_ids: Iterable[str]) -> float:
    ids = set(usual_ids)
    return float(sum(t["weight"] for t in tags if t["id"] in ids))


@dataclass
class Placed:
    outcome: Outcome
    outside: bool


def place(outs: Sequence[Outcome], cfg: ImageBreakCfg) -> list[Placed]:
    """Each of an actor's films as inside or outside their image at the time (films before the
    actor had one are left out). `outs` in release order."""
    placed: list[Placed] = []
    for i, o in enumerate(outs):
        earlier = [p.tags for p in outs[:i] if p.film.release < o.film.release]
        ids = [a for a, _ in usual(earlier, cfg)]
        if ids:
            placed.append(Placed(o, overlap(o.tags, ids) <= cfg.outside_max_overlap))
    return placed


def break_effect(
    out: Sequence[float], inside: Sequence[float], cfg: ImageBreakCfg, min_n: int, k: float
) -> dict[str, Any]:
    r: dict[str, Any] = {"n_outside": len(out), "n_inside": len(inside)}
    if len(out) < min_n or len(inside) < min_n:
        return r | {"status": NED}
    raw = float(np.mean(out)) - float(np.mean(inside))
    n = 2 * len(out) * len(inside) / (len(out) + len(inside))
    return r | {
        "status": "ok",
        "outside": _r(float(np.mean(out))),
        "inside": _r(float(np.mean(inside))),
        "raw_delta": _r(raw),
        "delta": _r(shrink(raw, n, k)),
    }


def image_break_trait(
    h: History,
    persona: Persona,
    atax: ArchetypeTaxonomy,
    posts: Sequence[Post] = (),
    segments: Sequence[tuple[str, str]] = (),
    posts_k: float = 30.0,
) -> dict[str, Any]:
    """The persona's image-break table. `posts` are its genuine opinion posts; `segments` its
    sub-audiences as (id, label)."""
    cfg = atax.image_break
    by_hero: dict[str, list[Outcome]] = defaultdict(list)
    for lang in persona.languages:
        for o in h.outcomes.get(lang, []):
            if o.tags:
                for name in o.film.leads[: cfg.max_billing]:
                    by_hero[name].append(o)
    by_film: dict[str, list[Post]] = defaultdict(list)
    for p in posts:
        if p.film_key and p.polarity is not None:
            by_film[p.film_key].append(p)
    rows: list[dict[str, Any]] = []
    with_image = 0
    for name, outs in by_hero.items():
        outs.sort(key=lambda o: (o.film.release, o.film.key))
        now = usual([o.tags for o in outs], cfg)
        placed = place(outs, cfg)
        if now:
            with_image += 1
        effects = {}
        for t in TARGETS:
            sides: dict[bool, list[float]] = {True: [], False: []}
            for pl in placed:
                if t in pl.outcome.residual:
                    sides[pl.outside].append(pl.outcome.residual[t])
            effects[t] = break_effect(sides[True], sides[False], cfg, cfg.min_films, cfg.shrink_k)
        if all(e["status"] != "ok" for e in effects.values()):
            continue
        outside = [pl.outcome for pl in placed if pl.outside]
        labels = [{"id": a, "label": atax.label(a), "share": _r(s)} for a, s in now]
        rows.append(
            {
                "key": f"image_break:{name}",
                "name": name,
                "films": len(outs),
                "usual": labels,
                **effects,
                "outside_films": [
                    {
                        "title": o.film.title,
                        "release": o.film.release.isoformat(),
                        "archetypes": [atax.label(g["id"]) for g in o.tags],
                        "rating_residual": _r(o.residual.get("rating")),
                        "hit_residual": _r(o.residual.get("hit")),
                    }
                    for o in outside[-5:]
                ],
                "segments": _segments(placed, by_film, segments, cfg, posts_k),
                "rationale": _why(name, labels, effects),
            }
        )

    def size(r: dict[str, Any]) -> float:
        # comparable across targets: rating points, and hit share scaled to them
        rating, hit = (float(r[t].get("delta") or 0) for t in TARGETS)
        return max(abs(rating), 2 * abs(hit))

    rows.sort(key=lambda r: (-size(r), r["name"]))
    return {
        "status": "ok" if rows else NED,
        "rows": rows[: cfg.table_rows],
        # what for_film needs, for every lead with a measured effect (rows are cut for display)
        "index": [
            {
                "name": r["name"],
                "usual": [u["id"] for u in r["usual"]],
                **{t: {"status": r[t]["status"], "delta": r[t].get("delta")} for t in TARGETS},
                "rationale": r["rationale"],
            }
            for r in rows
        ],
        "with_data": len(rows),
        "leads": len(by_hero),
        "leads_with_image": with_image,
        "rule": (
            f"Leads billed in the first {cfg.max_billing}. Usual = at least {cfg.usual_share:.0%} "
            f"of their earlier films (≥ {cfg.min_prior_films}); an image break has at most "
            f"{cfg.outside_max_overlap:.0%} of its weight there. ≥ {cfg.min_films} films on each "
            "side; shrunk for small n."
        ),
    }


def _segments(
    placed: Sequence[Placed],
    by_film: dict[str, list[Post]],
    segments: Sequence[tuple[str, str]],
    cfg: ImageBreakCfg,
    posts_k: float,
) -> dict[str, Any]:
    out = {}
    for sid, label in segments:
        sides: dict[bool, list[float]] = {True: [], False: []}
        for pl in placed:
            for p in by_film.get(pl.outcome.film.key, []):
                if sid in p.segments:
                    sides[pl.outside].append(float(sign(p.polarity)))
        out[sid] = {
            "label": label,
            **break_effect(sides[True], sides[False], cfg, cfg.min_segment_posts, posts_k),
        }
    return out


def _why(name: str, labels: list[dict[str, Any]], eff: dict[str, dict[str, Any]]) -> str:
    parts = []
    r, x = eff["rating"], eff["hit"]
    if r["status"] == "ok":
        parts.append(
            f"rated {r['delta']:+.2f} outside their usual type "
            f"({r['n_outside']} films vs {r['n_inside']} inside)"
        )
    if x["status"] == "ok":
        parts.append(
            f"hit rate {x['delta'] * 100:+.0f} pts ({x['n_outside']} vs {x['n_inside']} films)"
        )
    usual_ = ", ".join(a["label"] for a in labels) or "no single type today"
    return f"{name} (usually {usual_}): " + "; ".join(parts) + "."


def for_film(
    trait: dict[str, Any], hero: str, tags: Sequence[Tag], atax: ArchetypeTaxonomy
) -> dict[str, Any] | None:
    """For P25: is this film an image break for its hero, and what did past ones do? None when
    the hero has no measured trait."""
    rows = trait.get("index") or trait.get("rows", [])
    row = next((r for r in rows if letters(r["name"]) == letters(hero)), None)
    if row is None or not row["usual"] or not tags:
        return None
    share = overlap(tags, [u if isinstance(u, str) else u["id"] for u in row["usual"]])
    return {
        "hero": hero,
        "overlap": _r(share),
        "is_break": share <= atax.image_break.outside_max_overlap,
        "rating": row["rating"].get("delta"),
        "hit": row["hit"].get("delta"),
        "rationale": row["rationale"],
    }
