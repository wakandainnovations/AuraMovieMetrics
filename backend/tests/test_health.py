from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from amm.api import health as health_mod
from amm.api.app import app
from amm.core.config import Settings

DB_OK = {
    "ok": True,
    "server_version": "14.20",
    "schema": "movie_metrics",
    "schema_exists": True,
    "migration_revision": "0001",
    "pgvector": {"available": False, "installed": False, "embedding_column": "_float4"},
}
FFMPEG_OK = {"ok": True, "install_hint": None, "ffmpeg": {"path": "/x", "version": "7.1"}}


def _patch(monkeypatch: pytest.MonkeyPatch, db: dict[str, Any], ff: dict[str, Any]) -> None:
    monkeypatch.setattr(health_mod, "db_status", lambda _s: db)
    monkeypatch.setattr(health_mod, "ffmpeg_status", lambda: ff)


def test_health_green(override_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, DB_OK, FFMPEG_OK)
    monkeypatch.setattr(
        health_mod, "disk_status", lambda p: {"ok": True, "free_gb": 100.0, "path": str(p)}
    )
    body = TestClient(app).get("/api/health").json()
    assert body["status"] == "ok"
    assert body["checks"] == {"db": True, "migrations": True, "ffmpeg": True, "disk": True}
    assert body["versions"]["emotion_taxonomy"] == "1.0.0"
    assert body["device"]["device"] in {"mps", "cpu"}
    assert "free_gb" in body["disk"]


def test_health_degraded_and_no_secret_leak(
    override_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(
        monkeypatch,
        {"ok": False, "error": "OperationalError: connection refused"},
        {"ok": False, "install_hint": "brew install ffmpeg", "ffmpeg": {"path": None}},
    )
    res = TestClient(app).get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "degraded"
    assert body["checks"]["db"] is False and body["checks"]["ffmpeg"] is False
    assert body["ffmpeg"]["install_hint"] == "brew install ffmpeg"
    assert body["secrets_present"]["ANTHROPIC_API_KEY"] is True
    assert "supersecretpw" not in res.text and "sk-ant-test" not in res.text
