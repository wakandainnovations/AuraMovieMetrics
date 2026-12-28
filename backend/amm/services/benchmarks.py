"""Benchmark library (P14 scaffold): analysed movies marked as references so that rubric targets
and novelty can be learned against hits and flops later (P18/P27).

* `outcome_from_predictor`: the film's box-office result from AuraPredictor's tables (read-only,
  always `public.<table>`): `india_movies_data_collection.hit_flop_avg` (hit / avg / flop) plus
  revenue, budget and rating, else `movie_prediction_features.performance_tier`
  (blockbuster / hit / flop). Matched by letters-only title and release year (± 1).
* `add` / `remove` / `listing`: the `benchmarks` rows (one per movie).
* `reference_scenes`: scene embeddings (mean SigLIP shot embedding, P05) with the top scene type
  of every active benchmark movie, for novelty vs the library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from amm.core.storage import movie_dir
from amm.db.models import Benchmark, Movie, Scene, Shot
from amm.services.names import fold

LABELS = ("hit", "average", "flop", "unknown")
_BOX = {"hit": "hit", "avg": "average", "average": "average", "flop": "flop"}
_TIER = {"blockbuster": "hit", "hit": "hit", "average": "average", "flop": "flop"}

_KEY = "regexp_replace(lower(coalesce(movie_name, '')), '[^a-z0-9]', '', 'g')"
BOX_SQL = text(
    f"""
    SELECT movie_name, release_date, language, hit_flop_avg, revenue, budget,
           revenue_budget_ratio, rating_10
    FROM public.india_movies_data_collection
    WHERE {_KEY} = :key
    ORDER BY release_date
    """
)
TIER_SQL = text(
    f"""
    SELECT movie_name, release_date, language, performance_tier, revenue_budget_ratio
    FROM public.movie_prediction_features
    WHERE {_KEY} = :key
    ORDER BY release_date
    """
)


class BenchmarkError(ValueError):
    pass


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(title).lower())


def _year(x: Any) -> int | None:
    m = re.match(r"(\d{4})", str(x or ""))
    return int(m.group(1)) if m else None


def _f(x: Any) -> float | None:
    try:
        return None if x is None else round(float(x), 4)
    except (TypeError, ValueError):
        return None


def movie_year(m: Movie) -> int | None:
    return m.year or _year((m.tmdb or {}).get("release_date"))


def _rows(session: Session, sql: Any, key: str) -> list[Any]:
    """Rows of a read-only predictor query; [] when the table is missing (savepoint, so the
    caller's transaction survives)."""
    try:
        with session.begin_nested():
            return list(session.execute(sql, {"key": key}))
    except Exception:
        return []


def outcome_from_predictor(session: Session, title: str, year: int | None) -> dict[str, Any] | None:
    """The best-matching AuraPredictor record, or None. Never writes."""
    key = title_key(title)
    if not key:
        return None

    def pick(rows: list[Any]) -> Any:
        if year is None:
            return rows[-1] if len(rows) == 1 else None  # ambiguous without a year
        near = [r for r in rows if (y := _year(r.release_date)) is not None and abs(y - year) <= 1]
        return min(near, key=lambda r: abs((_year(r.release_date) or 0) - year)) if near else None

    rows = _rows(session, BOX_SQL, key)
    r = pick(rows) if rows else None
    if r is not None and str(r.hit_flop_avg or "").lower() in _BOX:
        return {
            "label": _BOX[str(r.hit_flop_avg).lower()],
            "table": "india_movies_data_collection",
            "matched": {
                "movie_name": r.movie_name,
                "release_date": str(r.release_date)[:10],
                "language": r.language,
            },
            "hit_flop_avg": r.hit_flop_avg,
            "revenue": _f(r.revenue),
            "budget": _f(r.budget),
            "revenue_budget_ratio": _f(r.revenue_budget_ratio),
            "rating_10": _f(r.rating_10),
        }
    rows = _rows(session, TIER_SQL, key)
    r = pick(rows) if rows else None
    if r is not None and str(r.performance_tier or "").lower() in _TIER:
        return {
            "label": _TIER[str(r.performance_tier).lower()],
            "table": "movie_prediction_features",
            "matched": {
                "movie_name": r.movie_name,
                "release_date": str(r.release_date)[:10],
                "language": r.language,
            },
            "performance_tier": r.performance_tier,
            "revenue_budget_ratio": _f(r.revenue_budget_ratio),
        }
    return None


def add(
    session: Session,
    movie_id: int,
    label: str | None = None,
    note: str | None = None,
    lookup: bool = True,
) -> Benchmark:
    """Mark a movie as a reference. Without `label`, it comes from AuraPredictor (else
    `unknown`). Re-adding updates the row."""
    m = session.get(Movie, movie_id)
    if m is None or m.kind != "film":
        raise BenchmarkError(f"movie {movie_id} not found")
    if label is not None and label not in LABELS:
        raise BenchmarkError(f"label must be one of {', '.join(LABELS)}")
    outcome = outcome_from_predictor(session, m.title, movie_year(m)) if lookup else None
    if label is None:
        label, source = (outcome["label"], "aurapredictor") if outcome else ("unknown", "manual")
    else:
        source = "manual"
    row = session.scalars(select(Benchmark).where(Benchmark.movie_id == movie_id)).one_or_none()
    if row is None:
        row = Benchmark(movie_id=movie_id, label=label, source=source)
        session.add(row)
    row.label, row.source, row.outcome, row.note, row.active = (
        label,
        source,
        outcome or {},
        note,
        True,
    )
    session.flush()
    return row


def remove(session: Session, movie_id: int) -> bool:
    row = session.scalars(select(Benchmark).where(Benchmark.movie_id == movie_id)).one_or_none()
    if row is None:
        return False
    session.delete(row)
    return True


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for b, m in session.execute(
        select(Benchmark, Movie).join(Movie, Movie.id == Benchmark.movie_id).order_by(Benchmark.id)
    ):
        out.append(
            {
                "movie_id": m.id,
                "title": m.title,
                "year": movie_year(m),
                "label": b.label,
                "source": b.source,
                "active": b.active,
                "note": b.note,
                "outcome": b.outcome,
                "scored": session.scalar(
                    select(Scene.id).where(Scene.movie_id == m.id, Scene.scores != {}).limit(1)
                )
                is not None,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
        )
    return out


# --------------------------------------------------------------------------------------------
# scene embeddings (novelty)
# --------------------------------------------------------------------------------------------
@dataclass
class RefScene:
    movie_id: int
    title: str
    label: str
    idx: int
    type: str | None
    emb: np.ndarray


def load_shot_means(base: Path) -> tuple[str, np.ndarray] | None:
    path = base / "embeddings" / "shots.npz"
    if not path.is_file():
        return None
    z = np.load(path, allow_pickle=False)
    if "shot_mean" not in z.files:
        return None
    model = str(z["model"]) if "model" in z.files else ""
    e = z["shot_mean"].astype(np.float32)
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    return model, e


def scene_embeddings(
    session: Session, base: Path, movie_id: int
) -> tuple[str, dict[int, np.ndarray]] | None:
    """scene idx → unit mean shot embedding (shots matched by id → idx)."""
    got = load_shot_means(base)
    if got is None:
        return None
    model, e = got
    idx_of = dict(session.execute(select(Shot.id, Shot.idx).where(Shot.movie_id == movie_id)).all())
    out: dict[int, np.ndarray] = {}
    for sc in session.scalars(select(Scene).where(Scene.movie_id == movie_id)):
        rows = [int(idx_of[i]) for i in sc.shot_ids or [] if i in idx_of and idx_of[i] < len(e)]
        if not rows:
            continue
        v = e[rows].mean(0)
        out[int(sc.idx)] = v / max(float(np.linalg.norm(v)), 1e-9)
    return model, out


def top_type(scene_types: list[Any]) -> str | None:
    best = max(
        (t for t in scene_types or [] if isinstance(t, dict) and t.get("type")),
        key=lambda t: float(t.get("confidence") or 0),
        default=None,
    )
    return str(best["type"]) if best else None


def reference_scenes(session: Session, data_dir: Path, exclude: int, model: str) -> list[RefScene]:
    """Scenes of the active benchmark movies (not `exclude`) embedded with the same model."""
    out: list[RefScene] = []
    for b, m in session.execute(
        select(Benchmark, Movie)
        .join(Movie, Movie.id == Benchmark.movie_id)
        .where(Benchmark.active.is_(True), Benchmark.movie_id != exclude)
    ):
        got = scene_embeddings(session, movie_dir(data_dir, m.id), m.id)
        if got is None or got[0] != model:
            continue
        types = {
            int(sc.idx): top_type(sc.scene_types)
            for sc in session.scalars(select(Scene).where(Scene.movie_id == m.id))
        }
        for idx, v in got[1].items():
            out.append(RefScene(m.id, m.title, b.label, idx, types.get(idx), v))
    return out
