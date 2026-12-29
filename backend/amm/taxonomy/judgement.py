"""Whole-film judgement taxonomy (judgement.yaml): the aspects a viewer judges, their criteria and
what a score means."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

JUDGEMENT_FILE = Path(__file__).with_name("judgement.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Criterion(_S):
    weight: float = Field(gt=0)
    label: str
    ask: str


class Aspect(_S):
    label: str
    criteria: dict[str, Criterion] = Field(min_length=2)


class JudgementTaxonomy(_S):
    version: str
    anchors: list[tuple[float, str]] = Field(min_length=3)
    max_scenes: int = Field(ge=1)
    aspects: dict[str, Aspect] = Field(min_length=1)


@lru_cache
def load_judgement() -> JudgementTaxonomy:
    return JudgementTaxonomy.model_validate(yaml.safe_load(JUDGEMENT_FILE.read_text()))


def judgement_hash() -> str:
    return hashlib.sha256(JUDGEMENT_FILE.read_bytes()).hexdigest()[:16]
