"""/api/jobs: list (the global indicator polls ?status=active), detail, cancel, retry, logs, and
the live progress stream (SSE) at /api/jobs/{id}/events.

SSE events:
- `snapshot`: the full job detail (stages, %, ETA), sent when it changes (at most every ~1 s);
- `log`: one log line / stage transition, with `id:` = the event id (reconnects resume after the
  browser's Last-Event-ID, or `?after=`);
- `end`: the job reached a terminal state and every log line was sent.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.concurrency import run_in_threadpool

from amm.api.deps import get_pipeline, get_registry, get_session, get_sessionmaker
from amm.db.models import Job, Movie, StageRun
from amm.pipeline import Registry
from amm.pipeline.profiles import PROFILE_NAMES, PipelineConfig
from amm.pipeline.queue import TERMINAL, request_cancel
from amm.services import movies as svc
from amm.services.jobs import (
    active_summaries,
    event_view,
    events_after,
    job_detail,
    job_summary,
    realtime_history,
)

router = APIRouter(tags=["jobs"])
POLL_S = 0.5
SNAPSHOT_MIN_S = 1.0


def _get_job(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return job


@router.get("/jobs")
def list_jobs(
    status_: Literal["active", "all", "queued", "running", "done", "failed", "cancelled"] = Query(
        "active", alias="status"
    ),
    movie_id: int | None = None,
    limit: int = Query(50, ge=1, le=500),
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    return {
        "items": active_summaries(session, pconfig, status=status_, movie_id=movie_id, limit=limit)
    }


@router.get("/jobs/{job_id}")
def get_job(
    job_id: int,
    session: Session = Depends(get_session),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    return job_detail(session, _get_job(session, job_id), registry, pconfig)


@router.get("/jobs/{job_id}/logs")
def get_logs(
    job_id: int,
    after: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=5000),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _get_job(session, job_id)
    items = [event_view(e) for e in events_after(session, job_id, after, limit)]
    return {"items": items, "last_id": items[-1]["id"] if items else after}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: int,
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    job = _get_job(session, job_id)
    request_cancel(session, job)
    session.commit()
    return _summary(session, job, pconfig)


@router.post("/jobs/{job_id}/retry", status_code=status.HTTP_201_CREATED, response_model=None)
def retry(
    job_id: int,
    session: Session = Depends(get_session),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    job = _get_job(session, job_id)
    try:
        new = svc.retry_job(session, registry, job)
    except svc.ConflictError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "job_id": exc.job_id})
    session.commit()
    return _summary(session, new, pconfig)


def _summary(session: Session, job: Job, pconfig: PipelineConfig) -> dict[str, Any]:
    movie = session.get(Movie, job.movie_id) if job.movie_id else None
    rows = list(session.scalars(select(StageRun).where(StageRun.job_id == job.id)))
    return job_summary(job, movie, rows, realtime_history(session), pconfig)


@router.get("/pipeline")
def pipeline(
    registry: Registry = Depends(get_registry), pconfig: PipelineConfig = Depends(get_pipeline)
) -> dict[str, Any]:
    return {
        "stages": [
            {
                "name": n,
                "label": (c := registry.get(n)).display_label(),
                "description": c.description,
                "resource": c.resource,
                "depends_on": list(c.depends_on),
                "version": c.version,
                "weight": pconfig.weight(n),
            }
            for n in registry.names
        ],
        "edges": [list(e) for e in registry.edges()],
        "profiles": {p: pconfig.data.profiles[p].description for p in PROFILE_NAMES},
    }


@router.get("/jobs/{job_id}/events")
async def job_events(
    job_id: int,
    request: Request,
    after: int | None = Query(None, ge=0),
    last_event_id: str | None = Header(None),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> EventSourceResponse:
    def load(after_id: int) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        with sf() as s:
            job = s.get(Job, job_id)
            if job is None:
                return None, []
            return job_detail(s, job, registry, pconfig), [
                event_view(e) for e in events_after(s, job_id, after_id)
            ]

    start_after = after if after is not None else _int(last_event_id)
    first, _ = await run_in_threadpool(load, start_after)
    if first is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    async def stream() -> AsyncIterator[ServerSentEvent]:
        cursor = start_after
        prev_key: str | None = None
        last_snap = 0.0
        while True:
            if await request.is_disconnected():
                return
            detail, logs = await run_in_threadpool(load, cursor)
            if detail is None:
                return
            for ev in logs:
                cursor = ev["id"]
                yield ServerSentEvent(data=json.dumps(ev), event="log", id=str(ev["id"]))
            key = _state_key(detail)
            t = time.monotonic()
            changed = key != prev_key
            if changed or (detail["status"] == "running" and t - last_snap >= SNAPSHOT_MIN_S):
                prev_key, last_snap = key, t
                yield ServerSentEvent(data=json.dumps(detail), event="snapshot")
            if detail["status"] in TERMINAL and not logs:
                yield ServerSentEvent(data=json.dumps({"status": detail["status"]}), event="end")
                return
            await asyncio.sleep(POLL_S)

    return EventSourceResponse(stream(), ping=15, headers={"X-Accel-Buffering": "no"})


def _state_key(detail: dict[str, Any]) -> str:
    """What makes a snapshot worth sending immediately (status/progress changes)."""
    return json.dumps(
        [
            detail["status"],
            round(detail["progress"], 3),
            detail["cancel_requested"],
            [(s["status"], round(s["progress"], 3), s["message"]) for s in detail["stages"]],
        ]
    )


def _int(v: str | None) -> int:
    try:
        return max(0, int(v)) if v else 0
    except ValueError:
        return 0
