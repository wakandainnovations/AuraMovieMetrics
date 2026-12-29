"""Rating outlook (P22): the IMDb-style rating estimate, what worked, what is missing and what
to improve. docs/API.md "Outlook".

* `GET  /api/movies/{id}/outlook`: computed on request from the scorecard, the scenes, the story
  and the active `audience_rating` calibration (see `amm.services.rating_outlook`).
* `GET  /api/movies/{id}/outlook?persona=<id>&before=release`: the same, plus `persona_rating`:
  the film under that audience persona (P25, `amm.services.persona_rating`). `before=release`
  uses only what was known before the release; `refresh=true` recomputes a stored result.
* `GET  /api/movies/{id}/audience-check`: our scores against what the film's real audience liked
  and disliked (the summary of its genuine posts), aspect by aspect.
* `GET  /api/movies/{id}/personas`: the rating under every enabled persona and what differs.
* `GET  /api/personas/{id}/calibration`: the persona's term weights, fits and their errors;
  `POST …/calibration/{version_id}/activate` and `POST …/calibration/rollback`. Fitting takes
  minutes and is a command: `amm persona fit`.
* `GET  /api/whistle`: the accuracy: `watched` films against their Whistle (whistle-site's audience
  score, the target), what they taught (`watched_learning`), and the starting level learned from
  films not watched here.
  Fitting is a command: `amm whistle fit`.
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

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from amm.api.deps import get_session, get_sessionmaker
from amm.api.movies import _get_movie
from amm.api.personas import _persona
from amm.db.models import RatingTruth
from amm.services import persona_fit as fit
from amm.services import persona_rating as pr
from amm.services import rating_outlook as ro
from amm.services import watched_learning as wl
from amm.services import whistle_fit as wf
from amm.taxonomy.persona_rating import load_persona_rating

router = APIRouter(tags=["outlook"])


@router.get("/movies/{movie_id}/outlook")
def get_outlook(
    movie_id: int,
    persona: str | None = Query(None, max_length=32),
    before: Literal["release"] | None = Query(None),
    refresh: bool = Query(False),
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    if persona is None:
        return ro.outlook(session, movie_id)
    p = _persona(persona)
    lens = pr.Lens(sf)
    try:
        subject = pr.movie_facts(session, movie_id, lens)
        r = pr.rate(
            lens,
            movie_id,
            p.id,
            before_release=before == "release",
            refresh=refresh,
            subject=subject,
        )
    except pr.NotRatable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return subject.outlook | {"persona_rating": r}


@router.get("/movies/{movie_id}/direction-appeal")
def get_direction_appeal(
    movie_id: int,
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    """How much of the audience will praise the direction, and what the strict score rests on."""
    m = _get_movie(session, movie_id)
    got = pr.direction_appeal(pr.Lens(sf), movie_id)
    if got is None:
        return {"status": "not_judged", "why": "The direction of this film was not judged yet."}
    a = m.story["judgement"]["aspects"]["direction"]
    return {"status": "ok", **got, "criteria": a["criteria"]}


@router.get("/movies/{movie_id}/audience-check")
def get_audience_check(
    movie_id: int,
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    try:
        return pr.audience_check(pr.Lens(sf), movie_id)
    except pr.NotRatable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/movies/{movie_id}/personas")
def get_movie_personas(
    movie_id: int,
    before: Literal["release"] | None = Query(None),
    refresh: bool = Query(False),
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    try:
        return pr.across(pr.Lens(sf), movie_id, before_release=before == "release", refresh=refresh)
    except pr.NotRatable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/whistle")
def get_whistle(
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    return wf.status(session) | {
        "watched": wf.watched(pr.Lens(sf)),
        "watched_learning": wl.status(session),
    }


@router.get("/personas/{persona_id}/calibration")
def get_persona_calibration(
    persona_id: str, session: Session = Depends(get_session)
) -> dict[str, Any]:
    p = _persona(persona_id)
    return fit.status(session, p.id, load_persona_rating()) | {"label": p.label}


@router.post("/personas/{persona_id}/calibration/rollback")
def rollback_persona_calibration(
    persona_id: str, session: Session = Depends(get_session)
) -> dict[str, Any]:
    p = _persona(persona_id)
    fit.rollback(session, p.id)
    return fit.status(session, p.id, load_persona_rating()) | {"label": p.label}


@router.post("/personas/{persona_id}/calibration/{version_id}/activate")
def activate_persona_calibration(
    persona_id: str, version_id: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    p = _persona(persona_id)
    if version_id not in {v.id for v in pr.model_versions(session, p.id)}:
        raise HTTPException(status_code=404, detail=f"No version {version_id} of {p.label}")
    try:
        fit.activate(session, version_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return fit.status(session, p.id, load_persona_rating()) | {"label": p.label}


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
