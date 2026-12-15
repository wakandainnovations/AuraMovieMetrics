"""Human scene corrections: split / merge at a time, listed and undoable.

* `GET    /api/movies/{id}/scenes/edits`: the edits, oldest first, with whether each applied.
* `POST   /api/movies/{id}/scenes/edits` `{op: split|merge, at_s, note?}`: record the edit as an
  annotation (ground truth for calibration), re-derive the scenes, return the scene now at `at_s`.
  A split snaps to a shot boundary within `snap_s`. A merge removes the scene boundary nearest
  `at_s` (send the boundary's time: the current scene's start to merge with the previous one, its
  end to merge with the next).
* `DELETE /api/movies/{id}/scenes/edits/{edit_id}`: undo one edit and re-derive.

Re-deriving replays the saved plan (`scenes/plan.json`) with every edit, without running models.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Scene
from amm.services import scenes as svc

router = APIRouter(tags=["scenes"])


class EditBody(BaseModel):
    op: Literal["split", "merge"]
    at_s: float = Field(ge=0)
    note: str | None = Field(None, max_length=500)


class EditOut(BaseModel):
    id: int
    op: str
    at_s: float
    note: str | None
    created_at: datetime | None
    applied_s: float | None = Field(description="Where it took effect (None: nothing to merge)")
    snapped: bool


class SceneBrief(BaseModel):
    idx: int
    start_s: float
    end_s: float
    source: str
    confidence: float | None


class EditResult(BaseModel):
    edit: EditOut
    scenes: int
    scene: SceneBrief | None = Field(description="The scene that now contains at_s")


class EditList(BaseModel):
    movie_id: int
    items: list[EditOut]


def _rederive(
    session: Session, settings: Settings, movie_id: int
) -> tuple[int, dict[int, svc.EditOutcome]]:
    try:
        n, outcomes = svc.rederive(session, movie_dir(settings.amm_data_dir, movie_id), movie_id)
    except svc.PlanMissingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None
    return n, {o.edit_id: o for o in outcomes}


def _out(a: Annotation, o: svc.EditOutcome | None) -> EditOut:
    nv = a.new_value or {}
    return EditOut(
        id=a.id,
        op=str(nv.get("op")),
        at_s=float(nv.get("at_s", a.at_s or 0.0)),
        note=a.note,
        created_at=a.created_at,
        applied_s=o.applied_s if o else None,
        snapped=o.snapped if o else False,
    )


def _edits(session: Session, movie_id: int) -> list[Annotation]:
    return list(
        session.scalars(
            select(Annotation)
            .where(
                Annotation.movie_id == movie_id,
                Annotation.target_type == svc.EDIT_TARGET,
                Annotation.field == svc.EDIT_FIELD,
            )
            .order_by(Annotation.id)
        )
    )


@router.get("/movies/{movie_id}/scenes/edits", response_model=EditList)
def list_edits(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> EditList:
    _get_movie(session, movie_id)
    rows = _edits(session, movie_id)
    outcomes: dict[int, svc.EditOutcome] = {}
    if rows:
        plan = movie_dir(settings.amm_data_dir, movie_id) / svc.PLAN_JSON
        if plan.is_file():
            import json

            p = svc.ScenePlan.from_json(json.loads(plan.read_text()))
            _, outs = svc.apply_edits(p, svc.load_edits(session, movie_id))
            outcomes = {o.edit_id: o for o in outs}
    return EditList(movie_id=movie_id, items=[_out(a, outcomes.get(a.id)) for a in rows])


@router.post(
    "/movies/{movie_id}/scenes/edits",
    response_model=EditResult,
    status_code=status.HTTP_201_CREATED,
)
def create_edit(
    movie_id: int,
    body: EditBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> EditResult:
    movie = _get_movie(session, movie_id)
    if movie.duration_s and body.at_s > movie.duration_s:
        raise HTTPException(422, detail="at_s is past the end of the film")
    before = session.scalars(
        select(Scene).where(
            Scene.movie_id == movie_id, Scene.start_s <= body.at_s, Scene.end_s > body.at_s
        )
    ).first()
    ann = Annotation(
        movie_id=movie_id,
        target_type=svc.EDIT_TARGET,
        target_id=before.id if before else None,
        at_s=body.at_s,
        field=svc.EDIT_FIELD,
        verdict="correct",
        old_value={"scene_idx": before.idx, "start_s": before.start_s, "end_s": before.end_s}
        if before
        else None,
        new_value={"op": body.op, "at_s": body.at_s},
        note=body.note,
        author="ui",
    )
    session.add(ann)
    session.flush()
    n, outcomes = _rederive(session, settings, movie_id)
    outcome = outcomes.get(ann.id)
    if outcome is None or outcome.applied_s is None:
        session.rollback()
        what = (
            "no scene boundary near there to merge" if body.op == "merge" else "cannot split there"
        )
        raise HTTPException(422, detail=what)
    session.flush()
    probe = body.at_s if body.op == "merge" else (outcome.applied_s or body.at_s)
    now = session.scalars(
        select(Scene).where(
            Scene.movie_id == movie_id, Scene.start_s <= probe + 1e-6, Scene.end_s > probe + 1e-6
        )
    ).first()
    return EditResult(
        edit=_out(ann, outcome),
        scenes=n,
        scene=SceneBrief(
            idx=now.idx,
            start_s=now.start_s,
            end_s=now.end_s,
            source=now.source,
            confidence=now.confidence,
        )
        if now
        else None,
    )


@router.delete("/movies/{movie_id}/scenes/edits/{edit_id}", response_model=EditList)
def delete_edit(
    movie_id: int,
    edit_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> EditList:
    _get_movie(session, movie_id)
    ann = session.get(Annotation, edit_id)
    if (
        ann is None
        or ann.movie_id != movie_id
        or ann.target_type != svc.EDIT_TARGET
        or ann.field != svc.EDIT_FIELD
    ):
        raise HTTPException(404, detail=f"Edit {edit_id} not found")
    session.delete(ann)
    session.flush()
    _, outcomes = _rederive(session, settings, movie_id)
    return EditList(
        movie_id=movie_id, items=[_out(a, outcomes.get(a.id)) for a in _edits(session, movie_id)]
    )
