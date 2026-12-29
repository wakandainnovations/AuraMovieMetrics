"""What real audiences said about released films.

- `reception`: a persona trait from the audience summaries (`film_audience_feedback`). Every film
  counts once per aspect, however many posts it has, so one much-discussed film cannot speak for
  the audience. Each film also says whether fans and everyone else agreed on it.
- `fanbase`: how many fan posts the people of a persona's films have, film by film, so a film's own
  posts can be left out when that film is rated (`for_film`).
- `check`: one analysed film, our scores against what its audience liked and disliked.

A film's own reception never enters its rating.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from amm.services.aura_history import letters
from amm.services.persona_signals import sign
from amm.services.persona_source import Feedback, Post
from amm.taxonomy.reception import ReceptionTaxonomy, load_reception

if TYPE_CHECKING:
    from amm.services.persona_traits import Ctx

ROLES = {"lead": "lead", "director": "director", "music_director": "music director"}


def _r(x: float | None, nd: int = 3) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), nd)


def net(liked: int, disliked: int) -> float | None:
    n = liked + disliked
    return (liked - disliked) / n if n else None


def side(liked: int, disliked: int, cfg: ReceptionTaxonomy) -> str:
    """liked | disliked | mixed | few (too few posts to say)."""
    x = net(liked, disliked)
    if x is None or liked + disliked < cfg.summaries.clear_posts:
        return "few"
    if abs(x) < cfg.summaries.clear_net:
        return "mixed"
    return "liked" if x > 0 else "disliked"


def _count(rows: Iterable[Feedback], polarity: str) -> int:
    return sum(r.post_count for r in rows if r.polarity == polarity)


def _lines(rows: Iterable[Feedback], polarity: str, k: int) -> list[dict[str, Any]]:
    got = sorted(
        (r for r in rows if r.polarity == polarity and r.detail), key=lambda r: -r.post_count
    )
    return [
        {"film": r.film, "subject": r.subject, "text": r.detail, "posts": r.post_count}
        for r in got[:k]
    ]


# --------------------------------------------------------------------------------------------
# Fans against everyone else
# --------------------------------------------------------------------------------------------
def fan_authors(posts: Iterable[Post]) -> set[str]:
    return {p.author for p in posts if p.kind == "fan" and p.author}


def fan_split(posts: Iterable[Post], fans: set[str], cfg: ReceptionTaxonomy) -> dict[str, Any]:
    """Net sentiment of one film's opinion posts by fans and by everyone else. Posts without a
    known author are left out: nobody can say which side they are on."""
    a: list[int] = []
    b: list[int] = []
    for p in posts:
        if p.kind == "opinion" and p.polarity is not None and p.author:
            (a if p.author in fans else b).append(sign(p.polarity))
    out: dict[str, Any] = {
        "fan_posts": len(a),
        "other_posts": len(b),
        "fan_net": _r(float(np.mean(a))) if a else None,
        "other_net": _r(float(np.mean(b))) if b else None,
        "gap": None,
        "driver": "not_enough_data",
    }
    if min(len(a), len(b)) >= cfg.fans.min_posts:
        gap = float(np.mean(a) - np.mean(b))
        out["gap"] = _r(gap)
        out["driver"] = (
            "fans" if gap >= cfg.fans.gap else "critics" if gap <= -cfg.fans.gap else "everyone"
        )
    return out


# --------------------------------------------------------------------------------------------
# The persona's reception trait
# --------------------------------------------------------------------------------------------
def reception(c: Ctx, cfg: ReceptionTaxonomy | None = None) -> dict[str, Any]:
    cfg = cfg or load_reception()
    k = cfg.summaries
    by_film: dict[int, list[Feedback]] = defaultdict(list)
    for f in c.data.feedback:
        if f.language in c.persona.languages and f.polarity in ("liked", "disliked"):
            by_film[f.entity_id].append(f)
    use = {
        i: rows
        for i, rows in by_film.items()
        if sum(r.post_count for r in rows) >= k.min_film_posts
    }
    fans = fan_authors(c.data.posts)
    posts: dict[str, list[Post]] = defaultdict(list)
    for r in c.home:
        e = c.data.entities.get(r.post.entity or "")
        # what people say before a release is anticipation, not a reaction to the film
        if e is not None and e.release is not None and r.post.at.date() >= e.release:
            posts[e.name].append(r.post)

    films: list[dict[str, Any]] = []
    for i, rows in use.items():
        liked, disliked = _count(rows, "liked"), _count(rows, "disliked")
        name = rows[0].film or ""
        films.append(
            {
                "key": f"reception:{i}",
                "film": name,
                "language": rows[0].language,
                "liked": liked,
                "disliked": disliked,
                "net": _r(net(liked, disliked)),
                "praise": _lines([r for r in rows if r.aspect != "overall"], "liked", k.examples),
                "criticism": _lines(
                    [r for r in rows if r.aspect != "overall"], "disliked", k.examples
                ),
                **fan_split(posts.get(name, []), fans, cfg),
            }
        )
    films.sort(key=lambda f: (-(f["net"] or 0), f["film"]))

    aspects: list[dict[str, Any]] = []
    for a in {r.aspect for rows in use.values() for r in rows}:
        per = {i: [r for r in rows if r.aspect == a] for i, rows in use.items()}
        # one or two posts about an aspect do not speak for a film's audience
        per = {i: x for i, x in per.items() if sum(r.post_count for r in x) >= k.clear_posts}
        nets = [
            x
            for rows in per.values()
            if (x := net(_count(rows, "liked"), _count(rows, "disliked"))) is not None
        ]
        sides = [side(_count(r, "liked"), _count(r, "disliked"), cfg) for r in per.values()]
        flat = [r for rows in per.values() for r in rows]
        ok = len(nets) >= k.min_films
        aspects.append(
            {
                "key": f"summary:{a}",
                "aspect": a,
                "label": cfg.label(a),
                "status": "ok" if ok else "not_enough_data",
                "films": len(nets),
                "net": _r(float(np.mean(nets))) if ok else None,
                "liked_in": sides.count("liked"),
                "disliked_in": sides.count("disliked"),
                "praise": _lines(flat, "liked", k.examples),
                "criticism": _lines(flat, "disliked", k.examples),
            }
        )
    aspects.sort(key=lambda x: (x["status"] != "ok", -x["films"], x["aspect"]))
    gaps = [f["gap"] for f in films if f["gap"] is not None]
    return {
        "version": cfg.version,
        "films": films,
        "aspects": aspects,
        "fan_gap": {
            "films": len(gaps),
            "mean": _r(float(np.mean(gaps))) if len(gaps) >= k.min_films else None,
            "fan_driven": [f["film"] for f in films if f["driver"] == "fans"],
        },
    }


# --------------------------------------------------------------------------------------------
# Fanbases
# --------------------------------------------------------------------------------------------
def fanbase(c: Ctx, cfg: ReceptionTaxonomy | None = None) -> dict[str, Any]:
    cfg = cfg or load_reception()
    by: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    accounts: dict[str, set[str]] = defaultdict(set)
    for r in c.fans:
        for n in r.post.people:
            by[n][r.post.entity or ""] += 1
            if r.post.author:
                accounts[n].add(r.post.author)
    rows: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for n, ent in by.items():
        person = c.gaz.people.get(n)
        roles = [lab for role, lab in ROLES.items() if person and role in person.roles]
        if not roles:
            continue
        posts = sum(ent.values())
        index[letters(n) or n] = {"name": n, "by_entity": dict(ent)}
        if posts >= cfg.fanbase.min_fan_posts:
            rows.append(
                {
                    "key": f"fanbase:{n}",
                    "name": n,
                    "roles": roles,
                    "gender": c.data.genders.get(n),
                    "fan_posts": posts,
                    "accounts": len(accounts[n]),
                    "films": len([e for e in ent if e]),
                }
            )
    rows.sort(key=lambda x: (-x["accounts"], -x["fan_posts"], x["name"]))
    return {"rows": rows[: cfg.fanbase.table_rows], "with_fans": len(rows), "index": index}


def without_film(block: Mapping[str, Any], entity: str) -> dict[str, Any]:
    """The fanbases without the fan posts about one film."""
    index = {
        k: {**v, "by_entity": {e: n for e, n in v["by_entity"].items() if e != entity}}
        for k, v in (block.get("index") or {}).items()
    }
    return {**block, "index": index}


def for_film(
    block: Mapping[str, Any],
    leads: Sequence[str],
    director: str | None,
    music_director: str | None,
    cfg: ReceptionTaxonomy | None = None,
) -> tuple[float, list[tuple[str, str, int]]]:
    """(strength, [(role, name, fan posts)]). Strength = the role-weighted sum of log(1 + posts):
    the step from 10 to 100 fan posts counts like the one from 100 to 1,000."""
    cfg = cfg or load_reception()
    named = {
        "lead_1": leads[0] if leads else None,
        "lead_2": leads[1] if len(leads) > 1 else None,
        "director": director,
        "music_director": music_director,
    }
    index = block.get("index") or {}
    total, found = 0.0, []
    for role, w in cfg.fanbase.roles.items():
        name = named[role]
        row = index.get(letters(name) or name) if name else None
        n = sum(row["by_entity"].values()) if row else 0
        if name and n:
            total += w * math.log1p(n)
            found.append((str(role), name, n))
    return total, found


# --------------------------------------------------------------------------------------------
# Our scores against one film's audience
# --------------------------------------------------------------------------------------------
def check(
    rows: Sequence[Feedback], scores: Mapping[str, float], good_at: float,
    works_at: Mapping[str, float] | None = None, cfg: ReceptionTaxonomy | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Per aspect: what the audience said, what we measured, and whether the two agree."""
    cfg = cfg or load_reception()
    by: dict[str, list[Feedback]] = defaultdict(list)
    for r in rows:
        if r.polarity in ("liked", "disliked"):
            by[r.aspect].append(r)
    items: list[dict[str, Any]] = []
    for a, rs in by.items():
        liked, disliked = _count(rs, "liked"), _count(rs, "disliked")
        keys = [s for s in (cfg.aspects[a].scores if a in cfg.aspects else []) if s in scores]
        ours = sum(scores[s] for s in keys) / len(keys) if keys else None
        marks = [(works_at or {}).get(s, good_at) for s in keys]
        mark = sum(marks) / len(marks) if marks else good_at
        audience = side(liked, disliked, cfg)
        verdict = None if ours is None else "works" if ours >= mark else "needs_work"
        agree = (
            None
            if verdict is None or audience in ("few", "mixed")
            else (verdict == "works") == (audience == "liked")
        )
        items.append(
            {
                "aspect": a,
                "label": cfg.label(a),
                "liked": liked,
                "disliked": disliked,
                "audience": audience,
                "score": _r(ours, 1),
                "verdict": verdict,
                "agree": agree,
                "praise": _lines(rs, "liked", cfg.summaries.examples),
                "criticism": _lines(rs, "disliked", cfg.summaries.examples),
            }
        )
    items.sort(key=lambda x: (x["agree"] is None, -(x["liked"] + x["disliked"])))
    judged = [x for x in items if x["agree"] is not None]
    liked, disliked = _count(rows, "liked"), _count(rows, "disliked")
    return {
        "posts": liked + disliked,
        "liked": liked,
        "disliked": disliked,
        "net": _r(net(liked, disliked)),
        "aspects": items,
        "compared": len(judged),
        "agreed": sum(1 for x in judged if x["agree"]),
        "good_at": good_at,
    }
