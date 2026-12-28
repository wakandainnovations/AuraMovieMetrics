"""Runs one claimed job: its stages in DAG order, with skip, retry, cancel and resume semantics.

The main lane runs the plan strictly in order. Stages marked `overlap` (the proxy encode, credits
OCR, the scene LLM calls…) run beside it on up to `pipeline.overlap.lanes` helper threads as soon as
their dependencies are done, if enough memory is free. Models stay on the main thread: MLX and MPS
state is tied to it. With 0 lanes everything runs in order on one thread.

Per stage:
1. Already `done`/`skipped` in this job (a resumed job)? Keep it.
2. Not forced, and an earlier run for this movie has the same `stage_version` + `config_hash`
   and its outputs are still on disk? → `skipped` (outputs reused).
3. Otherwise run it: gpu-heavy stages first take the global GPU slot (a Postgres advisory lock, so
   at most one runs across all workers). Failures retry with exponential backoff; a
   NonRetryableError fails at once. Runtime, attempts and peak RSS (worker + children) are recorded.

Out of memory: the retry runs with half the batch size (`StageContext.batch`). A stage that takes
the whole worker down `max_crashes` times fails its job instead of looping (queue.requeue_orphans).
Disk full: the stage fails at once with what to do, and a stage never starts under `min_free_gb`.

A cancel request, a worker shutdown (Ctrl-C/SIGTERM) or losing the job (another worker re-queued
it after a missed heartbeat) all stop the running stage at its next `check_cancelled()` (ffmpeg is
terminated). Cancel ends the job; shutdown puts it back in the queue to resume.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.core.storage import movie_dir
from amm.db.models import Job, Movie, StageRun
from amm.pipeline.clips import registry_for
from amm.pipeline.failures import DiskFullError, check_disk, is_disk_full, is_oom
from amm.pipeline.lanes import Lanes
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import emit, heartbeat, now, settled_movie_status
from amm.pipeline.registry import Registry
from amm.pipeline.stage import (
    LogLevel,
    MovieInfo,
    NonRetryableError,
    Stage,
    StageCancelled,
    StageContext,
    reap_movie_dir,
)

log = logging.getLogger(__name__)

MOVIE_FIELDS = frozenset(
    {
        "title",
        "year",
        "languages",
        "file_hash",
        "file_size_bytes",
        "duration_s",
        "fps",
        "width",
        "height",
        "codec_info",
    }
)
_LOG_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def gpu_lock_key(schema: str) -> int:
    """Advisory-lock key for the single GPU-heavy slot (per schema, so tests don't collide)."""
    return zlib.crc32(f"amm:gpu-heavy:{schema}".encode())


class PeakMemory:
    """Samples RSS of this process + its children; `.peak_mb` is the max seen. Also watches the
    whole machine: `on_low` is called once when under `low_gb` was available for `low_after_s`,
    because a machine that swaps makes a stage many times slower without any error."""

    def __init__(
        self,
        interval_s: float,
        low_gb: float = 0.0,
        low_after_s: float = 20.0,
        on_low: Callable[[float], None] | None = None,
    ) -> None:
        self.interval_s = interval_s
        self.low_gb, self.low_after_s, self.on_low = low_gb, low_after_s, on_low
        self.low_s = 0.0  # time spent short of memory
        self.peak = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._proc = psutil.Process()

    def _sample(self) -> None:
        try:
            total = self._proc.memory_info().rss
            for c in self._proc.children(recursive=True):
                with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                    total += c.memory_info().rss
        except psutil.Error:
            return
        self.peak = max(self.peak, total)

    def _loop(self) -> None:
        streak = 0.0
        while not self._stop.wait(self.interval_s):
            self._sample()
            if not self.low_gb:
                continue
            free = psutil.virtual_memory().available / 1024**3
            if free >= self.low_gb:
                streak = 0.0
                continue
            streak += self.interval_s
            self.low_s += self.interval_s
            if self.on_low is not None and streak >= self.low_after_s:
                tell, self.on_low = self.on_low, None
                try:
                    tell(free)
                except Exception:
                    log.exception("could not report low memory")

    def __enter__(self) -> PeakMemory:
        self._sample()
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._sample()

    @property
    def peak_mb(self) -> float:
        return round(self.peak / 1024**2, 1)


@dataclass
class _JobState:
    job_id: int
    plan: list[str]
    weights: dict[str, float]
    registry: Registry
    done: set[str] = field(default_factory=set)
    running: dict[str, float] = field(default_factory=dict)  # stage → fraction done
    kept: dict[str, int] = field(default_factory=dict)  # stage → earlier run kept as it is

    @property
    def progress(self) -> float:
        total = sum(self.weights[s] for s in self.plan) or 1.0
        got = sum(self.weights[s] for s in self.done)
        got += sum(self.weights[s] * f for s, f in list(self.running.items()) if s not in self.done)
        return min(1.0, got / total)


class JobRunner:
    def __init__(
        self,
        sf: sessionmaker[Session],
        settings: Settings,
        registry: Registry,
        pconfig: PipelineConfig,
        worker_id: str,
        shutdown: threading.Event | None = None,
    ) -> None:
        self.sf = sf
        self.settings = settings
        self.registry = registry
        self.pconfig = pconfig
        self.worker_id = worker_id
        self.shutdown = shutdown or threading.Event()

    # ----------------------------------------------------------------------------------------
    def run_job(self, job_id: int) -> str:
        """Run a job this worker has claimed. Returns its final status (or 'queued'/'lost')."""
        with self.sf.begin() as s:
            job = s.get(Job, job_id)
            if job is None or job.movie_id is None:
                raise ValueError(f"job {job_id} not found or has no movie")
            movie = s.get(Movie, job.movie_id)
            assert movie is not None
            profile = str(job.params.get("profile") or movie.analysis_profile)
            registry = registry_for(s, movie, self.registry)  # P27: clips have their own graph
            plan = registry.order([n for n in job.params.get("stages", []) if n in registry])
            unknown = [n for n in job.params.get("stages", []) if n not in registry]
            force = set(job.params.get("force", []))
            info = _movie_info(movie, profile)
            existing = {
                r.stage: r for r in s.scalars(select(StageRun).where(StageRun.job_id == job_id))
            }
            for name in plan:
                if name not in existing:
                    s.add(
                        StageRun(
                            job_id=job_id,
                            movie_id=movie.id,
                            stage=name,
                            stage_version="",
                            config_hash="",
                            status="pending",
                        )
                    )
            movie.status = "analyzing"
            crashes = dict(job.params.get("crashes") or {})
            kept = _kept_upstream(s, movie.id, registry, plan, force, job)
            if unknown:
                emit(s, job_id, f"Ignoring stages no longer registered: {unknown}", level="warning")

        fingerprints = self.pconfig.fingerprints(
            registry, profile, pinned={n: h for n, (_, h) in kept.items()}
        )
        state = _JobState(
            job_id,
            plan,
            {n: self.pconfig.weight(n) for n in plan},
            registry,
            kept={n: run_id for n, (run_id, _) in kept.items()},
        )
        self._clean_up_after_crash(job_id, info.id)
        cancel = threading.Event()
        stop_reason = {"value": "cancelled"}
        hb = _Heartbeat(self, job_id, cancel, stop_reason)
        hb.start()
        try:

            def run(name: str) -> str:
                return self._run_stage(
                    name,
                    info.id,
                    profile,
                    fingerprints[name],
                    name in force,
                    state,
                    cancel,
                    stop_reason,
                    crashes=int(crashes.get(name, 0)),
                )

            ov = self.pconfig.settings.overlap
            result = Lanes(registry, plan, run, ov.lanes, min_free_gb=ov.min_free_memory_gb).run()
            if result != "ok":
                return self._finish(job_id, info.id, result, stop_reason["value"])
            return self._finish(job_id, info.id, "done", None)
        finally:
            hb.stop()

    # ----------------------------------------------------------------------------------------
    def _run_stage(
        self,
        name: str,
        movie_id: int,
        profile: str,
        fingerprint: str,
        forced: bool,
        state: _JobState,
        cancel: threading.Event,
        stop_reason: dict[str, str],
        crashes: int = 0,
    ) -> str:
        """→ 'ok' | 'failed' | 'stopped'."""
        cls = state.registry.get(name)
        job_id = state.job_id
        with self.sf.begin() as s:
            m = s.get(Movie, movie_id)
            assert m is not None
            movie = _movie_info(m, profile)  # re-read: earlier stages fill in duration etc.
            row = _row(s, job_id, name)
            if row.status in ("done", "skipped"):
                state.done.add(name)
                return "ok"
            upstream = self._upstream_outputs(s, job_id, cls)
            if upstream is None:
                row.status = "failed"
                row.error = "an upstream stage has no usable outputs"
                emit(s, job_id, f"{name}: missing upstream outputs", level="error", stage=name)
                return "failed"
            kept = s.get(StageRun, state.kept[name]) if name in state.kept else None
            prev = kept or (
                None if forced else _fresh_run(s, movie.id, name, cls.version, fingerprint, job_id)
            )

        stage = cls()
        ctx = self._context(
            stage, movie, profile, fingerprint, forced, upstream, state, cancel, stop_reason
        )
        if prev is not None and _outputs_ok(stage, ctx, prev.outputs):
            # an interrupted attempt may have left a checkpoint / part files: they are stale now
            ctx.clear_checkpoint()
            stage.discard_partial(ctx)
            with self.sf.begin() as s:
                row = _row(s, job_id, name)
                row.status, row.progress = "skipped", 1.0
                row.stage_version, row.config_hash = prev.stage_version, fingerprint
                row.outputs = prev.outputs
                row.metrics = {"skipped_from_run": prev.id, "skipped_from_job": prev.job_id}
                old = kept is not None and prev.stage_version != cls.version
                row.message = (
                    f"kept from an earlier run (v{prev.stage_version}, now v{cls.version})"
                    if old
                    else "kept from an earlier run"
                    if kept is not None
                    else "up to date (same version + config)"
                )
                row.started_at = row.finished_at = now()
                emit(
                    s,
                    job_id,
                    f"{name}: skipped, {row.message}",
                    kind="stage",
                    stage=name,
                    data={"status": "skipped"},
                )
            state.done.add(name)
            self._flush_job_progress(state)
            return "ok"

        if forced:
            ctx.clear_checkpoint()
        ctx.oom_retries = crashes  # a stage that took a worker down starts with smaller batches

        retry = self.pconfig.settings.retry
        attempt = 0
        while True:
            attempt += 1
            with self._gpu_slot(cls, ctx, job_id):
                with self.sf.begin() as s:
                    row = _row(s, job_id, name)
                    row.status, row.error = "running", None
                    row.stage_version, row.config_hash = cls.version, fingerprint
                    row.attempts = (row.attempts or 0) + 1
                    row.started_at = row.started_at or now()
                    row.message = None
                    total_attempts = row.attempts
                    emit(
                        s,
                        job_id,
                        f"{name}: running (v{cls.version}, attempt {attempt}"
                        f"{'' if total_attempts == attempt else f', {total_attempts} total'})",
                        kind="stage",
                        stage=name,
                        data={"status": "running"},
                    )
                state.running[name] = 0.0
                t0 = time.monotonic()
                cpu0 = psutil.Process().cpu_times()
                error: BaseException | None = None
                outputs: dict[str, Any] = {}
                cfg = self.pconfig.settings
                with PeakMemory(
                    cfg.memory_sample_s,
                    cfg.low_memory_gb,
                    cfg.low_memory_after_s,
                    lambda free: self._tell_low_memory(job_id, name, free),
                ) as mem:
                    try:
                        ctx.check_cancelled()
                        check_disk(self.settings.amm_data_dir, self.pconfig.settings.min_free_gb)
                        outputs = stage.run(ctx) or {}
                    except BaseException as exc:
                        error = exc
                runtime = round(time.monotonic() - t0, 3)
                cpu1 = psutil.Process().cpu_times()
                metrics = {
                    "runtime_s": runtime,
                    "peak_rss_mb": mem.peak_mb,
                    "cpu_s": round((cpu1.user - cpu0.user) + (cpu1.system - cpu0.system), 2),
                    "attempts": attempt,
                }
                if mem.low_s >= self.pconfig.settings.low_memory_after_s:
                    metrics["low_memory_s"] = round(mem.low_s)
                if movie.duration_s:
                    metrics["realtime_factor"] = round(runtime / movie.duration_s, 4)

            if error is None:
                stage_metrics = outputs.pop("metrics", {}) if isinstance(outputs, dict) else {}
                with self.sf.begin() as s:
                    row = _row(s, job_id, name)
                    row.status, row.progress, row.finished_at = "done", 1.0, now()
                    row.outputs = outputs
                    row.metrics = {**metrics, **stage_metrics}
                    row.message = None
                    emit(
                        s,
                        job_id,
                        f"{name}: done in {_fmt_s(runtime)} (peak {metrics['peak_rss_mb']:.0f} MB)",
                        kind="stage",
                        stage=name,
                        data={"status": "done", "metrics": row.metrics},
                    )
                ctx.clear_checkpoint()
                state.done.add(name)
                state.running.pop(name, None)
                self._flush_job_progress(state)
                return "ok"

            if isinstance(error, StageCancelled) or (
                cancel.is_set() and not isinstance(error, NonRetryableError)
            ):
                return self._stopped(job_id, name, stop_reason["value"], metrics)

            if isinstance(error, KeyboardInterrupt | SystemExit):
                raise error
            state.running.pop(name, None)
            if is_disk_full(error) and not isinstance(error, DiskFullError):
                error = DiskFullError.from_error(self.settings.amm_data_dir, error)
            oom = is_oom(error)
            if oom:
                ctx.oom_retries += 1
                _free_memory()
            msg = f"{type(error).__name__}: {error}"
            retryable = not isinstance(error, NonRetryableError) and attempt < retry.max_attempts
            log.warning("stage %s attempt %d failed: %s", name, attempt, msg)
            with self.sf.begin() as s:
                row = _row(s, job_id, name)
                row.error, row.metrics = msg, metrics
                emit(
                    s,
                    job_id,
                    f"{name}: attempt {attempt} failed: {msg}",
                    stage=name,
                    level="warning" if retryable else "error",
                    data={"traceback": "".join(traceback.format_exception(error))[-4000:]},
                )
                if not retryable:
                    row.status, row.finished_at = "failed", now()
                    emit(
                        s,
                        job_id,
                        f"{name}: failed",
                        kind="stage",
                        stage=name,
                        level="error",
                        data={"status": "failed"},
                    )
                    return "failed"
                delay = retry.delay(attempt)
                row.status, row.message = "waiting", f"retrying in {delay:.0f}s"
                emit(
                    s,
                    job_id,
                    f"{name}: retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1} of {retry.max_attempts}"
                    f"{', smaller batches: it ran out of memory' if oom else ''})",
                    stage=name,
                )
            if cancel.wait(delay):
                return self._stopped(job_id, name, stop_reason["value"], metrics)

    def _tell_low_memory(self, job_id: int, name: str, free_gb: float) -> None:
        with self.sf.begin() as s:
            emit(
                s,
                job_id,
                f"{name}: this computer is short of memory ({free_gb:.1f} GB free), which can make "
                "it many times slower. Close other programs, such as browsers and IDEs",
                stage=name,
                level="warning",
            )

    def _stopped(self, job_id: int, name: str, reason: str, metrics: dict[str, Any]) -> str:
        with self.sf.begin() as s:
            row = _row(s, job_id, name)
            if reason == "cancelled":
                row.status, row.message = "cancelled", "cancelled"
            else:  # shutdown / lost: resumable
                row.status, row.message = "pending", f"interrupted ({reason}); will resume"
            row.metrics = metrics
            if reason != "lost":
                emit(
                    s,
                    job_id,
                    f"{name}: stopped ({reason})",
                    kind="stage",
                    stage=name,
                    level="warning",
                    data={"status": row.status},
                )
        return "stopped"

    # ----------------------------------------------------------------------------------------
    @contextmanager
    def _gpu_slot(self, cls: type[Stage], ctx: StageContext, job_id: int) -> Iterator[None]:
        if cls.resource != "gpu-heavy":
            yield
            return
        engine = self.sf.kw["bind"]
        key = gpu_lock_key(self.settings.amm_db_schema)
        conn = engine.connect()
        acquired = False
        try:
            waited = False
            while True:
                acquired = bool(
                    conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar()
                )
                conn.commit()
                if acquired:
                    break
                if not waited:
                    waited = True
                    with self.sf.begin() as s:
                        row = _row(s, job_id, cls.name)
                        row.status, row.message = "waiting", "waiting for the GPU slot"
                        emit(s, job_id, f"{cls.name}: waiting for the GPU slot", stage=cls.name)
                if ctx.cancel_event.wait(0.5):
                    break  # the stage body's check_cancelled() stops it
            yield
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                conn.commit()
            conn.close()

    def _upstream_outputs(
        self, s: Session, job_id: int, cls: type[Stage]
    ) -> dict[str, dict[str, Any]] | None:
        out: dict[str, dict[str, Any]] = {}
        for dep in cls.depends_on:
            r = s.scalars(
                select(StageRun).where(StageRun.job_id == job_id, StageRun.stage == dep)
            ).first()
            if r is None or r.status not in ("done", "skipped"):
                return None
            out[dep] = dict(r.outputs or {})
        return out

    def _context(
        self,
        stage: Stage,
        movie: MovieInfo,
        profile: str,
        fingerprint: str,
        forced: bool,
        upstream: dict[str, dict[str, Any]],
        state: _JobState,
        cancel: threading.Event,
        stop_reason: dict[str, str],
    ) -> StageContext:
        name = stage.name
        job_id = state.job_id
        last_flush = {"t": 0.0}
        flush_s = self.pconfig.settings.progress_flush_s

        def progress(fraction: float, message: str | None) -> None:
            if name in state.running:
                state.running[name] = fraction
            t = time.monotonic()
            if t - last_flush["t"] < flush_s and fraction < 1.0:
                return
            last_flush["t"] = t
            with self.sf.begin() as s:
                values: dict[str, Any] = {"progress": fraction}
                if message is not None:
                    values["message"] = message
                s.execute(
                    update(StageRun)
                    .where(StageRun.job_id == job_id, StageRun.stage == name)
                    .values(**values)
                )
                s.execute(update(Job).where(Job.id == job_id).values(progress=state.progress))

        def log_line(message: str, level: LogLevel) -> None:
            log.log(_LOG_LEVELS.get(level, logging.INFO), "[job %s] %s: %s", job_id, name, message)
            with self.sf.begin() as s:
                emit(s, job_id, message, level=level, stage=name)

        def update_movie(fields: dict[str, Any]) -> None:
            bad = set(fields) - MOVIE_FIELDS
            if bad:
                raise ValueError(f"stage may not write movie fields {sorted(bad)}")
            with self.sf.begin() as s:
                s.execute(update(Movie).where(Movie.id == movie.id).values(**fields))

        return StageContext(
            movie=movie,
            movie_dir=movie_dir(self.settings.amm_data_dir, movie.id),
            config=self.pconfig.stage_config(state.registry, name, profile),
            upstream=upstream,
            stage_name=name,
            config_hash=fingerprint,
            forced=forced,
            cancel_event=cancel,
            _progress=progress,
            _log=log_line,
            _update_movie=update_movie,
            _stop_reason=lambda: stop_reason["value"],
            _sessions=self.sf,
        )

    def _clean_up_after_crash(self, job_id: int, movie_id: int) -> None:
        """Before any stage starts: kill ffmpeg children a dead worker left for this movie, then
        delete its half-written files. Never later: stages overlap, and a sweep would delete what
        another one is writing."""
        d = movie_dir(self.settings.amm_data_dir, movie_id)
        killed, swept = reap_movie_dir(d)
        with self.sf.begin() as s:
            if killed:
                emit(
                    s,
                    job_id,
                    f"Killed orphaned process(es) {killed} from a previous worker",
                    level="warning",
                )
            if swept:
                emit(
                    s,
                    job_id,
                    f"Removed {len(swept)} stale partial file(s) from an interrupted run",
                    level="warning",
                )

    def _flush_job_progress(self, state: _JobState) -> None:
        with self.sf.begin() as s:
            s.execute(update(Job).where(Job.id == state.job_id).values(progress=state.progress))

    def _finish(self, job_id: int, movie_id: int, result: str, reason: str | None) -> str:
        with self.sf.begin() as s:
            job = s.get(Job, job_id)
            movie = s.get(Movie, movie_id)
            assert job is not None and movie is not None
            if job.worker_id != self.worker_id or job.status != "running":
                return "lost"  # someone re-queued it; don't touch
            if result == "done":
                job.status, job.progress, job.finished_at, job.error = "done", 1.0, now(), None
                movie.status = "analyzed"
                emit(s, job_id, "Job complete", kind="job", data={"status": "done"})
            elif result == "failed":
                failed = s.scalars(
                    select(StageRun).where(StageRun.job_id == job_id, StageRun.status == "failed")
                ).first()
                job.status, job.finished_at = "failed", now()
                job.error = f"{failed.stage}: {failed.error}" if failed else "failed"
                movie.status = "failed"
                emit(
                    s,
                    job_id,
                    f"Job failed ({job.error})",
                    kind="job",
                    level="error",
                    data={"status": "failed"},
                )
            elif reason == "cancelled":
                job.status, job.finished_at = "cancelled", now()
                s.execute(
                    update(StageRun)
                    .where(StageRun.job_id == job_id, StageRun.status.in_(("pending", "waiting")))
                    .values(status="cancelled")
                )
                movie.status = settled_movie_status(s, movie_id)
                emit(
                    s,
                    job_id,
                    "Job cancelled",
                    kind="job",
                    level="warning",
                    data={"status": "cancelled"},
                )
            elif reason == "lost":
                return "lost"
            else:  # worker shutdown → back to the queue, resumes later
                job.status, job.worker_id = "queued", None
                movie.status = "queued"
                emit(
                    s,
                    job_id,
                    "Worker stopped; job re-queued and will resume",
                    kind="job",
                    level="warning",
                    data={"status": "queued"},
                )
                return "queued"
            return job.status


class _Heartbeat:
    """Background heartbeat: keeps the claim alive, notices cancel / shutdown / lost ownership."""

    def __init__(
        self, runner: JobRunner, job_id: int, cancel: threading.Event, reason: dict[str, str]
    ) -> None:
        self.runner, self.job_id, self.cancel, self.reason = runner, job_id, cancel, reason
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"hb-{job_id}")

    def start(self) -> None:
        self._beat()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _beat(self) -> None:
        if self.runner.shutdown.is_set() and not self.cancel.is_set():
            self.reason["value"] = "shutdown"
            self.cancel.set()
            return
        try:
            owner, cancel_requested = heartbeat(self.runner.sf, self.job_id, self.runner.worker_id)
        except Exception:  # transient DB error: try again next beat
            log.exception("heartbeat failed for job %s", self.job_id)
            return
        if not owner and not self.cancel.is_set():
            self.reason["value"] = "lost"
            self.cancel.set()
        elif cancel_requested and not self.cancel.is_set():
            self.reason["value"] = "cancelled"
            self.cancel.set()

    def _loop(self) -> None:
        interval = self.runner.pconfig.settings.heartbeat_s
        last = time.monotonic()
        while not self._stop.wait(0.2):
            if self.runner.shutdown.is_set() or time.monotonic() - last >= interval:
                last = time.monotonic()
                self._beat()


# --------------------------------------------------------------------------------------------
def _row(s: Session, job_id: int, stage: str) -> StageRun:
    row = s.scalars(
        select(StageRun).where(StageRun.job_id == job_id, StageRun.stage == stage)
    ).first()
    if row is None:
        raise RuntimeError(f"no stage_run for job {job_id} stage {stage}")
    return row


def _fresh_run(
    s: Session, movie_id: int, stage: str, version: str, fingerprint: str, job_id: int
) -> StageRun | None:
    return s.scalars(
        select(StageRun)
        .where(
            StageRun.movie_id == movie_id,
            StageRun.stage == stage,
            StageRun.status == "done",
            StageRun.stage_version == version,
            StageRun.config_hash == fingerprint,
            StageRun.job_id != job_id,
        )
        .order_by(StageRun.finished_at.desc().nulls_last(), StageRun.id.desc())
        .limit(1)
    ).first()


def _kept_upstream(
    s: Session, movie_id: int, registry: Registry, plan: list[str], force: set[str], job: Job
) -> dict[str, tuple[int, str]]:
    """A rerun keeps finished upstream stages even if their settings or version changed since
    (`keep_upstream`): rerunning one score must not quietly repeat hours of separation and speech
    recognition. → {stage: (run id, its config hash)}; the hash feeds the fingerprints of what is
    rebuilt on it, so a later full analysis still sees that it stands on older inputs."""
    if not job.params.get("keep_upstream"):
        return {}
    rebuilt = set(force)
    out: dict[str, tuple[int, str]] = {}
    for name in plan:
        if name in rebuilt or rebuilt & set(registry.get(name).depends_on):
            rebuilt.add(name)
            continue
        run = s.scalars(
            select(StageRun)
            .where(
                StageRun.movie_id == movie_id,
                StageRun.stage == name,
                StageRun.status.in_(("done", "skipped")),
                StageRun.config_hash != "",
                StageRun.job_id != job.id,
            )
            .order_by(StageRun.finished_at.desc().nulls_last(), StageRun.id.desc())
            .limit(1)
        ).first()
        if run is None:
            rebuilt.add(name)
        else:
            out[name] = (run.id, run.config_hash)
    return out


def _free_memory() -> None:
    import sys

    if "torch" in sys.modules:
        from amm.ml.device import free_device_memory

        free_device_memory()
    if "mlx.core" in sys.modules:
        sys.modules["mlx.core"].clear_cache()


def _outputs_ok(stage: Stage, ctx: StageContext, outputs: dict[str, Any]) -> bool:
    try:
        return stage.outputs_ok(ctx, outputs)
    except Exception:  # unreadable/garbled outputs → just re-run
        log.exception("outputs_ok failed for %s", stage.name)
        return False


def _movie_info(movie: Movie, profile: str) -> MovieInfo:
    return MovieInfo(
        id=movie.id,
        title=movie.title,
        source_path=Path(movie.source_path),
        file_hash=movie.file_hash,
        duration_s=movie.duration_s,
        languages=tuple(movie.languages or ()),
        profile=profile,
    )


def _fmt_s(s: float) -> str:
    if s < 60:
        return f"{s:.1f}s"
    m, sec = divmod(int(s), 60)
    return f"{m}m{sec:02d}s" if m < 60 else f"{m // 60}h{m % 60:02d}m"
