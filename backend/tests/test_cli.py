from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

import amm.core.db as db_mod
import amm.core.system as system_mod
from amm import cli
from amm.core.config import Settings
from amm.db.models import Job, Movie
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.worker import Worker
from tests.test_health import DB_OK

runner = CliRunner()


def test_doctor_reports_missing_ffmpeg(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr("amm.core.system.shutil.which", lambda _t: None)
    monkeypatch.setattr(db_mod, "db_status", lambda _s: DB_OK)
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 1
    assert "brew install ffmpeg" in result.output
    assert "pgvector" in result.output and "fallback" in result.output
    assert "HF_TOKEN" in result.output
    assert "sk-ant-test" not in result.output


def test_doctor_passes(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(
        system_mod, "ffmpeg_status", lambda: {"ok": True, "ffmpeg": {"version": "7", "path": "/f"}}
    )
    monkeypatch.setattr(db_mod, "db_status", lambda _s: DB_OK)
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "All required checks passed" in result.output


@pytest.fixture
def cli_db(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> sessionmaker[Session]:
    """Point the CLI's global session factory, settings and pipeline config at the test schema."""

    @contextmanager
    def scope() -> Iterator[Session]:
        with sf.begin() as s:
            yield s

    monkeypatch.setattr(cli, "get_settings", lambda: pipe_settings)
    monkeypatch.setattr(db_mod, "_session_factory", lambda: sf)
    monkeypatch.setattr(db_mod, "session_scope", scope)
    monkeypatch.setattr("amm.pipeline.profiles.get_pipeline_config", lambda: fast_pconfig)
    monkeypatch.setattr(Worker, "install_signal_handlers", lambda self: None)
    return sf


@pytest.mark.db
def test_cli_analyze_worker_rerun_jobs_cancel(
    cli_db: sessionmaker[Session], clips: Path, tmp_path: Path
) -> None:
    src = tmp_path / "Mounam.2022.mkv"
    shutil.copy2(clips / "bars.mkv", src)

    res = runner.invoke(cli.app, ["analyze", str(src), "--profile", "fast"])
    assert res.exit_code == 0, res.output
    assert "“Mounam” queued as job #" in res.output
    assert runner.invoke(cli.app, ["analyze", str(src)]).exit_code == 3  # duplicate
    bad = runner.invoke(cli.app, ["analyze", str(clips / "tone.wav")])
    assert bad.exit_code == 2 and "Not a video" in bad.output

    assert "Mounam" in runner.invoke(cli.app, ["jobs"]).output
    res = runner.invoke(cli.app, ["worker", "--once"])
    assert res.exit_code == 0, res.output
    with cli_db() as s:
        assert {j.status for j in s.scalars(select(Job))} == {"done"}
        mid = s.scalars(select(Movie.id)).one()
    assert runner.invoke(cli.app, ["worker", "--once"]).exit_code == 0  # empty queue: exits

    res = runner.invoke(cli.app, ["rerun", "--movie", str(mid), "--stage", "proxy", "--downstream"])
    assert res.exit_code == 0, res.output
    assert "forced: proxy, thumbnails" in " ".join(res.output.split())  # rich wraps lines
    again = runner.invoke(cli.app, ["rerun", "--movie", str(mid), "--stage", "proxy"])
    assert again.exit_code == 2 and "already has job" in again.output
    jid = int(res.output.split("job #")[1].split()[0].rstrip(":"))
    res = runner.invoke(cli.app, ["cancel", str(jid)])
    assert f"job #{jid}: cancelled" in res.output
    assert "thumbnails" in runner.invoke(cli.app, ["jobs", "--stages"]).output
    assert runner.invoke(cli.app, ["rerun", "--movie", "999", "--stage", "proxy"]).exit_code == 2
