"""What watched films taught us, applied to another film (P26e). `watched_learning` collects it.

- `correct`: the misses of the other watched films → points added to a rating. A Gaussian process
  over films: all share a part of the miss, films of one language share more, and with enough films
  the miss may depend on what we measured. With few films it moves little; it approaches their
  average miss as they agree.
- `shifts`: the other films' audience summaries → how much higher or lower each score is read.

A film's own Whistle and summary are always left out of what is applied to it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.db.models import ModelVersion
from amm.services.movie_scorecard import exact_verdict
from amm.taxonomy.learning import LearningTaxonomy, RatingLearning, load_learning

KIND = "watched_learning"
NOT_MENTIONED = "Our strengths and fixes do not mention this."
PENALTIES = ("sagging_middle", "second_half_drop", "drag_share")


@dataclass
class Lesson:
    """One watched film with a Whistle."""

    movie_id: int
    slug: str
    title: str
    language: str
    whistle: float
    plain: float  # our rating without this learning (and without the film's own Whistle)
    x: dict[str, float]  # what we measured: `va`, the components, the penalties
    since: str  # the day it was first learned from
    # score → the points it was short of (+) or over (-) the target, and what the audience said
    scores: dict[str, dict[str, Any]] = field(default_factory=dict)
    points: dict[str, Any] | None = None  # what the audience said against what we said

    @property
    def miss(self) -> float:
        """Whistle minus rating: what should have been added."""
        return self.whistle - self.plain


@dataclass
class Learned:
    points: float
    parts: list[dict[str, Any]]
    films: int
    version: str
    why: str


def settle_points(
    points: Mapping[str, Any], aspects: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """`points` with today's scores: where no strength or fix of ours was matched, our score says
    whether we agreed. Done again on every read, because a film can be scored after its points were
    compared, and the page shows both side by side."""
    now = {a["aspect"]: a for a in aspects}
    items = []
    for x in points["items"]:
        a = now.get(x["aspect"])
        if x["ours"] is None and a is not None:
            if a["agree"] is not None:
                status, why = (
                    ("said" if a["agree"] else "opposite"),
                    f"Our score is {a['score']:.0f}.",
                )
            elif x["status"] in ("said", "opposite"):  # it had a score, and has none now
                llm = points["method"] == "llm"
                status, why = ("missed", NOT_MENTIONED) if llm else ("unknown", "")
            else:
                status, why = x["status"], x["why"]
            x = {**x, "status": status, "why": why}
        items.append(x)
    n = Counter(x["status"] for x in items)
    return {
        **points,
        "items": items,
        "compared": len(items) - n["unknown"],
        **{k: n[k] for k in ("said", "opposite", "missed")},
    }


def measured(rating: Mapping[str, Any]) -> dict[str, float]:
    """The numbers of a scorecard's rating block that a miss may depend on."""
    va = exact_verdict(rating)
    out = {} if va is None else {"va": va}
    for k, v in (rating.get("components") or {}).items():
        if v and v.get("value") is not None:
            out[str(k)] = float(v["value"])
    pens = rating.get("penalties") or {}
    return out | {k: float(pens.get(k) or 0.0) for k in PENALTIES}


def _scale(metric: str, cfg: RatingLearning) -> float:
    s = cfg.scales
    return s.va if metric == "va" else s.penalty if metric in PENALTIES else s.score


def _solve(
    lessons: Sequence[Lesson], languages: Mapping[str, float], x: Mapping[str, float], kind: str,
    cfg: RatingLearning,
) -> tuple[float, float]:  # fmt: skip
    """(points for every film alike or for its language, points for what we measured)."""
    use = cfg.kinds[kind].metrics
    center = {
        k: float(np.mean([g.x[k] for g in lessons if k in g.x] or [x.get(k, 0.0)])) for k in use
    }

    def z(v: Mapping[str, float]) -> list[float]:  # not measured: the average film
        return [(v.get(k, center[k]) - center[k]) / _scale(k, cfg) for k in use]

    def level(a: str, w: Mapping[str, float]) -> float:
        return cfg.shared**2 + cfg.language**2 * float(w.get(a, 0.0))

    per = cfg.metrics**2 / max(1, len(use))
    n = len(lessons)
    Z = np.array([z(g.x) for g in lessons], dtype=float).reshape(n, len(use))
    K = np.array([[level(a.language, {b.language: 1.0}) for b in lessons] for a in lessons])
    miss = np.array([g.miss for g in lessons])
    alpha = np.linalg.solve(K + per * Z @ Z.T + cfg.noise**2 * np.eye(n), miss)
    alike = np.array([level(g.language, languages) for g in lessons])
    return float(alike @ alpha), float(per * (Z @ np.array(z(x), dtype=float)) @ alpha)


def predict(
    lessons: Sequence[Lesson], languages: Mapping[str, float], x: Mapping[str, float], kind: str,
    cfg: RatingLearning,
) -> tuple[float, float]:  # fmt: skip
    """`_solve`, both parts scaled so that together they stay within the cap."""
    if kind == "none" or not lessons:
        return 0.0, 0.0
    a, b = _solve(lessons, languages, x, kind, cfg)
    k = min(1.0, cfg.cap / abs(a + b)) if abs(a + b) > 1e-12 else 1.0
    return a * k, b * k


def loo(lessons: Sequence[Lesson], kind: str, cfg: RatingLearning) -> list[float]:
    """Every film's miss (rating minus Whistle) when only the other films taught us."""
    return [
        _bound(g.plain + sum(predict(_others(lessons, g), {g.language: 1.0}, g.x, kind, cfg)))
        - g.whistle
        for g in lessons
    ]


def _others(lessons: Sequence[Lesson], g: Lesson) -> list[Lesson]:
    return [h for h in lessons if h is not g]


def _bound(v: float) -> float:
    return min(10.0, max(1.0, v))


def choose(lessons: Sequence[Lesson], cfg: RatingLearning) -> tuple[str, dict[str, float]]:
    """The simplest kind that no more detailed one clearly beats, and each kind's average miss."""
    mae: dict[str, float] = {}
    best = "none"
    if lessons:
        mae["none"] = float(np.mean(np.abs(loo(lessons, "none", cfg))))
    for name, k in cfg.kinds.items():
        if len(lessons) < k.min_films:
            continue
        mae[name] = float(np.mean(np.abs(loo(lessons, name, cfg))))
        if mae[name] <= mae[best] - cfg.accept_mae:
            best = name
    return best, mae


def replay(lessons: Sequence[Lesson], cfg: RatingLearning) -> list[dict[str, Any]]:
    """The films in the order they were learned from, each rated with only the lessons before it."""
    order = sorted(lessons, key=lambda g: (g.since, g.movie_id))
    out = []
    for i, g in enumerate(order):
        before = order[:i]
        kind, _ = choose(before, cfg)
        now = _bound(g.plain + sum(predict(before, {g.language: 1.0}, g.x, kind, cfg)))
        out.append(
            {
                "movie_id": g.movie_id,
                "title": g.title,
                "learned_from": i if kind != "none" else 0,
                "whistle": g.whistle,
                "plain": round(g.plain, 2),
                "rating": round(now, 2),
                "plain_miss": round(g.plain - g.whistle, 2),
                "miss": round(now - g.whistle, 2),
            }
        )
    return out


# --------------------------------------------------------------------------------------------
# The version in use
# --------------------------------------------------------------------------------------------
def newest(s: Session) -> ModelVersion | None:
    q = select(ModelVersion).where(ModelVersion.kind == KIND, ModelVersion.status == "active")
    return s.scalars(q.order_by(ModelVersion.id.desc()).limit(1)).first()


def left_out_of(v: ModelVersion | None) -> list[Lesson]:
    """Films that teach nothing (learning.yaml: leave_out), kept for their own pages."""
    return [] if v is None else [Lesson(**g) for g in v.weights.get("left_out", [])]


def lessons_of(v: ModelVersion | None) -> list[Lesson]:
    return [Lesson(**g) for g in v.weights["lessons"]] if v is not None else []


def to_json(g: Lesson) -> dict[str, Any]:
    return asdict(g)


def without(lessons: Sequence[Lesson], movie_id: int | None, slug: str | None) -> list[Lesson]:
    return [g for g in lessons if g.movie_id != movie_id and g.slug != slug]


def correct(
    s: Session, languages: Mapping[str, float], x: Mapping[str, float], *,
    movie_id: int | None = None, slug: str | None = None,
) -> Learned | None:  # fmt: skip
    """The points a film we watched gets from the others, or None when there is nothing to apply."""
    v = newest(s)
    if v is None or v.weights["kind"] == "none" or "va" not in x:
        return None
    cfg = load_learning().rating
    lessons = without(lessons_of(v), movie_id, slug)
    if not lessons:
        return None
    a, b = predict(lessons, languages, x, v.weights["kind"], cfg)
    n, mean = len(lessons), float(np.mean([g.miss for g in lessons]))
    side = "low" if mean > 0 else "high"
    why = (
        f"We rated {n} other watched film{'s' if n > 1 else ''} {abs(mean):.1f} points too {side} "
        "on average against their Whistle."
    )
    parts = [{"id": "learned:level", "label": "Our usual miss", "points": a, "why": why}]
    if cfg.kinds[v.weights["kind"]].metrics:
        detail = "Films we measured like this one were missed by more or less than the rest."
        parts.append(
            {"id": "learned:metrics", "label": "What we measured", "points": b, "why": detail}
        )
    return Learned(round(a + b, 4), parts, n, v.version, why)


# --------------------------------------------------------------------------------------------
# Scores against the audience summaries
# --------------------------------------------------------------------------------------------
def shift_of(rows: Sequence[Mapping[str, Any]], good_at: float, cfg: LearningTaxonomy) -> float:
    """The smallest move of a score that puts it on the audience's side of the target in most
    films: least squares over the films it would still get wrong, held back by `ridge_films`."""
    c = cfg.scores
    grid = np.arange(-c.cap, c.cap + 0.25, 0.5)
    cost = c.ridge_films * grid**2
    for r in rows:
        gap = good_at - (float(r["value"]) + grid)
        cost = cost + np.maximum(0.0, gap if r["liked"] else -gap) ** 2
    best = np.flatnonzero(cost <= cost.min() + 1e-9)
    return float(min(grid[best], key=abs))


def shifts(
    lessons: Sequence[Lesson],
    good_at: float,
    cfg: LearningTaxonomy,
    works_at: Mapping[str, float] | None = None,
) -> dict[str, dict[str, Any]]:
    """Score → {shift, films, agreed, why}, for the scores enough audiences were clear about.
    `works_at`: scores that count as working from another value than `good_at`."""
    out: dict[str, dict[str, Any]] = {}
    for key in sorted({k for g in lessons for k in g.scores}):
        rows = [g.scores[key] for g in lessons if key in g.scores]
        if len(rows) < cfg.scores.min_films:
            continue
        mark = (works_at or {}).get(key, good_at)
        shift = shift_of(rows, mark, cfg)
        agreed = sum((float(r["value"]) >= mark) == bool(r["liked"]) for r in rows)
        n = len(rows)
        why = f"Audiences agreed with this score in {agreed} of {n} films."
        if shift:
            why += f" We are too {'harsh' if shift > 0 else 'kind'} here, so it is read as "
            why += f"{abs(shift):g} points {'higher' if shift > 0 else 'lower'}."
        out[key] = {"shift": shift, "films": n, "agreed": agreed, "why": why}
    return out


def shifts_for(
    s: Session,
    movie_id: int,
    slug: str | None,
    good_at: float,
    works_at: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    v = newest(s)
    return shifts(without(lessons_of(v), movie_id, slug), good_at, load_learning(), works_at)


def fix_factor(value: float, target: float, shift: float, cfg: LearningTaxonomy) -> float:
    """How much of a fix's gain is left once the score is read as audiences taught us."""
    lo, hi = cfg.scores.impact
    return min(hi, max(lo, (target - value - shift) / (target - value))) if target > value else 1.0
