from __future__ import annotations

import pytest
from typer.testing import CliRunner

import amm.core.db as db_mod
import amm.core.system as system_mod
from amm import cli
from amm.core.config import Settings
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


def test_worker_stub() -> None:
    assert runner.invoke(cli.app, ["worker"]).exit_code == 0
