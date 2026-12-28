"""Postgres-backed job queue.

- Jobs are claimed with `SELECT … FOR UPDATE SKIP LOCKED`, so any number of `amm worker`
  processes can poll the same table safely.
- A movie never has two jobs running at once (its files would collide).
- A running job whose heartbeat is older than `stale_after_s`, or whose worker process on this host
  is gone, goes back to `queued`; the next worker resumes it (done stages are kept).
- Cancel is a flag the worker's heartbeat sees; a queued job is cancelled immediately.
"""

from __future__ import annotations

import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import psutil
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import Job, JobEvent, Movie, StageRun

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
TERMINAL = ("done", "failed", "cancelled")


def worker_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def now() -> datetime:
    return datetime.now(UTC)


def emit(
    session: Session,
    job_id: int,
    message: str,
    *,
    kind: str = "log",
    level: str = "info",
    stage: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    session.add(
        JobEvent(
            job_id=job_id, kind=kind, level=level, stage=stage, message=message, data=data or {}
        )
    )


def create_job(
    session: Session,
    movie: Movie,
    *,
    kind: str,
    stages: list[str],
    force: list[str] | None = None,
    profile: str | None = None,
    priority: int = 0,
    keep_upstream: bool = False,
) -> Job:
    """Queue a job for `movie`. `stages` is the full ordered plan; `force` re-runs even if fresh.
    `keep_upstream`: finished stages the forced ones build on are kept even if they are stale."""
    params: dict[str, Any] = {
        "profile": profile or movie.analysis_profile,
        "stages": stages,
        "force": force or [],
    }
    if keep_upstream:
        params["keep_upstream"] = True
    job = Job(movie_id=movie.id, kind=kind, status="queued", priority=priority, params=params)
    session.add(job)
    session.flush()
    for name in stages:
        session.add(
            StageRun(
                job_id=job.id,
                movie_id=movie.id,
                stage=name,
                stage_version="",
                config_hash="",
                status="pending",
            )
        )
    if movie.status not in ("analyzing",):
        movie.status = "queued"
    emit(
        session,
        job.id,
        f"Queued {kind} ({params['profile']} profile): {', '.join(stages)}",
        kind="job",
        data={"status": "queued", "force": params["force"]},
    )
    return job


def active_job(session: Session, movie_id: int) -> Job | None:
    return session.scalars(
        select(Job)
        .where(Job.movie_id == movie_id, Job.status.in_(ACTIVE))
        .order_by(Job.id.desc())
        .limit(1)
    ).first()


def _dead_local_workers(worker_ids: list[str]) -> list[str]:
    host = socket.gethostname()
    dead = []
    for wid in worker_ids:
        h, _, pid = wid.rpartition(":")
        if h == host and pid.isdigit() and not psutil.pid_exists(int(pid)):
            dead.append(wid)
    return dead


def requeue_orphans(
    sf: sessionmaker[Session], stale_after_s: float, max_crashes: int = 3
) -> list[int]:
    """Put back running jobs whose worker died (dead pid on this host, or a stale heartbeat).

    A dead worker is counted against the stages it was running (`params.crashes`). A stage that took
    `max_crashes` workers down (usually macOS killing it for memory) fails the job, so it cannot
    loop for ever. A stale heartbeat (a laptop that slept) is not a crash."""
    with sf.begin() as s:
        running = s.execute(
            select(Job.id, Job.worker_id, Job.heartbeat_at).where(Job.status == "running")
        ).all()
        if not running:
            return []
        cutoff = now() - timedelta(seconds=stale_after_s)
        dead = set(_dead_local_workers([w for _, w, _ in running if w]))
        ids = [
            jid
            for jid, wid, hb in running
            if (wid in dead) or hb is None or hb < cutoff or wid is None
        ]
        if not ids:
            return []
        # Re-check under row locks so a live worker's heartbeat can't race us.
        locked = s.scalars(
            select(Job)
            .where(Job.id.in_(ids), Job.status == "running")
            .with_for_update(skip_locked=True)
        ).all()
        out = []
        for job in locked:
            if job.worker_id in dead and _count_crash(s, job, max_crashes):
                continue
            reason = "worker process exited" if job.worker_id in dead else "heartbeat timed out"
            emit(
                s,
                job.id,
                f"Worker {job.worker_id} lost ({reason}); job re-queued and will resume",
                kind="job",
                level="warning",
                data={"status": "queued", "resumed_from": job.worker_id},
            )
            job.status = "queued"
            job.worker_id = None
            s.execute(
                update(StageRun)
                .where(StageRun.job_id == job.id, StageRun.status.in_(("running", "waiting")))
                .values(status="pending", message="interrupted; will resume")
            )
            out.append(job.id)
        return out


def _count_crash(s: Session, job: Job, max_crashes: int) -> bool:
    """Count a dead worker against the stages it was running. True = the job failed for good."""
    running = s.scalars(
        select(StageRun)
        .where(StageRun.job_id == job.id, StageRun.status == "running")
        .order_by(StageRun.id)
    ).all()
    crashes = dict(job.params.get("crashes") or {})
    for r in running:
        crashes[r.stage] = int(crashes.get(r.stage, 0)) + 1
    job.params = {**job.params, "crashes": crashes}
    worst = next((r for r in running if crashes[r.stage] >= max_crashes), None)
    if worst is None:
        return False
    msg = (
        f"the worker died {crashes[worst.stage]} times during this stage, most likely killed for "
        "using too much memory. Close other apps or use the fast profile, then retry"
    )
    for r in running:
        if r is worst:
            r.status, r.error, r.finished_at = "failed", msg, now()
        else:
            r.status, r.message = "pending", "interrupted"
    job.status, job.finished_at, job.error = "failed", now(), f"{worst.stage}: {msg}"
    movie = s.get(Movie, job.movie_id) if job.movie_id else None
    if movie is not None:
        movie.status = "failed"
    emit(
        s, job.id, f"Job failed ({job.error})", kind="job", level="error", data={"status": "failed"}
    )
    return True


def claim_next_job(sf: sessionmaker[Session], worker_id: str) -> int | None:
    """Atomically take the next queued job (priority, then FIFO). Skips movies already running."""
    with sf.begin() as s:
        row = s.execute(
            text(
                """
                SELECT j.id FROM jobs j
                WHERE j.status = 'queued' AND NOT j.cancel_requested
                  AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.status = 'running'
                                  AND r.movie_id = j.movie_id)
                ORDER BY j.priority DESC, j.id
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            )
        ).first()
        if row is None:
            return None
        job = s.get(Job, row[0])
        assert job is not None
        job.status = "running"
        job.worker_id = worker_id
        job.attempts = (job.attempts or 0) + 1
        job.heartbeat_at = now()
        if job.started_at is None:
            job.started_at = now()
        verb = "Started" if job.attempts == 1 else f"Resumed (attempt {job.attempts})"
        emit(s, job.id, f"{verb} on worker {worker_id}", kind="job", data={"status": "running"})
        return job.id


def heartbeat(sf: sessionmaker[Session], job_id: int, worker_id: str) -> tuple[bool, bool]:
    """→ (still the owner, cancel requested)."""
    with sf.begin() as s:
        row = s.execute(
            update(Job)
            .where(Job.id == job_id, Job.worker_id == worker_id, Job.status == "running")
            .values(heartbeat_at=now())
            .returning(Job.cancel_requested)
        ).first()
    if row is None:
        return False, False
    return True, bool(row[0])


def fail_job(sf: sessionmaker[Session], job_id: int, worker_id: str, error: str) -> None:
    """Mark a job this worker holds as failed (nothing if it finished or moved on meanwhile)."""
    with sf.begin() as s:
        job = s.get(Job, job_id, with_for_update=True)
        if job is None or job.worker_id != worker_id or job.status != "running":
            return
        job.status, job.finished_at, job.error = "failed", now(), error[:2000]
        if job.movie_id is not None and (movie := s.get(Movie, job.movie_id)) is not None:
            movie.status = "failed"
        emit(s, job_id, f"Job failed ({error[:500]})", kind="job", level="error",
             data={"status": "failed"})  # fmt: skip


def request_cancel(session: Session, job: Job) -> Job:
    if job.status not in ACTIVE:
        return job
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = now()
        session.execute(
            update(StageRun)
            .where(StageRun.job_id == job.id, StageRun.status.in_(("pending", "waiting")))
            .values(status="cancelled")
        )
        movie = session.get(Movie, job.movie_id) if job.movie_id else None
        if movie is not None:
            movie.status = settled_movie_status(session, movie.id)
        emit(
            session, job.id, "Cancelled before it started", kind="job", data={"status": "cancelled"}
        )
    else:
        emit(
            session,
            job.id,
            "Cancel requested; stopping at the next safe point",
            kind="job",
            level="warning",
        )
    return job


def settled_movie_status(session: Session, movie_id: int) -> str:
    """Movie status when no job is active: analyzed if any analysis ever completed."""
    ok = session.scalar(
        select(Job.id).where(Job.movie_id == movie_id, Job.status == "done").limit(1)
    )
    return "analyzed" if ok else "new"
