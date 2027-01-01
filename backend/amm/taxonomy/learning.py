"""Settings of learning from watched films (learning.yaml)."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

LEARNING_FILE = Path(__file__).with_name("learning.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Kind(_S):
    min_films: int = Field(ge=2)
    metrics: list[str]


class Scales(_S):
    va: float = Field(gt=0)
    score: float = Field(gt=0)
    penalty: float = Field(gt=0)


class RatingLearning(_S):
    noise: float = Field(gt=0)
    shared: float = Field(ge=0)
    language: float = Field(ge=0)
    metrics: float = Field(ge=0)
    cap: float = Field(gt=0)
    kinds: dict[str, Kind]
    accept_mae: float = Field(ge=0)
    scales: Scales


class ScoreLearning(_S):
    min_films: int = Field(ge=1)
    ridge_films: float = Field(gt=0)
    cap: float = Field(gt=0)
    impact: tuple[float, float]


class PointLearning(_S):
    per_side: int = Field(ge=1)
    max_misses: int = Field(ge=1)


class PartialFilm(_S):
    min_share: float = Field(gt=0, lt=1)


class LearningTaxonomy(_S):
    version: str
    leave_out: dict[int, str]  # TMDB id: why
    partial_film: PartialFilm
    rating: RatingLearning
    scores: ScoreLearning
    points: PointLearning


def learning_hash() -> str:
    return hashlib.sha256(LEARNING_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> LearningTaxonomy:
    return LearningTaxonomy.model_validate(yaml.safe_load(LEARNING_FILE.read_text("utf-8")))


def load_learning() -> LearningTaxonomy:
    return _load(learning_hash())
