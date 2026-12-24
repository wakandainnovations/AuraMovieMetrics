"""Audience reception settings (reception.yaml): summaries, fans, fanbases and learning."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

RECEPTION_FILE = Path(__file__).with_name("reception.yaml")
Role = Literal["lead_1", "lead_2", "director", "music_director"]


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Summaries(_S):
    min_film_posts: int = Field(ge=1)
    min_films: int = Field(ge=1)
    clear_net: float = Field(ge=0, le=1)
    clear_posts: int = Field(ge=1)
    examples: int = Field(ge=0)


class Fans(_S):
    min_posts: int = Field(ge=1)
    gap: float = Field(gt=0)


class Fanbase(_S):
    roles: dict[Role, float]
    table_rows: int = Field(ge=1)
    min_fan_posts: int = Field(ge=1)
    cap: float = Field(gt=0)
    min_films: int = Field(ge=3)
    ridge_films: float = Field(ge=0)


class Learning(_S):
    min_new_films: int = Field(ge=1)
    max_worse: float = Field(ge=0)


class Aspect(_S):
    label: str
    scores: list[str]


class ReceptionTaxonomy(_S):
    version: str
    summaries: Summaries
    fans: Fans
    fanbase: Fanbase
    learning: Learning
    aspects: dict[str, Aspect]

    def label(self, aspect: str) -> str:
        a = self.aspects.get(aspect)
        return a.label if a else aspect.replace("_", " ").capitalize()


def reception_hash() -> str:
    return hashlib.sha256(RECEPTION_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> ReceptionTaxonomy:
    return ReceptionTaxonomy.model_validate(yaml.safe_load(RECEPTION_FILE.read_text("utf-8")))


def load_reception() -> ReceptionTaxonomy:
    return _load(reception_hash())
