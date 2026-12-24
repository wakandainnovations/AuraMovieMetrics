"""Training-data settings (training.yaml): what a snapshot leaves out and how labels are read."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

TRAINING_FILE = Path(__file__).with_name("training.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Curves(_S):
    points: int = Field(ge=10)


class Embeddings(_S):
    parts: int = Field(ge=1)


class Labels(_S):
    days: tuple[int, ...]
    window_days: int = Field(ge=0)
    clear_posts: int = Field(ge=1)


class Readiness(_S):
    first_test: int = Field(ge=1)
    target: int = Field(ge=1)
    min_language: int = Field(ge=1)
    min_filled: float = Field(ge=0, le=1)


class TrainingTaxonomy(_S):
    version: str
    exclude: tuple[str, ...]
    curves: Curves
    embeddings: Embeddings
    labels: Labels
    readiness: Readiness


@lru_cache(maxsize=4)
def _load(digest: str) -> TrainingTaxonomy:
    return TrainingTaxonomy.model_validate(yaml.safe_load(TRAINING_FILE.read_text("utf-8")))


def load_training() -> TrainingTaxonomy:
    return _load(hashlib.sha256(TRAINING_FILE.read_bytes()).hexdigest()[:16])
