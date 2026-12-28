from __future__ import annotations

import os

# The API's persona scheduler (P23) must never queue jobs from a test run.
os.environ["AMM_PERSONA_SCHEDULER"] = "0"
# No test reaches a live service: the keys of `.env` are hidden and no local model is used.
# AMM_LLM_RECORD=1 is the one deliberate exception (it records the LLM fixtures).
if os.environ.get("AMM_LLM_RECORD") != "1":
    os.environ["AMM_LLM_PROVIDER"] = "none"
    os.environ["ANTHROPIC_API_KEY"] = ""
    os.environ["TMDB_API_READ_ACCESS_TOKEN"] = ""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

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


# --------------------------------------------------------------------------------------------
# Pipeline / DB fixtures (P03). A throwaway schema migrated to head once per session; tables are
# truncated between tests. Skipped when Postgres is unreachable.
# --------------------------------------------------------------------------------------------
import uuid  # noqa: E402

from sqlalchemy import Engine, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from amm.pipeline.profiles import PipelineConfig, load_pipeline_config  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / "tests" / "fixtures"


@pytest.fixture(scope="session")
def pg_schema() -> Iterator[tuple[str, Engine]]:
    from alembic import command
    from alembic.config import Config

    from amm.core.db import make_engine

    base = get_settings()
    if base.sqlalchemy_url is None:
        pytest.skip("no AURA_DB_URL")
    schema = f"amm_test_{uuid.uuid4().hex[:8]}"
    engine = make_engine(base, schema=schema)
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("database unreachable")
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.cmd_opts = type("o", (), {"x": [f"schema={schema}"]})()
    command.upgrade(cfg, "head")
    yield schema, engine
    with engine.begin() as c:
        c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    engine.dispose()


@pytest.fixture
def sf(pg_schema: tuple[str, Engine]) -> Iterator[sessionmaker[Session]]:
    _, engine = pg_schema
    with engine.begin() as c:
        c.execute(text("TRUNCATE movies, jobs, stage_runs, job_events RESTART IDENTITY CASCADE"))
    yield sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def pipe_settings(tmp_path: Path, pg_schema: tuple[str, Engine]) -> Settings:
    """Real DB URL (from .env / AuraPredictor fallback), test schema, temp data dir."""
    base = get_settings()
    return Settings(
        _env_file=None,
        amm_data_dir=tmp_path / "data",
        amm_aura_predictor_secrets=tmp_path / "missing.properties",
        aura_db_url=base.aura_db_url,
        amm_db_schema=pg_schema[0],
    )


@pytest.fixture(scope="session")
def fast_pconfig() -> PipelineConfig:
    """The real profiles.yaml with test-speed timings (heartbeat, backoff)."""
    cfg = load_pipeline_config()
    p = cfg.data.pipeline
    cfg.data.pipeline = p.model_copy(
        update={
            "heartbeat_s": 0.2,
            "stale_after_s": 3.0,
            "poll_s": 0.05,
            "progress_flush_s": 0.0,
            "memory_sample_s": 0.05,
            "retry": p.retry.model_copy(update={"backoff_base_s": 0.01, "backoff_max_s": 0.05}),
        }
    )
    # Weight-free audio backends (P06): no Demucs / PANNs / CLAP downloads, no TensorFlow child.
    # The real models have their own tests, skipped when the weights are not cached.
    from amm.pipeline.profiles import deep_merge

    light: dict[str, dict[str, Any]] = {
        "audio_separation": {"backend": "hpss", "chunk_s": 4.0, "context_s": 1.0},
        "audio_segmentation": {"tagger": "heuristic", "ina": False, "chunk_s": 8.0},
        "audio_events": {"tagger": "heuristic", "chunk_s": 8.0},
        "bgm_cues": {"embedder": "chroma"},
        # P07: no Whisper / WeSpeaker; transcripts come from the clip's embedded subtitles
        "asr": {"backend": "subtitles", "vad": "energy"},
        "diarization": {"backend": "mfcc"},
        "translate": {"provider": "passthrough"},
    }
    stages = dict(cfg.data.stages)
    for name, override in light.items():
        stages[name] = deep_merge(stages[name], override)
    cfg.data.stages = stages
    return cfg


@pytest.fixture(scope="session")
def clips() -> Path:
    """Synthetic clips (generated once; see tests/fixtures/make_clips.py)."""
    import shutil

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    from tests.fixtures.make_clips import generate

    return generate()


INGEST_STAGES = ("ingest", "proxy", "audio", "thumbnails", "waveform")


@pytest.fixture(scope="session")
def ingest_registry() -> Any:
    """The P03 ingest family only: tests of the orchestrator/API don't need the ML stages."""
    from amm.pipeline import default_registry

    return default_registry().subset(INGEST_STAGES)
