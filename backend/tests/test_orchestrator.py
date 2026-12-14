"""Orchestrator semantics on fake stages: run, skip, version bump, config change, missing outputs,
retry/backoff, non-retryable failure, cancel, crash + resume from checkpoint, graceful shutdown,
stale heartbeat, SKIP LOCKED claims, one job per movie, the single GPU slot, rerun (+downstream)."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Job, JobEvent, Movie, StageRun
from amm.pipeline import NonRetryableError, Registry, Stage, StageConfig, StageContext
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import (
    claim_next_job,
    create_job,
    now,
    request_cancel,
    requeue_orphans,
)
from amm.pipeline.runner import JobRunner
from amm.pipeline.worker import Worker
from amm.services import movies as svc

pytestmark = pytest.mark.db


# ---------------------------------------------------------------------------------------------
# Fake stages. Behaviour is steered through a class-level dict so tests can flip it.
# ---------------------------------------------------------------------------------------------
class Knobs:
    calls: ClassVar[list[str]] = []
    fail_times: ClassVar[dict[str, int]] = {}
    block: ClassVar[dict[str, threading.Event]] = {}
    entered: ClassVar[dict[str, threading.Event]] = {}
    gpu_active: ClassVar[list[int]] = [0]
    gpu_max: ClassVar[list[int]] = [0]
    lock = threading.Lock()

    @classmethod
    def reset(cls) -> None:
        cls.calls.clear()
        cls.fail_times.clear()
        cls.block.clear()
        cls.entered.clear()
        cls.gpu_active[0] = cls.gpu_max[0] = 0


class AConfig(StageConfig):
    scale: int = 1


def _write(ctx: StageContext, name: str, payload: str) -> str:
    rel = f"{name}.txt"
    with ctx.atomic(rel) as tmp:
        tmp.write_text(payload)
    return rel


class StageA(Stage):
    name = "a"
    version = "1"
    config_model = AConfig
    resource = "io"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        Knobs.calls.append(self.name)
        ctx.progress(0.5, "halfway")
        ctx.log("hello from a")
        return {"files": [_write(ctx, "a", f"a{ctx.config.scale}")], "value": ctx.config.scale}


class StageB(Stage):
    """Three checkpointed steps; can be made to fail N times, block, or 'crash'."""

    name = "b"
    version = "1"
    depends_on = ("a",)
    resource = "cpu"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        Knobs.calls.append(self.name)
        state = ctx.checkpoint()
        steps = list(state.get("steps", []))
        if self.name in Knobs.entered:
            Knobs.entered[self.name].set()
        for i in range(3):
            if i in steps:
                continue
            ctx.check_cancelled()
            gate = Knobs.block.get(self.name)
            if gate is not None and i == 1:
                while not gate.wait(0.02):
                    ctx.check_cancelled()
            if Knobs.fail_times.get(self.name, 0) > 0:
                Knobs.fail_times[self.name] -= 1
                raise RuntimeError("flaky failure")
            if Knobs.fail_times.get("crash_b") and i == 1:
                Knobs.fail_times["crash_b"] = 0
                raise SystemExit("simulated worker crash")
            steps.append(i)
            ctx.save_checkpoint({"steps": steps})
            ctx.progress((i + 1) / 3)
        up = ctx.upstream["a"]["value"]
        return {"files": [_write(ctx, "b", f"b-{up}")], "steps_resumed": state.get("steps", [])}


class StageC(Stage):
    name = "c"
    version = "1"
    depends_on = ("b",)
    resource = "cpu"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        Knobs.calls.append(self.name)
        return {"files": [_write(ctx, "c", "c")]}


class StageG(Stage):
    """A gpu-heavy stage that records how many run at once."""

    name = "g"
    version = "1"
    depends_on = ("a",)
    resource = "gpu-heavy"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        Knobs.calls.append(self.name)
        with Knobs.lock:
            Knobs.gpu_active[0] += 1
            Knobs.gpu_max[0] = max(Knobs.gpu_max[0], Knobs.gpu_active[0])
        time.sleep(0.4)
        with Knobs.lock:
            Knobs.gpu_active[0] -= 1
        return {"files": []}


class StageBad(Stage):
    name = "bad"
    version = "1"
    depends_on = ("a",)

    def run(self, ctx: StageContext) -> dict[str, Any]:
        Knobs.calls.append(self.name)
        raise NonRetryableError("input is unusable")


def make_registry(*extra: type[Stage], b: type[Stage] = StageB) -> Registry:
    r = Registry()
    stages: list[type[Stage]] = [StageA, b, StageC, *extra]
    for cls in stages:
        r.register(cls)
    return r


@pytest.fixture(autouse=True)
def _reset() -> None:
    Knobs.reset()


class FakePipelineConfig(PipelineConfig):
    """Real pipeline settings, but stage configs for the fake stages."""

    def __init__(self, base: PipelineConfig, overrides: dict[str, dict[str, Any]] | None = None):
        super().__init__(base.data)
        self.overrides = overrides or {}

    def raw_stage_config(self, stage: str, profile: str) -> dict[str, Any]:
        return dict(self.overrides.get(stage, {}))


@pytest.fixture
def pc(fast_pconfig: PipelineConfig) -> FakePipelineConfig:
    return FakePipelineConfig(fast_pconfig)


def add_movie(sf: sessionmaker[Session], title: str = "Film", tmp: Path | None = None) -> int:
    with sf.begin() as s:
        m = Movie(title=title, source_path=str(tmp or "/nonexistent/source.mkv"), codec_info={})
        s.add(m)
        s.flush()
        return m.id


def queue(
    sf: sessionmaker[Session],
    movie_id: int,
    reg: Registry,
    *,
    stages: list[str] | None = None,
    force: list[str] | None = None,
    kind: str = "analyze",
) -> int:
    with sf.begin() as s:
        m = s.get(Movie, movie_id)
        assert m is not None
        return create_job(s, m, kind=kind, stages=stages or reg.names, force=force).id


def run_next(
    sf: sessionmaker[Session],
    settings: Settings,
    reg: Registry,
    pc: PipelineConfig,
    worker_id: str = "test-host:1",
) -> tuple[int, str]:
    job_id = claim_next_job(sf, worker_id)
    assert job_id is not None, "nothing to claim"
    return job_id, JobRunner(sf, settings, reg, pc, worker_id).run_job(job_id)


def stage_rows(sf: sessionmaker[Session], job_id: int) -> dict[str, StageRun]:
    with sf() as s:
        return {r.stage: r for r in s.scalars(select(StageRun).where(StageRun.job_id == job_id))}


def job(sf: sessionmaker[Session], job_id: int) -> Job:
    with sf() as s:
        j = s.get(Job, job_id)
        assert j is not None
        return j


def movie(sf: sessionmaker[Session], movie_id: int) -> Movie:
    with sf() as s:
        m = s.get(Movie, movie_id)
        assert m is not None
        return m


# ---------------------------------------------------------------------------------------------
def test_full_run_records_outputs_metrics_and_events(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    _, status = run_next(sf, pipe_settings, reg, pc)

    assert status == "done"
    assert Knobs.calls == ["a", "b", "c"]
    rows = stage_rows(sf, jid)
    assert {r.status for r in rows.values()} == {"done"}
    for r in rows.values():
        assert r.metrics["runtime_s"] >= 0
        assert r.metrics["peak_rss_mb"] > 10  # the worker process itself is tens of MB
        assert r.stage_version == "1" and len(r.config_hash) == 64
    assert rows["b"].outputs["files"] == ["b.txt"]
    assert (pipe_settings.amm_data_dir / str(mid) / "b.txt").read_text() == "b-1"
    j = job(sf, jid)
    assert j.progress == 1.0 and j.finished_at is not None
    assert movie(sf, mid).status == "analyzed"
    with sf() as s:
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == jid))]
    assert "hello from a" in msgs and any("Job complete" in m for m in msgs)


def test_second_run_skips_unchanged_stages(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, pc)
    Knobs.calls.clear()

    jid = queue(sf, mid, reg)
    _, status = run_next(sf, pipe_settings, reg, pc)
    assert status == "done"
    assert Knobs.calls == []
    rows = stage_rows(sf, jid)
    assert {r.status for r in rows.values()} == {"skipped"}
    assert rows["b"].outputs["files"] == ["b.txt"]  # outputs carried over
    assert rows["b"].metrics["skipped_from_run"]


def test_version_bump_reruns_stage_and_downstream_only(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    mid = add_movie(sf)
    reg1 = make_registry()
    queue(sf, mid, reg1)
    run_next(sf, pipe_settings, reg1, pc)
    Knobs.calls.clear()

    class StageB2(StageB):
        version = "2"

    reg2 = make_registry(b=StageB2)
    jid = queue(sf, mid, reg2)
    run_next(sf, pipe_settings, reg2, pc)
    assert Knobs.calls == ["b", "c"]  # a is unchanged; c's inputs changed with b
    rows = stage_rows(sf, jid)
    assert rows["a"].status == "skipped"
    assert rows["b"].status == rows["c"].status == "done"
    assert rows["b"].stage_version == "2"


def test_config_change_reruns_and_cascades(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, FakePipelineConfig(fast_pconfig))
    Knobs.calls.clear()

    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, FakePipelineConfig(fast_pconfig, {"a": {"scale": 7}}))
    assert Knobs.calls == ["a", "b", "c"]
    assert (pipe_settings.amm_data_dir / str(mid) / "b.txt").read_text() == "b-7"


def test_missing_outputs_force_a_rerun(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, pc)
    (pipe_settings.amm_data_dir / str(mid) / "c.txt").unlink()
    Knobs.calls.clear()

    jid = queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, pc)
    assert Knobs.calls == ["c"]
    assert stage_rows(sf, jid)["c"].status == "done"


def test_retry_with_backoff_then_success(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    Knobs.fail_times["b"] = 2  # max_attempts is 3
    _, status = run_next(sf, pipe_settings, reg, pc)
    assert status == "done"
    b = stage_rows(sf, jid)["b"]
    assert b.attempts == 3 and b.error is None
    with sf() as s:
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == jid))]
    assert sum("retrying in" in m for m in msgs) == 2


def test_retries_exhausted_fails_job(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    Knobs.fail_times["b"] = 99
    _, status = run_next(sf, pipe_settings, reg, pc)
    assert status == "failed"
    rows = stage_rows(sf, jid)
    assert rows["b"].status == "failed" and rows["b"].attempts == 3
    assert "flaky failure" in (rows["b"].error or "")
    assert rows["c"].status == "pending"
    assert job(sf, jid).error and movie(sf, mid).status == "failed"


def test_non_retryable_error_fails_immediately(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry(StageBad)
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    _, status = run_next(sf, pipe_settings, reg, pc)
    assert status == "failed"
    assert stage_rows(sf, jid)["bad"].attempts == 1
    assert Knobs.calls.count("bad") == 1


def test_cancel_running_job(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    Knobs.block["b"] = threading.Event()  # never released
    Knobs.entered["b"] = threading.Event()
    result: dict[str, str] = {}
    t = threading.Thread(
        target=lambda: result.setdefault("s", run_next(sf, pipe_settings, reg, pc)[1])
    )
    t.start()
    assert Knobs.entered["b"].wait(5)
    with sf.begin() as s:
        j = s.get(Job, jid)
        assert j is not None
        request_cancel(s, j)
    t.join(10)
    assert result["s"] == "cancelled"
    rows = stage_rows(sf, jid)
    assert rows["a"].status == "done"
    assert rows["b"].status == "cancelled" and rows["c"].status == "cancelled"
    assert movie(sf, mid).status == "new"  # never fully analyzed


def test_cancel_queued_job_is_immediate(sf: sessionmaker[Session]) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    with sf.begin() as s:
        j = s.get(Job, jid)
        assert j is not None
        request_cancel(s, j)
    assert job(sf, jid).status == "cancelled"
    assert claim_next_job(sf, "test-host:1") is None


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_crashed_worker_job_resumes_from_checkpoint(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    """A worker that dies mid-stage leaves the job 'running'; the next worker sees the dead pid,
    re-queues it and resumes: finished stages are kept and b continues from its checkpoint."""
    import socket

    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    dead = f"{socket.gethostname()}:{_dead_pid()}"
    Knobs.fail_times["crash_b"] = 1
    claimed = claim_next_job(sf, dead)
    assert claimed == jid
    with pytest.raises(SystemExit):
        JobRunner(sf, pipe_settings, reg, pc, dead).run_job(jid)
    assert job(sf, jid).status == "running"  # as a killed process would leave it
    assert stage_rows(sf, jid)["b"].status == "running"
    # what atomic_output leaves when its writer is SIGKILLed mid-write
    stale = pipe_settings.amm_data_dir.resolve() / str(mid) / "sub" / ".big.x1y2.partial.mp4"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"half")

    Knobs.calls.clear()
    w = Worker(sf, pipe_settings, reg, pc, worker_id="test-host:2")
    assert w.run_once() == jid
    assert job(sf, jid).status == "done" and job(sf, jid).attempts == 2
    rows = stage_rows(sf, jid)
    assert Knobs.calls == ["b", "c"]  # a was not re-run
    assert rows["b"].outputs["steps_resumed"] == [0]  # step 0 came from the checkpoint
    with sf() as s:
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == jid))]
    assert any("worker process exited" in m for m in msgs)
    assert any("Resumed" in m for m in msgs)
    assert not stale.exists()
    assert any("stale partial" in m for m in msgs)


def test_stale_heartbeat_is_requeued(sf: sessionmaker[Session]) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    claim_next_job(sf, "other-host:42")
    with sf.begin() as s:
        s.execute(update(Job).values(heartbeat_at=now() - timedelta(minutes=5)))
    assert requeue_orphans(sf, stale_after_s=30) == [jid]
    assert job(sf, jid).status == "queued"
    # a fresh heartbeat is left alone
    claim_next_job(sf, "other-host:42")
    assert requeue_orphans(sf, stale_after_s=30) == []


def test_graceful_shutdown_requeues_and_resumes(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    Knobs.block["b"] = threading.Event()
    Knobs.entered["b"] = threading.Event()
    w1 = Worker(sf, pipe_settings, reg, pc, worker_id="test-host:1")
    t = threading.Thread(target=w1.run_once)
    t.start()
    assert Knobs.entered["b"].wait(5)
    w1.shutdown.set()  # what SIGINT/SIGTERM does
    t.join(10)
    assert job(sf, jid).status == "queued"
    assert stage_rows(sf, jid)["b"].status == "pending"

    Knobs.block.clear()
    Knobs.calls.clear()
    Worker(sf, pipe_settings, reg, pc, worker_id="test-host:2").run_once()
    assert job(sf, jid).status == "done"
    assert Knobs.calls == ["b", "c"]


def test_skip_locked_claims_each_job_once(sf: sessionmaker[Session]) -> None:
    reg = make_registry()
    ids = {queue(sf, add_movie(sf, f"m{i}"), reg) for i in range(6)}
    got: list[int | None] = []
    lock = threading.Lock()

    def claim(i: int) -> None:
        while True:
            jid = claim_next_job(sf, f"test-host:{100 + i}")
            if jid is None:
                return
            with lock:
                got.append(jid)

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(x for x in got if x) == sorted(ids)


def test_one_running_job_per_movie(sf: sessionmaker[Session]) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    first = queue(sf, mid, reg)
    second = queue(sf, mid, reg)
    other = queue(sf, add_movie(sf, "other"), reg)
    assert claim_next_job(sf, "test-host:1") == first
    assert claim_next_job(sf, "test-host:2") == other  # second waits for first
    assert claim_next_job(sf, "test-host:3") is None
    assert job(sf, second).status == "queued"


def test_at_most_one_gpu_heavy_stage(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = Registry()
    reg.register(StageA)
    reg.register(StageG)
    jobs = [queue(sf, add_movie(sf, f"g{i}"), reg) for i in range(2)]
    threads = [
        threading.Thread(target=run_next, args=(sf, pipe_settings, reg, pc, f"test-host:{i}"))
        for i in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert Knobs.calls.count("g") == 2
    assert Knobs.gpu_max[0] == 1
    assert all(job(sf, j).status == "done" for j in jobs)
    with sf() as s:
        waits = s.scalars(select(JobEvent).where(JobEvent.message.like("%waiting for the GPU%")))
        assert len(list(waits)) == 1


def test_rerun_stage_with_and_without_downstream(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, pc)

    for downstream, expected in ((False, ["b"]), (True, ["b", "c"])):
        Knobs.calls.clear()
        with sf.begin() as s:
            m = s.get(Movie, mid)
            assert m is not None
            jid = svc.rerun_stage(s, reg, m, "b", downstream=downstream).id
        assert job(sf, jid).kind == "rerun_stage"
        assert job(sf, jid).params["stages"] == ["a", "b", "c"] if downstream else ["a", "b"]
        run_next(sf, pipe_settings, reg, pc)
        assert Knobs.calls == expected
        rows = stage_rows(sf, jid)
        assert rows["a"].status == "skipped" and rows["b"].status == "done"
        assert rows["b"].attempts == 1


def test_rerun_refused_while_a_job_is_active(sf: sessionmaker[Session]) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    with sf.begin() as s, pytest.raises(svc.ConflictError):
        m = s.get(Movie, mid)
        assert m is not None
        svc.rerun_stage(s, reg, m, "b")


def test_retry_failed_job_resumes(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    Knobs.fail_times["b"] = 99
    run_next(sf, pipe_settings, reg, pc)
    Knobs.fail_times.clear()
    Knobs.calls.clear()
    with sf.begin() as s:
        j = s.get(Job, jid)
        assert j is not None
        new_id = svc.retry_job(s, reg, j).id
    run_next(sf, pipe_settings, reg, pc)
    assert job(sf, new_id).status == "done"
    assert Knobs.calls == ["b", "c"]
