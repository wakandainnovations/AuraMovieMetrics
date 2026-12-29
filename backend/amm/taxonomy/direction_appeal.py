"""Rules for predicting how much of the audience praises the direction (direction_appeal.yaml)."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

APPEAL_FILE = Path(__file__).with_name("direction_appeal.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Center(_S):
    score: float = Field(ge=0, le=100)
    films: float = Field(ge=0)


class Fit(_S):
    min_films: int = Field(ge=5)
    accept: float = Field(ge=0)
    ridge: float = Field(gt=0)


class DirectionAppeal(_S):
    version: str
    min_posts: int = Field(ge=1)
    base_films: float = Field(gt=0)
    center: Center
    slope: float = Field(gt=0)
    liked_from: float = Field(gt=0, lt=100)
    fit: Fit


@lru_cache(maxsize=4)
def _load(h: str) -> DirectionAppeal:
    return DirectionAppeal.model_validate(yaml.safe_load(APPEAL_FILE.read_text()))


def load_direction_appeal() -> DirectionAppeal:
    return _load(hashlib.sha256(APPEAL_FILE.read_bytes()).hexdigest()[:16])
