"""Forward-check settings (forward.yaml, P26): the horizon, what counts as enough films, and when
the track record raises an alert or asks for a new fit."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

FORWARD_FILE = Path(__file__).with_name("forward.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Drift(_S):
    min_films: int = Field(ge=1)
    months: int = Field(ge=1)
    min_rise: float = Field(ge=0)


class Refit(_S):
    new_films: int = Field(ge=1)


class ForwardTaxonomy(_S):
    version: str
    horizon_days: int = Field(ge=1)
    timezone: str
    min_films: int = Field(ge=1)
    outlook_basis: Literal["watched", "all"]
    rolling_months: int = Field(ge=1)
    examples: int = Field(ge=1)
    drift: Drift
    refit: Refit

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        ZoneInfo(v)
        return v


@lru_cache(maxsize=4)
def _load(digest: str) -> ForwardTaxonomy:
    return ForwardTaxonomy.model_validate(yaml.safe_load(FORWARD_FILE.read_text("utf-8")))


def load_forward() -> ForwardTaxonomy:
    return _load(hashlib.sha256(FORWARD_FILE.read_bytes()).hexdigest()[:16])
