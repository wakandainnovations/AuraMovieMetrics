from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from amm.core.config import Settings, get_settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Isolated settings: no .env, no AuraPredictor fallback, fake secrets."""
    return Settings(
        _env_file=None,
        amm_data_dir=tmp_path / "data",
        amm_aura_predictor_secrets=tmp_path / "missing.properties",
        aura_db_url="postgresql://u:supersecretpw@localhost:5432/aura",
        anthropic_api_key="sk-ant-test-key-123456",
    )


@pytest.fixture
def override_settings(settings: Settings) -> Iterator[Settings]:
    from amm.api.app import app

    app.dependency_overrides[get_settings] = lambda: settings
    yield settings
    app.dependency_overrides.clear()
