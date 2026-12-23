"""Audience personas (P23). docs/API.md "Personas".

* `GET  /api/personas`: every persona in personas.yaml (enabled or not) with its newest ready
  version's headline and whether a rebuild is due.
* `GET  /api/personas/{id}?version=<stamp>&segment=<sub-audience>`: a version's traits (the
  newest by default). With `segment`, `segment_traits` holds that sub-audience's block.
* `GET  /api/personas/{id}/versions`: every version (ready, building, failed), newest first,
  each with its diff from the previous one.
* `GET  /api/personas/{id}/track-record`: how close its forward predictions came (P26,
  `amm.services.persona_record`): accuracy, months, sub-audiences, hits, misses, drift alerts.
* `GET  /api/personas/{id}/predictions?status=pending|waiting|scored`: those predictions, one per
  film, newest release first.
* `POST /api/personas/{id}/rebuild` `{"force": false, "as_of": null}`: queue a rebuild job (it
  runs on a worker and shows in the Analysis Monitor). 409 when one is already queued.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.db.models import PersonaVersion
from amm.services import persona_forward as fw
from amm.services import persona_record as rec
from amm.services import personas as ps
from amm.services.persona_fit import version_view
from amm.taxonomy.forward import load_forward
from amm.taxonomy.personas import Persona, load_personas

router = APIRouter(tags=["personas"])


def _persona(pid: str) -> Persona:
    try:
        return load_personas().persona(pid)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Persona {pid!r} not found") from None


def _version(s: Session, p: Persona, version: str | None) -> PersonaVersion:
    """The named ready version, or the newest; 404 when there is none."""
    vs = ps.versions(s, p.id)
    v = next((x for x in vs if x.version == version), None) if version else (vs[0] if vs else None)
    if v is None:
        raise HTTPException(
            status_code=404,
            detail=f"No ready version {version!r} of {p.id}"
            if version
            else f"{p.label} has not been built yet",
        )
    return v


def _card(s: Session, p: Persona) -> dict[str, Any]:
    v = ps.latest(s, p.id)
    need, why = ps.needs_rebuild(s, p.id, ps.today()) if p.enabled else (False, "disabled")
    return {
        "id": p.id,
        "label": p.label,
        "enabled": p.enabled,
        "languages": p.languages,
        "regions": p.regions,
        "composite": p.composite,
        "latest": ps.version_summary(v) if v else None,
        "rebuild_due": need,
        "rebuild_reason": why,
        "alerts": rec.alerts(rec.load_entries(s, p.id), load_forward(), _day()),
    }


def _day() -> date:
    return fw.day_of(fw.now(), load_forward())


@router.get("/personas")
def list_personas(session: Session = Depends(get_session)) -> dict[str, Any]:
    tax = load_personas()
    job = ps.active_job(session)
    return {
        "items": [_card(session, p) for p in tax.personas],
        "segments": [
            {"id": sg.id, "label": sg.label, "description": sg.description} for sg in tax.segments
        ],
        "taxonomy_version": tax.version,
        "cadence": tax.cadence,
        "window_years": tax.window_years,
        "active_job": {"id": job.id, "status": job.status, "personas": job.params.get("personas")}
        if job
        else None,
    }


@router.get("/personas/{persona_id}")
def get_persona(
    persona_id: str,
    version: str | None = Query(
        None, description="A version stamp, e.g. 2026-12 (default: newest)"
    ),
    segment: str | None = Query(
        None, description="A sub-audience id (mass, young_urban, family, diaspora)"
    ),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    p = _persona(persona_id)
    v = _version(session, p, version)
    out: dict[str, Any] = {
        "persona": _card(session, p),
        "version": ps.version_summary(v),
        "traits": ps.public_traits(v.traits),
    }
    if segment and segment != "all":
        try:
            out["segment_traits"] = ps.segment_view(v.traits, segment)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"No sub-audience {segment!r}") from None
    out["segment"] = segment or "all"
    return out


@router.get("/personas/{persona_id}/versions")
def persona_versions(persona_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    p = _persona(persona_id)
    return {"items": [ps.version_summary(v) for v in ps.versions(session, p.id, status=None)]}


@router.get("/personas/{persona_id}/track-record")
def track_record(persona_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    p = _persona(persona_id)
    v = fw.last_forward_fit(session, p.id)
    fit = version_view(v) if v else None
    return {
        "persona": {"id": p.id, "label": p.label},
        **rec.record(session, p.id, load_forward(), _day()),
        "proposal": None
        if fit is None
        else {k: fit[k] for k in ("id", "version", "status", "created_at")}
        | {"forward_films": fit["report"]["forward"]["n"], "why": fit["report"]["rating"]["why"]},
    }


@router.get("/personas/{persona_id}/predictions")
def predictions(
    persona_id: str,
    status: Literal["pending", "waiting", "scored"] | None = Query(None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    p = _persona(persona_id)
    items = [rec.entry_view(e, _day()) for e in reversed(rec.load_entries(session, p.id))]
    return {
        "persona": {"id": p.id, "label": p.label},
        "items": [x for x in items if status is None or x["status"] == status],
    }


class RebuildIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False
    as_of: date | None = None


@router.post("/personas/{persona_id}/rebuild", status_code=202, response_model=None)
def rebuild_persona(
    persona_id: str, body: RebuildIn | None = None, session: Session = Depends(get_session)
) -> dict[str, Any] | JSONResponse:
    p = _persona(persona_id)
    if not p.enabled:
        raise HTTPException(status_code=422, detail=f"{p.label} is disabled in personas.yaml")
    body = body or RebuildIn()
    active = ps.active_job(session)
    if active is not None:
        return JSONResponse(
            status_code=409,
            content={
                "detail": f"A persona rebuild is already {active.status} (job #{active.id})",
                "job_id": active.id,
            },
        )
    job = ps.queue_job(
        session, [p.id], as_of=body.as_of, force=body.force, reason="requested in the UI / API"
    )
    session.commit()
    return {
        "job_id": job.id,
        "status": job.status,
        "personas": [p.id],
        "force": body.force,
        "as_of": body.as_of.isoformat() if body.as_of else None,
    }
