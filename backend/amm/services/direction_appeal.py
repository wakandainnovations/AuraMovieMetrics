"""How much of the audience will praise the direction (0-100 %), next to the strict score.

The strict score says how good the direction is; viewers are kinder: when they mention a director
at all they mostly praise. So the prediction starts from the usual share of praise in other films'
audience summaries and moves with the strict score against the other films we judged:

    logit(share) = logit(usual share) + level + slope * (score - average score) / 10

With enough films, `level` and `slope` are learned (`choose`), as long as that predicts films it
has not seen better. The film's own summary is left out everywhere, so it works before a release.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from amm.taxonomy.direction_appeal import DirectionAppeal, load_direction_appeal


@dataclass(frozen=True)
class Known:
    """A film we judged whose audience was clear enough about the direction."""

    movie_id: int
    entity_id: int
    title: str
    score: float  # our strict direction score
    share: float  # % of the posts about the direction that praise it


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def _pct(x: float) -> float:
    return 100 / (1 + math.exp(-x))


def usual_share(shares: Sequence[float], cfg: DirectionAppeal) -> float:
    """Mean % of praise, every film once, held back by `base_films` films split evenly."""
    return (sum(shares) + 50.0 * cfg.base_films) / (len(shares) + cfg.base_films)


def average_score(scores: Sequence[float], cfg: DirectionAppeal) -> float:
    c = cfg.center
    return (sum(scores) + c.score * c.films) / (len(scores) + c.films)


def predict(
    score: float, usual: float, center: float, level: float, slope: float
) -> float:  # fmt: skip
    return _pct(_logit(usual / 100) + level + slope * (score - center) / 10)


def fit(films: Sequence[Known], usual: float, center: float, cfg: DirectionAppeal
        ) -> tuple[float, float]:  # fmt: skip
    """(level, slope) with the least squared error, pulled towards (0, the slope we set)."""
    levels, slopes = np.arange(-2.0, 2.01, 0.1), np.arange(0.0, 2.01, 0.05)
    a, b = np.meshgrid(levels, slopes, indexing="ij")
    cost = cfg.fit.ridge * (a**2 + (b - cfg.slope) ** 2)
    for f in films:
        z = _logit(usual / 100) + a + b * (f.score - center) / 10
        cost = cost + (1 / (1 + np.exp(-z)) - f.share / 100) ** 2 / len(films)
    i, j = np.unravel_index(int(np.argmin(cost)), cost.shape)
    return float(levels[i]), float(slopes[j])


def _one(film: Known, films: Sequence[Known], shares: Mapping[int, float], learned: bool,
         cfg: DirectionAppeal) -> float:  # fmt: skip
    """The film's prediction from the other films only."""
    others = [f for f in films if f.movie_id != film.movie_id]
    usual = usual_share([x for i, x in shares.items() if i != film.entity_id], cfg)
    center = average_score([f.score for f in others], cfg)
    level, slope = fit(others, usual, center, cfg) if learned else (0.0, cfg.slope)
    return predict(film.score, usual, center, level, slope)


def errors(films: Sequence[Known], shares: Mapping[int, float], cfg: DirectionAppeal
           ) -> dict[str, float]:  # fmt: skip
    """Average miss in % points, each film predicted from the others: `usual` (the same share for
    every film: what any method must beat), `set`, and `learned` once there are enough films."""
    if len(films) < 2:
        return {}

    def miss(p: Sequence[float]) -> float:
        return round(float(np.mean([abs(x - f.share) for x, f in zip(p, films, strict=True)])), 1)

    out = {
        "usual": miss(
            [usual_share([x for i, x in shares.items() if i != f.entity_id], cfg) for f in films]
        ),
        "set": miss([_one(f, films, shares, False, cfg) for f in films]),
    }
    if len(films) >= cfg.fit.min_films:
        out["learned"] = miss([_one(f, films, shares, True, cfg) for f in films])
    return out


def appeal(
    movie_id: int,
    entity_id: int | None,
    score: float,
    films: Sequence[Known],
    judged: Mapping[int, float],
    shares: Mapping[int, float],
    cfg: DirectionAppeal | None = None,
) -> dict[str, Any]:
    """The prediction for one film. `films`: judged films with a clear audience opinion; `judged`:
    every judged film's score; `shares`: entity → % of praise, all films with a summary. The film
    itself is taken out of each."""
    cfg = cfg or load_direction_appeal()
    films = [f for f in films if f.movie_id != movie_id]
    shares = {i: x for i, x in shares.items() if i != entity_id}
    others = [v for i, v in judged.items() if i != movie_id]
    usual, center = usual_share(list(shares.values()), cfg), average_score(others, cfg)
    err = errors(films, shares, cfg)
    learned = "learned" in err and err["learned"] <= err["set"] - cfg.fit.accept
    level, slope = fit(films, usual, center, cfg) if learned else (0.0, cfg.slope)
    value = predict(score, usual, center, level, slope)
    side = "above" if score > center else "below" if score < center else "at"
    how = (
        f"Learned from {len(films)} watched films."
        if learned
        else f"Learns from our own films once {cfg.fit.min_films} have a clear audience opinion "
        f"of the direction ({len(films)} other{'' if len(films) == 1 else 's'} now)."
    )
    return {
        "value": round(value, 1),
        "liked": value >= cfg.liked_from,
        "liked_from": cfg.liked_from,
        "score": round(score, 1),
        "usual": round(usual, 1),
        "usual_films": len(shares),
        "average_score": round(center, 1),
        "films": len(films),
        "learned": learned,
        "errors": err,
        "why": (
            f"Viewers who mention the direction praise it {usual:.0f}% of the time over "
            f"{len(shares)} other films. Our direction score of {score:.0f} is {side} the average "
            f"of {center:.0f}. {how}"
        ),
    }
