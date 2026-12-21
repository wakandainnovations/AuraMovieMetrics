"""Rating outlook (P22): the IMDb-style rating estimate, what worked, what is missing and what
to improve. docs/API.md "Outlook".

* `GET  /api/movies/{id}/outlook`: computed on request from the scorecard, the scenes, the story
  and the active `audience_rating` calibration (see `amm.services.rating_outlook`).
* `PUT  /api/movies/{id}/outlook/truth`: the film's real IMDb rating and vote count, the target
  the calibration learns from (`imdb_rating: null` clears it).
* `GET  /api/outlook/calibration`: the active calibration, recent versions and how many rated
  films there are.
* `POST /api/outlook/calibration`: fit a proposed version on every rated film.
* `POST /api/outlook/calibration/{version_id}/activate`, `POST /api/outlook/calibration/rollback`.
* `GET  /api/outlook/candidates?language=tamil`: well-voted released films across rating bands,
  to analyse next for calibration.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.db.models import RatingTruth
from amm.services import rating_outlook as ro

router = APIRouter(tags=["outlook"])


@router.get("/movies/{movie_id}/outlook")
def get_outlook(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_movie(session, movie_id)
    return ro.outlook(session, movie_id)


class TruthIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    imdb_rating: float | None = Field(None, ge=1.0, le=10.0)
    imdb_votes: int | None = Field(None, ge=0)
    imdb_id: str | None = Field(None, pattern=r"^tt\d{5,10}$")
    note: str | None = Field(None, max_length=500)


@router.put("/movies/{movie_id}/outlook/truth")
def put_truth(
    movie_id: int, body: TruthIn, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    rt = session.get(RatingTruth, movie_id)
    if body.imdb_rating is None:
        if rt is not None:
            session.delete(rt)
    else:
        if rt is None:
            rt = RatingTruth(movie_id=movie_id)
            session.add(rt)
        rt.imdb_rating = round(body.imdb_rating, 1)
        rt.imdb_votes = body.imdb_votes
        rt.imdb_id = body.imdb_id
        rt.note = body.note
    session.flush()
    return ro.outlook(session, movie_id)


@router.get("/outlook/calibration")
def get_calibration(session: Session = Depends(get_session)) -> dict[str, Any]:
    return ro.calibration_status(session)


@router.post("/outlook/calibration")
def post_calibration(session: Session = Depends(get_session)) -> dict[str, Any]:
    mv = ro.calibrate(session, note="api")
    return {"version": ro._version(mv), **ro.calibration_status(session)}


@router.post("/outlook/calibration/{version_id}/activate")
def activate_calibration(
    version_id: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    try:
        ro.activate(session, version_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ro.calibration_status(session)


@router.post("/outlook/calibration/rollback")
def rollback_calibration(session: Session = Depends(get_session)) -> dict[str, Any]:
    ro.rollback(session)
    return ro.calibration_status(session)


@router.get("/outlook/candidates")
def get_candidates(
    language: str | None = Query(None, max_length=32),
    per_band: int = Query(3, ge=1, le=20),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return {"films": ro.candidates(session, language, per_band=per_band)}
