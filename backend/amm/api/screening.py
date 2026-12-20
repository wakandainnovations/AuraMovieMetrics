"""Screening Room v2 (P16): the moments feed, your own scene-emotion ratings, the annotations list.

* `GET /api/movies/{id}/moments`: reaction peaks, punch lines, BGM drops, scene-type entries
  and song starts, time-sorted, each with its strength and why (`taxonomy/screening.yaml`).
* `GET|POST /api/movies/{id}/ratings`, `DELETE …/ratings/{rid}`: rate the current scene's
  emotion yourself, a 1-5 intensity plus the emotion family (and nuance) you felt. One rating per
  scene (a new one replaces yours). Stored as annotations (`target_type = scene_emotion`,
  `field = rating`, anchored at the scene's midpoint) with a snapshot of the model's reading, so
  "model vs you" survives a re-run: ground truth for calibration (P18).
* `GET /api/movies/{id}/annotations?format=json|csv&target_type=`: every human annotation on
  the film (ratings, score feedback, scene / speaker / face / credit edits) for review and export.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Scene
from amm.services import moments as msvc
from amm.taxonomy.loader import load_emotions
from amm.taxonomy.screening import load_screening

router = APIRouter(tags=["screening"])

RATING_TARGET = "scene_emotion"
RATING_FIELD = "rating"


# --------------------------------------------------------------------------------------------
# Moments
# --------------------------------------------------------------------------------------------
@router.get("/movies/{movie_id}/moments")
def moments(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    tx = load_screening()
    base = movie_dir(settings.amm_data_dir, movie_id)
    items = msvc.collect(session, movie_id, base, tx, m.duration_s)
    counts = {c: sum(1 for m in items if m.category == c) for c in msvc.CATEGORIES}
    return {
        "movie_id": movie_id,
        "version": tx.version,
        "preroll_s": tx.moments.preroll_s,
        "counts": counts,
        "items": [msvc.to_json(m) for m in items],
    }


# --------------------------------------------------------------------------------------------
# Ratings
# --------------------------------------------------------------------------------------------
class RatingBody(BaseModel):
    scene_idx: int = Field(ge=0)
    intensity: int = Field(ge=1, le=5, description="1 flat … 5 overwhelming")
    family: str = Field(description="emotion family id (emotions.yaml)")
    nuance: str | None = None
    note: str | None = Field(None, max_length=1000)


def _model_reading(sc: Scene) -> dict[str, Any]:
    """What the model said about the scene's emotion when you rated it."""
    tx = load_screening().ratings
    score = ((sc.scores or {}).get("emotion") or {}).get("value")
    ex = sc.expressed_emotion or {}
    au = sc.audience_emotion or {}
    return {
        "score": score,
        "band": tx.band(score),
        "expressed": {"family": ex.get("family"), "nuance": ex.get("nuance"),
                      "intensity": ex.get("intensity")},
        "audience": {"family": au.get("family"), "nuance": au.get("nuance"),
                     "intensity": au.get("intensity")},
        "scores_version": (sc.scores or {}).get("version"),
    }  # fmt: skip


def _scenes(session: Session, movie_id: int) -> list[Scene]:
    return list(
        session.scalars(select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx))
    )


def _scene_at(scenes: list[Scene], t: float | None) -> Scene | None:
    if t is None:
        return None
    return next((s for s in scenes if s.start_s <= t < s.end_s), None)


def _rating_out(a: Annotation, sc: Scene | None) -> dict[str, Any]:
    tol = load_screening().ratings.intensity_tolerance
    mine = a.new_value or {}
    model = a.old_value or {}
    band = model.get("band")
    delta = None if band is None else int(mine.get("intensity") or 0) - int(band)
    fams = {
        (model.get("expressed") or {}).get("family"),
        (model.get("audience") or {}).get("family"),
    }
    fams.discard(None)
    return {
        "id": a.id,
        "scene_idx": sc.idx if sc else None,
        "at_s": a.at_s,
        "start_s": sc.start_s if sc else None,
        "end_s": sc.end_s if sc else None,
        "intensity": mine.get("intensity"),
        "family": mine.get("family"),
        "nuance": mine.get("nuance"),
        "note": a.note,
        "model": model,
        "agree": {
            "intensity": None if delta is None else abs(delta) <= tol,
            "delta": delta,
            "family": None if not fams else mine.get("family") in fams,
        },
        "created_at": a.created_at,
    }


def _ratings(session: Session, movie_id: int) -> list[Annotation]:
    return list(
        session.scalars(
            select(Annotation)
            .where(Annotation.movie_id == movie_id, Annotation.target_type == RATING_TARGET)
            .order_by(Annotation.at_s, Annotation.id)
        )
    )


def _summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    deltas = [x["agree"]["delta"] for x in items if x["agree"]["delta"] is not None]
    fam = [x["agree"]["family"] for x in items if x["agree"]["family"] is not None]
    inten = [x["agree"]["intensity"] for x in items if x["agree"]["intensity"] is not None]
    return {
        "n": len(items),
        "intensity_mae": round(sum(abs(d) for d in deltas) / len(deltas), 2) if deltas else None,
        "intensity_bias": round(sum(deltas) / len(deltas), 2) if deltas else None,
        "intensity_agreement": round(sum(inten) / len(inten), 3) if inten else None,
        "family_agreement": round(sum(fam) / len(fam), 3) if fam else None,
    }


@router.get("/movies/{movie_id}/ratings")
def list_ratings(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_movie(session, movie_id)
    scenes = _scenes(session, movie_id)
    items = [_rating_out(a, _scene_at(scenes, a.at_s)) for a in _ratings(session, movie_id)]
    tx = load_screening()
    return {
        "movie_id": movie_id,
        "version": tx.version,
        "bands": tx.ratings.bands,
        "labels": tx.ratings.labels,
        "summary": _summary(items),
        "items": items,
    }


@router.post("/movies/{movie_id}/ratings", status_code=status.HTTP_201_CREATED)
def add_rating(
    movie_id: int, body: RatingBody, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    fams = {f.id: f for f in load_emotions().families}
    fam = fams.get(body.family)
    if fam is None:
        raise HTTPException(422, detail=f"unknown emotion family {body.family!r}")
    if body.nuance is not None and body.nuance not in fam.nuances:
        raise HTTPException(422, detail=f"{body.nuance!r} is not a nuance of {body.family}")
    sc = session.scalars(
        select(Scene).where(Scene.movie_id == movie_id, Scene.idx == body.scene_idx)
    ).one_or_none()
    if sc is None:
        raise HTTPException(404, detail=f"scene {body.scene_idx} not found")
    mid = (sc.start_s + sc.end_s) / 2
    mine = {"intensity": body.intensity, "family": body.family, "nuance": body.nuance}
    # one rating per scene: replace yours if there is one
    existing = next(
        (
            a
            for a in _ratings(session, movie_id)
            if a.at_s is not None and sc.start_s <= a.at_s < sc.end_s
        ),
        None,
    )
    if existing is not None:
        existing.new_value = mine
        existing.old_value = _model_reading(sc)
        existing.note = body.note
        existing.at_s = mid
        existing.target_id = sc.id
        a = existing
    else:
        a = Annotation(movie_id=movie_id, target_type=RATING_TARGET, target_id=sc.id, at_s=mid,
                       field=RATING_FIELD, verdict="correct", old_value=_model_reading(sc),
                       new_value=mine, note=body.note, author="local")  # fmt: skip
        session.add(a)
    session.flush()
    session.refresh(a)
    return _rating_out(a, sc)


@router.delete("/movies/{movie_id}/ratings/{rid}")
def delete_rating(
    movie_id: int, rid: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    a = session.get(Annotation, rid)
    if a is None or a.movie_id != movie_id or a.target_type != RATING_TARGET:
        raise HTTPException(404, detail=f"rating {rid} not found")
    session.delete(a)
    return {"deleted": rid}


# --------------------------------------------------------------------------------------------
# Annotations (all kinds) + export
# --------------------------------------------------------------------------------------------
CSV_COLUMNS = ("id", "target_type", "target_id", "scene_idx", "at_s", "field", "verdict",
               "old_value", "new_value", "note", "author", "created_at")  # fmt: skip


def _ann_out(a: Annotation, sc: Scene | None) -> dict[str, Any]:
    return {
        "id": a.id,
        "target_type": a.target_type,
        "target_id": a.target_id,
        "scene_idx": sc.idx if sc else None,
        "at_s": a.at_s,
        "field": a.field,
        "verdict": a.verdict,
        "old_value": a.old_value,
        "new_value": a.new_value,
        "note": a.note,
        "author": a.author,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


@router.get("/movies/{movie_id}/annotations", response_model=None)
def list_annotations(
    movie_id: int,
    fmt: Literal["json", "csv"] = Query("json", alias="format"),
    target_type: str | None = Query(None, max_length=32),
    session: Session = Depends(get_session),
) -> Response | dict[str, Any]:
    m = _get_movie(session, movie_id)
    stmt = select(Annotation).where(Annotation.movie_id == movie_id)
    if target_type:
        stmt = stmt.where(Annotation.target_type == target_type)
    rows = list(session.scalars(stmt.order_by(Annotation.at_s.nulls_last(), Annotation.id)))
    scenes = _scenes(session, movie_id)
    items = [_ann_out(a, _scene_at(scenes, a.at_s)) for a in rows]
    stem = f"movie-{movie_id}-annotations"
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for it in items:
            w.writerow(
                {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in it.items()}
            )
        disposition = f'attachment; filename="{stem}.csv"'
        return Response(
            buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": disposition},
        )
    counts: dict[str, int] = {}
    for it in items:
        counts[it["target_type"]] = counts.get(it["target_type"], 0) + 1
    return {"movie_id": movie_id, "title": m.title, "counts": counts, "items": items}
