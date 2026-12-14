from __future__ import annotations

import logging
from pathlib import Path

import pytest

from amm.core.config import Settings, read_properties, to_sqlalchemy_url
from amm.core.logging import SecretMaskFilter


def test_secrets_never_in_repr(settings: Settings) -> None:
    text = repr(settings) + str(settings.model_dump())
    assert "supersecretpw" not in text
    assert "sk-ant-test-key" not in text
    assert settings.secret_presence() == {
        "AURA_DB_URL": True,
        "ANTHROPIC_API_KEY": True,
        "TMDB_API_READ_ACCESS_TOKEN": False,
        "HF_TOKEN": False,
    }


def test_url_uses_psycopg3() -> None:
    assert (
        to_sqlalchemy_url("postgresql://u:p@h:5432/aura") == "postgresql+psycopg://u:p@h:5432/aura"
    )
    assert to_sqlalchemy_url("postgres://h/aura") == "postgresql+psycopg://h/aura"
    assert to_sqlalchemy_url("postgresql+psycopg://h/aura") == "postgresql+psycopg://h/aura"


def test_falls_back_to_predictor_secrets(tmp_path: Path) -> None:
    props = tmp_path / "secrets.properties"
    props.write_text(
        "# comment\naura.db.url=postgresql://a:b@localhost:5432/aura\n"
        "tmdb.api.read.access.token=tok-xyz\n"
    )
    assert read_properties(props)["tmdb.api.read.access.token"] == "tok-xyz"
    s = Settings(_env_file=None, amm_aura_predictor_secrets=props)
    assert s.sqlalchemy_url == "postgresql+psycopg://a:b@localhost:5432/aura"
    assert s.tmdb_api_read_access_token is not None


def test_env_wins_over_fallback(tmp_path: Path) -> None:
    props = tmp_path / "secrets.properties"
    props.write_text("aura.db.url=postgresql://fallback/aura\n")
    s = Settings(_env_file=None, amm_aura_predictor_secrets=props, aura_db_url="postgresql://env/x")
    assert s.sqlalchemy_url == "postgresql+psycopg://env/x"


def test_blank_secret_is_none(tmp_path: Path) -> None:
    s = Settings(_env_file=None, amm_aura_predictor_secrets=tmp_path / "x", hf_token="  ")
    assert s.hf_token is None and s.aura_db_url is None and s.sqlalchemy_url is None


def test_relative_data_dir_resolves_to_repo(tmp_path: Path) -> None:
    s = Settings(_env_file=None, amm_aura_predictor_secrets=tmp_path / "x", amm_data_dir="data")
    assert s.amm_data_dir.is_absolute() and s.amm_data_dir.name == "data"


def test_schema_must_be_identifier(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, amm_db_schema='x"; drop', amm_aura_predictor_secrets=tmp_path)


def test_log_filter_masks_secrets() -> None:
    rec = logging.LogRecord(
        "t", logging.INFO, "", 0, "url=%s", ("postgresql://u:hunter22@h",), None
    )
    SecretMaskFilter(["hunter22"]).filter(rec)
    assert rec.getMessage() == "url=postgresql://u:***@h"
