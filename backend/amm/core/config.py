"""Settings, read from env vars and the repo-root `.env`.

Secrets are `SecretStr` so they never appear in reprs or logs. `AURA_DB_URL` (and the TMDB token)
fall back to AuraPredictor's `config/secrets.properties`, so the shared `aura` DB URL lives in one
place and is never copied into this repo.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PREDICTOR_SECRETS = REPO_ROOT.parent / "AuraPredictor" / "config" / "secrets.properties"


def read_properties(path: Path) -> dict[str, str]:
    """Parse a Java-style .properties file (key=value, # comments)."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "!")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def to_sqlalchemy_url(url: str) -> str:
    """Use the psycopg 3 driver for plain postgres URLs."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    amm_data_dir: Path = Field(default=REPO_ROOT / "data")
    # Model weights that are not on the HF hub / torch hub (PANNs). Never inside the repo.
    amm_model_dir: Path = Field(default=Path("~/.cache/amm/models"))
    aura_db_url: SecretStr | None = None
    amm_db_schema: str = "movie_metrics"
    amm_aura_predictor_secrets: Path = DEFAULT_PREDICTOR_SECRETS
    # AuraPredictor's API (P19 "Send to AuraPredictor"); None = taxonomy/predictor.yaml base_url
    aura_predictor_url: str | None = None

    anthropic_api_key: SecretStr | None = None
    tmdb_api_read_access_token: SecretStr | None = None
    hf_token: SecretStr | None = None

    ollama_base_url: str = "http://localhost:11434"
    # Ceiling for the per-request context window (Ollama's default, often 4096, is too small
    # for an image prompt plus its output budget, and the server then refuses the request).
    ollama_max_ctx: int = 32768
    amm_llm_provider: Literal["claude", "ollama", "none"] = "claude"

    # P23: queue a persona rebuild on API start-up and then daily when a persona is stale
    amm_persona_scheduler: bool = True
    # whistle-site's score feed (file or address), the target of every rating. The built file is
    # what the site publishes; a long-running dev server can serve old scores.
    amm_whistle_feed: str = "~/work/whistle-site/dist/data/whistle-scores.json"

    amm_host: str = "127.0.0.1"
    amm_port: int = 8090
    amm_log_level: str = "INFO"

    @field_validator("amm_data_dir", "amm_aura_predictor_secrets", "amm_model_dir")
    @classmethod
    def _relative_to_repo(cls, v: Path) -> Path:
        v = v.expanduser()
        return v if v.is_absolute() else (REPO_ROOT / v).resolve()

    @field_validator("amm_db_schema")
    @classmethod
    def _schema_is_identifier(cls, v: str) -> str:
        if not v.replace("_", "").isalnum() or v[0].isdigit():
            raise ValueError("AMM_DB_SCHEMA must be a plain SQL identifier")
        return v

    @field_validator(
        "aura_db_url", "anthropic_api_key", "tmdb_api_read_access_token", "hf_token", mode="before"
    )
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    def model_post_init(self, __context: object) -> None:
        props = read_properties(self.amm_aura_predictor_secrets)
        if self.aura_db_url is None and props.get("aura.db.url"):
            self.aura_db_url = SecretStr(props["aura.db.url"])
        token = props.get("tmdb.api.read.access.token")
        if self.tmdb_api_read_access_token is None and token:
            self.tmdb_api_read_access_token = SecretStr(token)

    @property
    def sqlalchemy_url(self) -> str | None:
        if self.aura_db_url is None:
            return None
        return to_sqlalchemy_url(self.aura_db_url.get_secret_value())

    def secret_presence(self) -> dict[str, bool]:
        """Which secrets are set (never their values)."""
        return {
            "AURA_DB_URL": self.aura_db_url is not None,
            "ANTHROPIC_API_KEY": self.anthropic_api_key is not None,
            "TMDB_API_READ_ACCESS_TOKEN": self.tmdb_api_read_access_token is not None,
            "HF_TOKEN": self.hf_token is not None,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
