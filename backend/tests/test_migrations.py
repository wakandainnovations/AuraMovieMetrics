"""Runs the real migrations into a throwaway schema, then drops it. Skipped if no DB."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text

from amm.core.config import get_settings
from amm.core.db import make_engine
from amm.db.models import ALL_TABLES

pytestmark = pytest.mark.db
BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def scratch_schema() -> Iterator[tuple[str, Engine]]:
    settings = get_settings()
    if settings.sqlalchemy_url is None:
        pytest.skip("no AURA_DB_URL")
    schema = f"amm_test_{uuid.uuid4().hex[:8]}"
    engine = make_engine(settings, schema=schema)
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("database unreachable")
    yield schema, engine
    with engine.begin() as c:
        c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    engine.dispose()


def test_upgrade_and_downgrade(scratch_schema: tuple[str, Engine]) -> None:
    schema, engine = scratch_schema
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.cmd_opts = type("o", (), {"x": [f"schema={schema}"]})()

    command.upgrade(cfg, "head")
    tables = set(inspect(engine).get_table_names(schema=schema))
    assert set(ALL_TABLES) <= tables
    assert "alembic_version" in tables

    with engine.begin() as c:
        movie_id = c.execute(
            text("INSERT INTO movies (title, source_path) VALUES ('t', '/x.mkv') RETURNING id")
        ).scalar()
        c.execute(
            text(
                "INSERT INTO face_tracks (movie_id, track_id, start_s, end_s, embedding) "
                "VALUES (:m, 1, 0, 1, CAST(:e AS real[]))"
            ),
            {"m": movie_id, "e": "{" + ",".join(["0.1"] * 512) + "}"},
        )

    command.downgrade(cfg, "base")
    assert set(inspect(engine).get_table_names(schema=schema)) <= {"alembic_version"}
