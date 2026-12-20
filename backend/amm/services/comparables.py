"""Comparable films (P17): nearest neighbours among the scored movies in the scorecard feature
space (`movie_scorecard.comparable_features`). Features are z-scored across all scored movies, so
none dominates by scale; similarity = 1 / (1 + RMS distance over the features both movies have).
Each neighbour carries its rating and arc, its box-office label (a benchmark row, else
AuraPredictor's tables, read-only) and the features it is closest on. Computed at request time so
a newly scored film appears without re-running anyone else's stage.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.db.models import Benchmark, Movie, MovieScorecard

FEATURE_LABELS = {
    "engagement_mean": "overall engagement",
    "engagement_p90": "peak engagement",
    "first_act": "first-act grip",
    "second_half_drop": "second-half drop",
    "variety": "emotional variety",
    "craft": "craft",
    "songs_per_hour": "songs per hour",
    "fights_per_hour": "fights per hour",
    "comedy_share": "comedy share",
    "dialogue_density": "dialogue density",
}


def _label(k: str) -> str:
    if k.startswith("arc_"):
        return "arc shape"
    if k.startswith("fortune_"):
        return "emotional arc"
    return FEATURE_LABELS.get(k, k.replace("_", " "))


def _outcome(session: Session, m: Movie, bench: Benchmark | None) -> dict[str, Any] | None:
    if bench is not None:
        o = dict(bench.outcome or {})
        return {
            "label": bench.label,
            "source": bench.source,
            "revenue": o.get("revenue"),
            "revenue_budget_ratio": o.get("revenue_budget_ratio"),
        }
    from amm.services import benchmarks as bm

    try:
        with session.begin_nested():
            got = bm.outcome_from_predictor(session, m.title, bm.movie_year(m))
    except Exception:  # AuraPredictor's tables may be absent (tests, a fresh DB)
        return None
    if not got:
        return None
    return {
        "label": got.get("label"),
        "source": "aurapredictor",
        "revenue": got.get("revenue"),
        "revenue_budget_ratio": got.get("revenue_budget_ratio"),
    }


def nearest(
    session: Session, movie_id: int, version: str, k: int, min_movies: int
) -> dict[str, Any]:
    rows = list(
        session.execute(
            select(MovieScorecard, Movie)
            .join(Movie, Movie.id == MovieScorecard.movie_id)
            .where(MovieScorecard.version == version)
        )
    )
    # a film without an engagement curve (no virtual audience yet) has nothing to compare on
    feats = {
        sc.movie_id: f
        for sc, _ in rows
        if "engagement_mean" in (f := dict((sc.metrics or {}).get("features") or {}))
    }
    if movie_id not in feats or len(feats) < min_movies:
        return {"ready": False, "scored_movies": len(feats), "needed": min_movies, "items": []}
    keys = sorted({x for f in feats.values() for x in f})
    ids = list(feats)
    mat = np.array([[feats[i].get(x, np.nan) for x in keys] for i in ids], float)
    mu, sd = np.nanmean(mat, 0), np.nanstd(mat, 0)
    sd = np.where(sd > 1e-9, sd, 1.0)
    z = (mat - mu) / sd
    me = z[ids.index(movie_id)]
    benches = {b.movie_id: b for b in session.scalars(select(Benchmark).where(Benchmark.active))}
    by_id = {sc.movie_id: (sc, m) for sc, m in rows}
    items: list[dict[str, Any]] = []
    for j, other in enumerate(ids):
        if other == movie_id:
            continue
        both = np.isfinite(me) & np.isfinite(z[j])
        if not both.any():
            continue
        diff = np.abs(me[both] - z[j][both])
        rms = float(math.sqrt(float(np.mean(diff**2))))
        close: list[str] = []
        for i in np.argsort(diff):
            lab = _label(np.array(keys)[both][i])
            if lab not in close:
                close.append(lab)
            if len(close) == 3:
                break
        sc, m = by_id[other]
        card = sc.metrics or {}
        items.append(
            {
                "movie_id": other,
                "title": m.title,
                "year": m.year,
                "poster_url": (
                    f"/api/images/tmdb/{(m.tmdb or {})['poster_file']}"
                    if (m.tmdb or {}).get("poster_file")
                    else None
                ),
                "similarity": round(1.0 / (1.0 + rms), 3),
                "closest_on": close,
                "rating": sc.overall_rating,
                "verdict": (card.get("rating") or {}).get("verdict"),
                "arc_shape": ((card.get("arc") or {}).get("shape") or {}).get("label"),
                "outcome": _outcome(session, m, benches.get(other)),
            }
        )
    items.sort(key=lambda x: -x["similarity"])
    return {
        "ready": True,
        "scored_movies": len(feats),
        "needed": min_movies,
        "items": items[:k],
        "basis": f"{len(keys)} scorecard features, z-scored across {len(feats)} scored films",
    }
