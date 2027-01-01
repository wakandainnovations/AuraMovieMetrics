"""`amm worker`: poll the queue, run one job at a time, resume orphaned jobs.

Run several workers for parallelism (each takes its own job); gpu-heavy stages still serialize
through the GPU slot. Ctrl-C / SIGTERM stops the current stage, re-queues the job (it resumes on the
next worker), and exits. A second Ctrl-C exits immediately. When the code on disk changes, the
worker restarts itself before its next job (see `reload.py`).
"""

from __future__ import annotations

import logging
import signal
import threading
from types import FrameType

from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job, fail_job, requeue_orphans, worker_identity
from amm.pipeline.registry import Registry
from amm.pipeline.reload import CodeWatch, restart
from amm.pipeline.runner import JobRunner

log = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        sf: sessionmaker[Session],
        settings: Settings,
        registry: Registry,
        pconfig: PipelineConfig,
        worker_id: str | None = None,
    ) -> None:
        self.sf = sf
        self.settings = settings
        self.registry = registry
        self.pconfig = pconfig
        self.worker_id = worker_id or worker_identity()
        self.shutdown = threading.Event()
        self.runner = JobRunner(sf, settings, registry, pconfig, self.worker_id, self.shutdown)

    def run_once(self) -> int | None:
        """Recover orphans, then claim and run at most one job. Returns the job id run."""
        recovered = requeue_orphans(
            self.sf, self.pconfig.settings.stale_after_s, self.pconfig.settings.max_crashes
        )
        if recovered:
            log.warning("re-queued orphaned job(s) %s; resuming", recovered)
        job_id = claim_next_job(self.sf, self.worker_id)
        if job_id is None:
            return None
        log.info("worker %s: running job %s", self.worker_id, job_id)
        try:
            status = self._run(job_id)
        except Exception as exc:  # outside any stage: settings, a taxonomy file, the plan
            fail_job(self.sf, job_id, self.worker_id, f"could not run: {type(exc).__name__}: {exc}")
            raise
        log.info("worker %s: job %s → %s", self.worker_id, job_id, status)
        return job_id

    def _run(self, job_id: int) -> str:
        """Movie jobs go to the stage runner; system jobs (no movie, e.g. the P23 persona
        rebuild) to their own handler."""
        from amm.db.models import Job, Movie
        from amm.services import personas

        with self.sf() as s:
            job = s.get(Job, job_id)
            kind = job.kind if job else None
            movie = s.get(Movie, job.movie_id) if job and job.movie_id else None
            is_film = movie is not None and movie.kind == "film"
        if kind == personas.JOB_KIND:
            return personas.run_job(
                self.sf, job_id, self.worker_id, heartbeat_s=self.pconfig.settings.heartbeat_s
            )
        status = self.runner.run_job(job_id)
        if status == "done" and is_film:  # a film with a Whistle teaches the next rating
            from amm.services.watched_learning import learn_safely

            learn_safely(self.sf)
        return status

    def run_forever(self, *, once: bool = False) -> None:
        log.info(
            "worker %s ready (%d stages: %s)",
            self.worker_id,
            len(self.registry),
            ", ".join(self.registry.names),
        )
        code = None if once else CodeWatch()
        while not self.shutdown.is_set():
            if code is not None and code.changed():
                if code.ready() and not self.shutdown.is_set():
                    log.info("worker %s: the code changed; restarting", self.worker_id)
                    restart()
                self.shutdown.wait(self.pconfig.settings.poll_s)
                continue
            try:
                ran = self.run_once()
            except Exception:
                log.exception("worker loop error; backing off")
                ran = None
            if once:
                return
            if ran is None:
                self.shutdown.wait(self.pconfig.settings.poll_s)
        log.info("worker %s stopped", self.worker_id)

    def install_signal_handlers(self) -> None:
        def handler(signum: int, _frame: FrameType | None) -> None:
            if self.shutdown.is_set():
                log.warning("second signal: exiting now")
                raise SystemExit(130)
            log.warning("signal %s: finishing up (the current job is re-queued)", signum)
            self.shutdown.set()

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)
