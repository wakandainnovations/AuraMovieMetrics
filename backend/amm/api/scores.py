"""Virtual Audience + scene scores (P14).

* `GET /api/movies/{id}/audience`: film-level engagement summary, reaction-marker counts,
  attention-drop windows, the best/worst scenes, which inputs were missing.
* `GET /api/movies/{id}/scenes/{idx}/scores`: one scene's full scores (inputs + rationale for
  each, rubric criteria), its engagement and audience emotion, and the feedback given on it.
* `GET|POST /api/movies/{id}/scores/feedback`, `DELETE …/feedback/{fid}`: 👍 (confirm) / ✏️
  (correct, with the value the reviewer would give) on a score. Stored as annotations
  (`target_type = scene_score`, anchored by the scene's midpoint time, so they survive a scene
  re-numbering): ground truth for calibrating the audience model (P18).
* `GET /api/benchmarks`: the benchmark library (marked with `amm benchmark add`).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Scene
from amm.services import benchmarks as bm

router = APIRouter(tags=["audience"])

FEEDBACK_TARGET = "scene_score"
CRAFT = ("pacing", "cinematography", "bgm_fit", "sound", "performance", "dialogue")
_KEY = re.compile(
    r"^(emotion|craft_overall|memorability|drag|skippable|novelty|engagement|audience_emotion"
    rf"|craft\.({'|'.join(CRAFT)})|rubric:[a-z][a-z0-9_]*)$"
)


class FeedbackBody(BaseModel):
    scene_idx: int = Field(ge=0)
    score: str = Field(description="emotion | craft.pacing | rubric:hero_intro | …")
    verdict: Literal["confirm", "correct"]
    value: float | None = Field(None, ge=0, le=100, description="the reviewer's value (correct)")
    note: str | None = Field(None, max_length=1000)


class FeedbackOut(BaseModel):
    id: int
    scene_idx: int | None
    score: str
    verdict: str
    model_value: float | None
    value: float | None
    note: str | None
    created_at: datetime | None


def _scene(session: Session, movie_id: int, idx: int) -> Scene:
    sc = session.scalars(
        select(Scene).where(Scene.movie_id == movie_id, Scene.idx == idx)
    ).one_or_none()
    if sc is None:
        raise HTTPException(404, detail=f"scene {idx} not found")
    return sc


def score_value(sc: Scene, key: str) -> float | None:
    """The model's current value of a score key on a scene."""
    s = sc.scores or {}
    if key == "engagement":
        v = (sc.engagement or {}).get("mean")
    elif key == "audience_emotion":
        v = (sc.audience_emotion or {}).get("intensity")
    elif key.startswith("craft."):
        v = ((s.get("craft") or {}).get(key[6:]) or {}).get("value")
    elif key.startswith("rubric:"):
        v = next((r.get("value") for r in s.get("rubrics") or [] if r.get("id") == key[7:]), None)
    else:
        v = (s.get(key) or {}).get("value")
    return None if v is None else float(v)


def _feedback(session: Session, movie_id: int) -> list[Annotation]:
    return list(
        session.scalars(
            select(Annotation)
            .where(Annotation.movie_id == movie_id, Annotation.target_type == FEEDBACK_TARGET)
            .order_by(Annotation.id)
        )
    )


def _scene_at(scenes: list[Scene], t: float | None) -> Scene | None:
    if t is None:
        return None
    return next((sc for sc in scenes if sc.start_s <= t < sc.end_s), None)


def _fb_out(a: Annotation, sc: Scene | None) -> FeedbackOut:
    return FeedbackOut(
        id=a.id,
        scene_idx=sc.idx if sc else None,
        score=a.field,
        verdict=a.verdict,
        model_value=(a.old_value or {}).get("value"),
        value=(a.new_value or {}).get("value"),
        note=a.note,
        created_at=a.created_at,
    )


@router.get("/movies/{movie_id}/audience")
def audience(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    base = movie_dir(settings.amm_data_dir, movie_id)
    out: dict[str, Any] = {"movie_id": movie_id, "available": False}
    for key, rel in (("summary", "audience/summary.json"), ("scores", "scores/summary.json")):
        p = base / rel
        if p.is_file():
            out[key] = json.loads(p.read_text())
            out["available"] = True
    return out


@router.get("/movies/{movie_id}/scenes/{idx}/scores")
def scene_scores(
    movie_id: int, idx: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    sc = _scene(session, movie_id, idx)
    fb = [
        a
        for a in _feedback(session, movie_id)
        if a.at_s is not None and sc.start_s <= a.at_s < sc.end_s
    ]
    return {
        "movie_id": movie_id,
        "scene": {
            "idx": sc.idx,
            "start_s": sc.start_s,
            "end_s": sc.end_s,
            "scene_types": sc.scene_types,
            "summary": sc.summary,
        },
        "available": bool(sc.scores),
        "scores": sc.scores or {},
        "engagement": sc.engagement or {},
        "audience_emotion": sc.audience_emotion or {},
        "feedback": [_fb_out(a, sc).model_dump(mode="json") for a in fb],
    }


@router.get("/movies/{movie_id}/scores/feedback")
def list_feedback(
    movie_id: int,
    scene_idx: int | None = Query(None, ge=0),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    scenes = list(session.scalars(select(Scene).where(Scene.movie_id == movie_id)))
    items = [_fb_out(a, _scene_at(scenes, a.at_s)) for a in _feedback(session, movie_id)]
    if scene_idx is not None:
        items = [x for x in items if x.scene_idx == scene_idx]
    return {"movie_id": movie_id, "items": [x.model_dump(mode="json") for x in items]}


@router.post("/movies/{movie_id}/scores/feedback", status_code=status.HTTP_201_CREATED)
def add_feedback(
    movie_id: int, body: FeedbackBody, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    if not _KEY.match(body.score):
        raise HTTPException(422, detail=f"unknown score {body.score!r}")
    if body.verdict == "correct" and body.value is None:
        raise HTTPException(422, detail="a correction needs the value you would give")
    sc = _scene(session, movie_id, body.scene_idx)
    current = score_value(sc, body.score)
    if current is None and body.score != "drag":
        raise HTTPException(409, detail=f"scene {sc.idx} has no {body.score} score yet")
    a = Annotation(
        movie_id=movie_id,
        target_type=FEEDBACK_TARGET,
        target_id=sc.id,
        at_s=(sc.start_s + sc.end_s) / 2,
        field=body.score,
        verdict=body.verdict,
        old_value={"value": current, "scores_version": (sc.scores or {}).get("version")},
        new_value={"value": body.value if body.verdict == "correct" else current},
        note=body.note,
        author="local",
    )
    session.add(a)
    session.flush()
    return _fb_out(a, sc).model_dump(mode="json")


@router.delete("/movies/{movie_id}/scores/feedback/{fid}")
def delete_feedback(
    movie_id: int, fid: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    a = session.get(Annotation, fid)
    if a is None or a.movie_id != movie_id or a.target_type != FEEDBACK_TARGET:
        raise HTTPException(404, detail="feedback not found")
    session.delete(a)
    return {"deleted": fid}


@router.get("/benchmarks")
def benchmarks(session: Session = Depends(get_session)) -> dict[str, Any]:
    return {"items": bm.listing(session)}
