"""Job / stage views for the API: the `Job` contract (docs/API.md), the monitor's detail, and ETA.

ETA per remaining stage, best source first:
1. the running stage's own rate (elapsed / progress), once it has moved;
2. history: the median realtime factor (runtime ÷ movie duration) of that stage's past runs;
3. this job's observed seconds per unit of stage weight (profiles.yaml `weights`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Float, func, select
from sqlalchemy.orm import Session

from amm.db.models import Job, JobEvent, Movie, StageRun
from amm.pipeline.clips import registry_for
from amm.pipeline.lanes import makespan
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import now
from amm.pipeline.registry import Registry

FINISHED = ("done", "skipped")


def realtime_history(session: Session) -> dict[str, float]:
    """Median runtime/duration per stage over completed runs."""
    rtf = StageRun.metrics["realtime_factor"].astext.cast(Float)
    rows = session.execute(
        select(StageRun.stage, func.percentile_cont(0.5).within_group(rtf))
        .where(StageRun.status == "done", StageRun.metrics.has_key("realtime_factor"))
        .group_by(StageRun.stage)
    ).all()
    return {stage: float(v) for stage, v in rows if v is not None}


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _ordered(rows: Sequence[StageRun], job: Job, registry: Registry) -> list[StageRun]:
    order = {n: i for i, n in enumerate(job.params.get("stages", []))}
    return sorted(rows, key=lambda r: order.get(r.stage, len(order)))


def stage_eta(
    rows: list[StageRun],
    job: Job,
    duration_s: float | None,
    history: dict[str, float],
    pconfig: PipelineConfig,
) -> tuple[dict[str, float | None], float | None]:
    """→ ({stage: remaining seconds}, total remaining seconds or None if unknown)."""
    t = now()
    rate_samples: list[tuple[float, float]] = []  # (seconds, weight units)
    for r in rows:
        w = pconfig.weight(r.stage)
        if r.status == "done" and r.metrics.get("runtime_s") is not None:
            rate_samples.append((float(r.metrics["runtime_s"]), w))
        elif r.status == "running" and r.started_at and r.progress > 0.02:
            el = (t - r.started_at).total_seconds()
            rate_samples.append((el, w * r.progress))
    per_weight = (
        sum(s for s, _ in rate_samples) / sum(w for _, w in rate_samples)
        if rate_samples and sum(w for _, w in rate_samples) > 0
        else None
    )

    out: dict[str, float | None] = {}
    for r in rows:
        if r.status in FINISHED:
            out[r.stage] = 0.0
            continue
        if r.status in ("failed", "cancelled"):
            out[r.stage] = None
            continue
        est: float | None = None
        hist = history.get(r.stage)
        if hist is not None and duration_s:
            est = hist * duration_s
        elif per_weight is not None:
            est = per_weight * pconfig.weight(r.stage)
        if r.status == "running" and r.started_at:
            el = (t - r.started_at).total_seconds()
            if r.progress >= 0.03 and el >= 2:
                est = el * (1 - r.progress) / r.progress
            elif est is not None:
                est = max(0.0, est * (1 - r.progress))
        out[r.stage] = est
    if job.status not in ("queued", "running"):
        return out, None
    pending = [v for k, v in out.items() if v is None and _status(rows, k) not in FINISHED]
    if pending:
        return out, None
    from amm.pipeline import default_registry

    registry = default_registry()
    left = {k: v for k, v in out.items() if v}
    known = {k: v for k, v in left.items() if k in registry}
    done = {r.stage for r in rows if r.status in FINISHED}
    total = makespan(registry, known, done, pconfig.settings.overlap.lanes)
    return out, total + sum(v for k, v in left.items() if k not in known)


def _status(rows: list[StageRun], stage: str) -> str:
    return next((r.status for r in rows if r.stage == stage), "pending")


def job_summary(
    job: Job,
    movie: Movie | None,
    rows: list[StageRun],
    history: dict[str, float],
    pconfig: PipelineConfig,
) -> dict[str, Any]:
    running = next((r for r in rows if r.status in ("running", "waiting")), None)
    _, eta = stage_eta(rows, job, movie.duration_s if movie else None, history, pconfig)
    return {
        "id": job.id,
        "movie_id": job.movie_id,
        "movie_title": movie.title if movie else None,
        "label": (job.params or {}).get("label"),
        "kind": job.kind,
        "status": job.status,
        "progress": round(float(job.progress or 0), 4) if job.status != "done" else 1.0,
        "stage": running.stage if running else None,
        "eta_s": round(eta) if eta is not None else None,
        "error": job.error,
        "created_at": _iso(job.created_at),
    }


def job_detail(
    session: Session, job: Job, registry: Registry, pconfig: PipelineConfig
) -> dict[str, Any]:
    movie = session.get(Movie, job.movie_id) if job.movie_id else None
    registry = registry_for(session, movie, registry)
    rows = _ordered(
        list(session.scalars(select(StageRun).where(StageRun.job_id == job.id))), job, registry
    )
    history = realtime_history(session)
    etas, _ = stage_eta(rows, job, movie.duration_s if movie else None, history, pconfig)
    base = job_summary(job, movie, rows, history, pconfig)
    forced = job.params.get("force")  # stage names; persona jobs store a plain true / false
    force = set(forced) if isinstance(forced, list) else set()
    stages = []
    for r in rows:
        cls = registry.get(r.stage) if r.stage in registry else None
        runtime = r.metrics.get("runtime_s")
        if r.status in ("running", "waiting") and r.started_at:
            runtime = round((now() - r.started_at).total_seconds(), 1)
        stages.append(
            {
                "name": r.stage,
                "label": cls.display_label() if cls else r.stage,
                "description": cls.description if cls else "",
                "resource": cls.resource if cls else "cpu",
                "depends_on": list(cls.depends_on) if cls else [],
                "version": r.stage_version or (cls.version if cls else ""),
                "status": r.status,
                "progress": round(float(r.progress or 0), 4),
                "message": r.message,
                "attempts": r.attempts,
                "forced": r.stage in force,
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
                "runtime_s": runtime,
                "peak_rss_mb": r.metrics.get("peak_rss_mb"),
                "eta_s": round(e) if (e := etas.get(r.stage)) is not None else None,
                "error": r.error,
                "metrics": r.metrics,
                "outputs": _public_outputs(r.outputs),
            }
        )
    last_event = session.scalar(select(func.max(JobEvent.id)).where(JobEvent.job_id == job.id))
    return {
        **base,
        "profile": job.params.get("profile"),
        "params": job.params,
        "attempts": job.attempts,
        "worker_id": job.worker_id,
        "cancel_requested": job.cancel_requested,
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "heartbeat_at": _iso(job.heartbeat_at),
        "movie_duration_s": movie.duration_s if movie else None,
        "stages": stages,
        "edges": [[a, b] for a, b in registry.edges() if a in job.params.get("stages", [])],
        "last_event_id": last_event or 0,
    }


def _public_outputs(outputs: dict[str, Any]) -> dict[str, Any]:
    """Outputs minus bulky lists (sprite sheet names etc.)."""
    return {k: v for k, v in (outputs or {}).items() if k not in ("files", "sheets")}


def event_view(e: JobEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "ts": _iso(e.created_at),
        "kind": e.kind,
        "level": e.level,
        "stage": e.stage,
        "message": e.message,
        "data": {k: v for k, v in (e.data or {}).items() if k != "traceback"},
    }


def events_after(session: Session, job_id: int, after_id: int, limit: int = 500) -> list[JobEvent]:
    return list(
        session.scalars(
            select(JobEvent)
            .where(JobEvent.job_id == job_id, JobEvent.id > after_id)
            .order_by(JobEvent.id)
            .limit(limit)
        )
    )


def active_summaries(
    session: Session,
    pconfig: PipelineConfig,
    *,
    status: str = "active",
    movie_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    q = select(Job).order_by(Job.id.desc()).limit(limit)
    if status == "active":
        q = q.where(Job.status.in_(("queued", "running")))
    elif status != "all":
        q = q.where(Job.status == status)
    if movie_id is not None:
        q = q.where(Job.movie_id == movie_id)
    jobs = list(session.scalars(q))
    if status == "active":
        jobs.sort(key=lambda j: (j.status != "running", j.id))
    if not jobs:
        return []
    ids = [j.id for j in jobs]
    rows_by_job: dict[int, list[StageRun]] = {i: [] for i in ids}
    for r in session.scalars(select(StageRun).where(StageRun.job_id.in_(ids))):
        if r.job_id is not None:
            rows_by_job[r.job_id].append(r)
    movies = {
        m.id: m
        for m in session.scalars(
            select(Movie).where(Movie.id.in_({j.movie_id for j in jobs if j.movie_id}))
        )
    }
    history = realtime_history(session)
    return [
        job_summary(j, movies.get(j.movie_id or -1), rows_by_job[j.id], history, pconfig)
        for j in jobs
    ]
