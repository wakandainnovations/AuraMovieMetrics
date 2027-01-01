"""A worker never starts a job on code that changed since it started: it restarts first."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from amm.pipeline import reload, worker
from amm.pipeline.reload import CodeWatch
from amm.pipeline.worker import Worker


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "rules.yaml").write_text("x: 1\n")
    return tmp_path


def test_changes_are_seen(pkg: Path) -> None:
    watch = CodeWatch(pkg)
    (pkg / "a.pyc").write_bytes(b"cache")
    assert not watch.changed()
    (pkg / "rules.yaml").write_text("x: 10\n")
    assert watch.changed()


def test_new_file_is_a_change(pkg: Path) -> None:
    watch = CodeWatch(pkg)
    (pkg / "b.py").write_text("")
    assert watch.changed()


def test_broken_code_waits_for_the_next_edit(pkg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = CodeWatch(pkg)
    checks: list[int] = []
    error: list[str | None] = ["SyntaxError: invalid syntax"]

    def load_error() -> str | None:
        checks.append(1)
        return error[0]

    monkeypatch.setattr(reload, "load_error", load_error)
    (pkg / "a.py").write_text("x = \n")
    assert not watch.ready() and not watch.ready()
    assert len(checks) == 1
    error[0] = None
    (pkg / "a.py").write_text("x = 1234\n")
    assert watch.ready()


def test_code_still_being_written_is_not_ready(pkg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = CodeWatch(pkg)
    monkeypatch.setattr(reload, "load_error", lambda: (pkg / "late.py").write_text("") and None)
    assert not watch.ready()


def test_the_real_code_loads() -> None:
    assert reload.load_error() is None


def test_restart_keeps_the_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr("os.execv", lambda exe, argv: calls.append((exe, argv)))
    monkeypatch.setattr(sys, "orig_argv", ["python", "/venv/bin/amm", "worker"])
    reload.restart()
    assert calls == [(sys.executable, [sys.executable, "/venv/bin/amm", "worker"])]


def test_worker_restarts_before_taking_a_job(monkeypatch: pytest.MonkeyPatch) -> None:
    pconfig = SimpleNamespace(settings=SimpleNamespace(poll_s=0))
    w = Worker(cast(Any, None), cast(Any, None), cast(Any, {}), cast(Any, pconfig), "test-host:1")
    events: list[str] = []

    class Registry(list[str]):
        names: tuple[str, ...] = ()

    w.registry = cast(Any, Registry())

    def restart() -> None:
        events.append("restart")
        w.shutdown.set()

    monkeypatch.setattr(
        worker, "CodeWatch", lambda: SimpleNamespace(changed=lambda: True, ready=lambda: True)
    )
    monkeypatch.setattr(worker, "restart", restart)
    monkeypatch.setattr(w, "run_once", lambda: events.append("job"))
    w.run_forever()
    assert events == ["restart"]
