"""Whistle settings (whistle.yaml): how feed films are matched and when a calibration counts."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

WHISTLE_FILE = Path(__file__).with_name("whistle.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Match(_S):
    release_days: int = Field(ge=0)


class WhistleCalibration(_S):
    min_films: int = Field(ge=5)
    level_films: float = Field(ge=0)
    accept_mae: float = Field(ge=0)
    bootstrap: int = Field(ge=100)
    seed: int


class WhistleTaxonomy(_S):
    version: str
    match: Match
    calibration: WhistleCalibration


def whistle_hash() -> str:
    return hashlib.sha256(WHISTLE_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> WhistleTaxonomy:
    return WhistleTaxonomy.model_validate(yaml.safe_load(WHISTLE_FILE.read_text("utf-8")))


def load_whistle() -> WhistleTaxonomy:
    return _load(whistle_hash())
