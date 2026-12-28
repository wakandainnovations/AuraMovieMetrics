"""P28: overlap lanes, crash limits, out-of-memory and disk-full handling, kept upstream runs."""

from __future__ import annotations

import errno
import socket
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Job, JobEvent, Movie
from amm.pipeline import failures
from amm.pipeline.failures import DiskFullError, is_disk_full, is_oom
from amm.pipeline.lanes import Lanes
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job, create_job, requeue_orphans
from amm.pipeline.registry import Registry
from amm.pipeline.runner import JobRunner
from amm.pipeline.stage import Stage, StageContext
from amm.services import movies as svc
from tests.test_orchestrator import (
    FakePipelineConfig,
    Knobs,
    StageA,
    _dead_pid,
    add_movie,
    job,
    make_registry,
    queue,
    run_next,
    stage_rows,
)


@pytest.fixture(autouse=True)
def _reset() -> None:
    Knobs.reset()


@pytest.fixture
def pc(fast_pconfig: PipelineConfig) -> FakePipelineConfig:
    return FakePipelineConfig(fast_pconfig)


# -- lanes (no database) ------------------------------------------------------------------------
def _reg(*spec: tuple[str, tuple[str, ...], bool]) -> Registry:
    r = Registry()
    for name, deps, side in spec:
        attrs = {"name": name, "version": "1", "depends_on": deps, "overlap": side}
        r.register(type(name, (StageA,), attrs))
    return r


def test_overlap_stage_runs_beside_the_main_lane_and_models_stay_on_the_caller() -> None:
    r = _reg(("in", (), False), ("enc", ("in",), True), ("m1", ("in",), False),
             ("m2", ("m1",), False), ("end", ("enc", "m2"), False))  # fmt: skip
    threads: dict[str, str] = {}
    both = threading.Barrier(2, timeout=5)

    def run(n: str) -> str:
        threads[n] = threading.current_thread().name
        if n in ("enc", "m1"):
            both.wait()  # passes only if the two really run at the same time
        return "ok"

    assert Lanes(r, r.names, run, 2).run() == "ok"
    me = threading.current_thread().name
    assert threads["enc"].startswith("lane-")
    assert {threads[n] for n in ("in", "m1", "m2", "end")} == {me}


def test_no_helpers_means_plan_order() -> None:
    r = _reg(("in", (), False), ("enc", ("in",), True), ("m1", ("in",), False))
    seen: list[str] = []
    assert Lanes(r, r.names, lambda n: seen.append(n) or "ok", 0).run() == "ok"  # type: ignore[func-returns-value]
    assert seen == r.names


def test_failure_in_a_helper_starts_nothing_new_and_lets_the_main_stage_finish() -> None:
    r = _reg(("in", (), False), ("bad", ("in",), True), ("m1", ("in",), False),
             ("m2", ("m1",), False))  # fmt: skip
    failed = threading.Event()
    seen: list[str] = []

    def run(n: str) -> str:
        seen.append(n)
        if n == "bad":
            failed.set()
            return "failed"
        if n == "m1":
            assert failed.wait(5)
            time.sleep(0.05)
        return "ok"

    assert Lanes(r, r.names, run, 1).run() == "failed"
    assert "m1" in seen and "m2" not in seen


def test_helper_waits_for_memory_only_while_something_else_runs() -> None:
    r = _reg(("in", (), False), ("enc", ("in",), True), ("m1", ("in",), False))
    order: list[str] = []

    def run(n: str) -> str:
        if n == "m1":
            time.sleep(0.15)
        order.append(n)
        return "ok"

    lanes = Lanes(r, r.names, run, 1, min_free_gb=4, free_gb=lambda: 1.0, poll_s=0.01)
    assert lanes.run() == "ok"
    assert set(order) == {"in", "m1", "enc"}  # low memory delays it, never deadlocks


def test_an_exception_in_a_helper_reaches_the_caller() -> None:
    r = _reg(("in", (), False), ("enc", ("in",), True))

    def run(n: str) -> str:
        if n == "enc":
            raise RuntimeError("bug in the runner")
        return "ok"

    with pytest.raises(RuntimeError, match="bug in the runner"):
        Lanes(r, r.names, run, 1).run()


def test_real_overlap_stages_load_no_gpu_model() -> None:
    from amm.pipeline import default_registry

    reg = default_registry()
    side = {n for n in reg.names if reg.get(n).overlap}
    assert {"proxy", "credits_ocr", "scene_understanding"} <= side
    assert all(reg.get(n).resource != "gpu-heavy" for n in side)


# -- failure kinds --------------------------------------------------------------------------------
def test_oom_and_disk_errors_are_recognised_through_causes() -> None:
    try:
        try:
            raise RuntimeError("MPS backend out of memory (MPS allocated: 9.0 GB)")
        except RuntimeError as inner:
            raise ValueError("stage failed") from inner
    except ValueError as exc:
        assert is_oom(exc) and not is_disk_full(exc)
    assert is_oom(MemoryError())
    assert is_disk_full(OSError(errno.ENOSPC, "No space left on device"))
    assert is_disk_full(RuntimeError("ffmpeg failed: x.mp4: No space left on device"))
    assert not is_oom(RuntimeError("shape mismatch"))


class StageHungry(Stage):
    """Runs out of memory until its batch is small enough."""

    name = "hungry"
    version = "1"
    depends_on = ("a",)
    seen: ClassVar[list[int]] = []

    def run(self, ctx: StageContext) -> dict[str, Any]:
        n = ctx.batch(32)
        self.seen.append(n)
        if n > 8:
            raise RuntimeError("MPS backend out of memory")
        return {"files": []}


@pytest.mark.db
def test_out_of_memory_retries_with_smaller_batches(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    StageHungry.seen.clear()
    reg = make_registry(StageHungry)
    jid = queue(sf, add_movie(sf), reg)
    assert run_next(sf, pipe_settings, reg, pc)[1] == "done"
    assert StageHungry.seen == [32, 16, 8]
    with sf() as s:
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == jid))]
    assert any("ran out of memory" in m for m in msgs)


@pytest.mark.db
def test_disk_full_fails_once_with_advice_and_resumes_after(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    pc: FakePipelineConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    jid = queue(sf, mid, reg)
    monkeypatch.setattr(failures, "free_gb", lambda _p: 0.5)
    assert run_next(sf, pipe_settings, reg, pc)[1] == "failed"
    row = stage_rows(sf, jid)["a"]
    assert row.attempts == 1 and "0.5 GB free" in (row.error or "")
    assert Knobs.calls == []  # it never started

    monkeypatch.undo()
    with sf.begin() as s:
        j = s.get(Job, jid)
        assert j is not None
        svc.retry_job(s, reg, j)
    assert run_next(sf, pipe_settings, reg, pc)[1] == "done"


def test_disk_error_from_a_stage_becomes_advice(tmp_path: Path) -> None:
    e = DiskFullError.from_error(tmp_path, OSError(errno.ENOSPC, "No space left on device"))
    assert "Free some space" in str(e)


def test_submit_checks_room_for_the_whole_film(
    settings: Settings, fast_pconfig: PipelineConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "free_gb", lambda _p: 6.0)
    svc.check_room(settings, fast_pconfig, "standard", 600)
    with pytest.raises(svc.SubmitError, match="Not enough disk space") as err:
        svc.check_room(settings, fast_pconfig, "deep", 4 * 3600)
    assert err.value.field == "disk"


# -- crashing workers -----------------------------------------------------------------------------
@pytest.mark.db
def test_a_stage_that_keeps_killing_the_worker_fails_the_job(
    sf: sessionmaker[Session], pipe_settings: Settings, pc: FakePipelineConfig
) -> None:
    reg = make_registry()
    jid = queue(sf, add_movie(sf), reg)
    for i in range(3):
        dead = f"{socket.gethostname()}:{_dead_pid()}"
        assert claim_next_job(sf, dead) == jid
        Knobs.fail_times["crash_b"] = 1
        _drop_b_checkpoint(pipe_settings, sf, jid)
        with pytest.raises(SystemExit):
            JobRunner(sf, pipe_settings, reg, pc, dead).run_job(jid)
        assert requeue_orphans(sf, 30, max_crashes=3) == ([jid] if i < 2 else [])
    j = job(sf, jid)
    assert j.status == "failed" and "the worker died 3 times" in (j.error or "")
    assert stage_rows(sf, jid)["b"].status == "failed"
    assert claim_next_job(sf, "test-host:1") is None


def _drop_b_checkpoint(settings: Settings, sf: sessionmaker[Session], jid: int) -> None:
    """b crashes at step 1; drop its checkpoint so it gets there again each time."""
    mid = job(sf, jid).movie_id
    f = settings.amm_data_dir / str(mid) / ".checkpoints" / "b.json"
    f.unlink(missing_ok=True)


# -- reruns keep finished upstream work ---------------------------------------------------------
@pytest.mark.db
def test_rerun_keeps_stale_upstream_unless_asked(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> None:
    reg = make_registry()
    mid = add_movie(sf)
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, FakePipelineConfig(fast_pconfig))
    Knobs.calls.clear()

    changed = FakePipelineConfig(fast_pconfig, {"a": {"scale": 7}})  # a and b are stale now

    def rerun(refresh: bool) -> int:
        from amm.db.models import Movie

        with sf.begin() as s:
            m = s.get(Movie, mid)
            assert m is not None
            return svc.rerun_stage(s, reg, m, "c", refresh_upstream=refresh).id

    kept = rerun(False)
    assert run_next(sf, pipe_settings, reg, changed)[1] == "done"
    assert Knobs.calls == ["c"]
    rows = stage_rows(sf, kept)
    assert rows["a"].status == rows["b"].status == "skipped"
    assert "kept from an earlier run" in (rows["a"].message or "")

    # c stands on old inputs, so a full analysis under the new settings redoes all three
    Knobs.calls.clear()
    queue(sf, mid, reg)
    run_next(sf, pipe_settings, reg, changed)
    assert Knobs.calls == ["a", "b", "c"]

    Knobs.calls.clear()
    rerun(True)
    run_next(sf, pipe_settings, reg, changed)
    assert Knobs.calls == ["c"]  # nothing upstream is stale any more


@pytest.mark.db
def test_create_job_default_does_not_keep_upstream(sf: sessionmaker[Session]) -> None:
    from amm.db.models import Movie

    mid = add_movie(sf)
    with sf.begin() as s:
        m = s.get(Movie, mid)
        assert m is not None
        assert "keep_upstream" not in create_job(s, m, kind="analyze", stages=["a"]).params


def test_eta_counts_overlapping_stages_once() -> None:
    from amm.pipeline import default_registry
    from amm.pipeline.lanes import makespan

    reg = default_registry()
    left = {"proxy": 100.0, "audio_separation": 300.0, "waveform": 20.0}
    done = {"ingest", "audio"}
    assert makespan(reg, left, done, 0) == 420.0
    assert makespan(reg, left, done, 2) == 300.0  # proxy and waveform fit beside separation
    # faces waits for the proxy, which starts at once on a helper
    assert makespan(reg, {"proxy": 100.0, "faces": 50.0}, done, 2) == 150.0
    assert makespan(reg, {}, done, 2) == 0.0


def test_a_job_that_cannot_start_fails_instead_of_hanging(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig,
    clips: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    from amm.pipeline import default_registry
    from amm.pipeline.worker import Worker
    from amm.services import movies as movies_svc
    from tests.conftest import INGEST_STAGES

    reg = default_registry().subset(INGEST_STAGES)
    with sf.begin() as s:
        sub = movies_svc.submit_movie(
            s, pipe_settings, reg, fast_pconfig, source_path=str(clips / "bars.mkv"), profile="fast"
        )
        mid, jid = sub.movie.id, sub.job.id
    w = Worker(sf, pipe_settings, reg, fast_pconfig, "test-host:1")

    def broken(*_: object, **__: object) -> dict[str, str]:
        raise ValueError("scenes.yaml: bad value")

    monkeypatch.setattr(fast_pconfig, "fingerprints", broken)
    with pytest.raises(ValueError, match="bad value"):
        w.run_once()
    with sf() as s:
        job, movie = s.get(Job, jid), s.get(Movie, mid)
        assert job is not None and movie is not None
        assert (job.status, movie.status) == ("failed", "failed")
        assert "scenes.yaml: bad value" in (job.error or "")


def test_low_memory_is_reported_once_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from amm.pipeline import runner

    free = SimpleNamespace(available=0.5 * 1024**3)
    monkeypatch.setattr("psutil.virtual_memory", lambda: free)
    told: list[float] = []
    with runner.PeakMemory(0.01, low_gb=1.5, low_after_s=0.03, on_low=told.append) as mem:
        time.sleep(0.3)
    assert told == [0.5]
    assert mem.low_s >= 0.03
    free.available = 8 * 1024**3
    with runner.PeakMemory(0.01, low_gb=1.5, low_after_s=0.03, on_low=told.append) as mem:
        time.sleep(0.1)
    assert (len(told), mem.low_s) == (1, 0.0)
