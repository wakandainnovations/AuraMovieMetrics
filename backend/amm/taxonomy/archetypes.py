"""Film archetype taxonomy (archetypes.yaml, P24): the archetypes with their definitions, cues and
example films, tagging limits, the freshness curve, the validation rules and the hero image-break
settings.

Validated at load: ids are unique lower_snake, spot checks name known archetypes, the saturation
window weights sum to 1, and thresholds are in range.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ARCHETYPES_FILE = Path(__file__).with_name("archetypes.yaml")
_IDENT = re.compile(r"^[a-z][a-z0-9_]*$")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Archetype(_S):
    id: str
    label: str
    definition: str
    positive: list[str] = Field(min_length=1)
    negative: list[str] = Field(min_length=1)
    examples: list[str] = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _IDENT.match(v):
            raise ValueError(f"archetype id must be lower_snake: {v!r}")
        return v


class Tagging(_S):
    start: date
    prev_films: str
    max_archetypes: int = Field(ge=1, le=5)
    min_weight: float = Field(ge=0, lt=1)
    min_confidence: float = Field(ge=0, le=1)
    batch: int = Field(ge=1, le=50)
    workers: int = Field(ge=1, le=16)
    tmdb_workers: int = Field(ge=1, le=16)
    tmdb_rate_per_s: float = Field(gt=0, le=50)
    overview_chars: int = Field(ge=100)
    max_keywords: int = Field(ge=0)
    budget_usd: float = Field(ge=0)
    max_films_per_build: int = Field(ge=0)

    @field_validator("prev_films")
    @classmethod
    def _table(cls, v: str) -> str:
        if not _IDENT.match(v):
            raise ValueError(f"not a plain SQL identifier: {v!r}")
        return v


class Saturation(_S):
    windows: dict[int, float]
    full_lift: float = Field(gt=1)
    pseudo_films: float = Field(ge=0)
    penalty: float = Field(ge=0, le=1)

    @field_validator("windows")
    @classmethod
    def _sum(cls, v: dict[int, float]) -> dict[int, float]:
        if set(v) != {12, 36} or abs(sum(v.values()) - 1) > 1e-6 or min(v.values()) < 0:
            raise ValueError("saturation.windows needs weights for 12 and 36 months that sum to 1")
        return v


class FreshnessCfg(_S):
    success_labels: list[Literal["hit", "avg", "flop"]] = Field(min_length=1)
    known_after_days: int = Field(ge=0)
    member_weight: float = Field(gt=0, le=1)
    full_at_months: float = Field(gt=0)
    saturation: Saturation
    min_proven_weight: float = Field(gt=0, le=1)
    overdue_at: float = Field(gt=0, le=1)
    saturated_at: float = Field(gt=0, le=1)


class ValidationCfg(_S):
    warmup_months: int = Field(ge=0)
    base_window_months: int = Field(ge=1)
    min_base_films: int = Field(ge=1)
    min_films: int = Field(ge=5)
    bootstrap: int = Field(ge=100)
    seed: int
    ci: float = Field(gt=0.5, lt=1)
    require_adjusted_sign: bool
    archetype_k: float = Field(ge=0)
    max_weight: dict[Literal["rating", "hit"], float]


class SpotCheck(_S):
    film: str
    label: str
    persona: str
    archetype: str


class ImageBreakCfg(_S):
    max_billing: int = Field(ge=1, le=5)
    min_prior_films: int = Field(ge=1)
    usual_share: float = Field(gt=0, le=1)
    max_usual: int = Field(ge=1)
    outside_max_overlap: float = Field(ge=0, lt=1)
    min_films: int = Field(ge=1)
    shrink_k: float = Field(ge=0)
    min_segment_posts: int = Field(ge=1)
    table_rows: int = Field(ge=1)


class ArchetypeTaxonomy(_S):
    version: str
    archetypes: list[Archetype] = Field(min_length=2)
    tagging: Tagging
    freshness: FreshnessCfg
    validation: ValidationCfg
    spot_checks: list[SpotCheck]
    image_break: ImageBreakCfg

    @model_validator(mode="after")
    def _check(self) -> ArchetypeTaxonomy:
        ids = [a.id for a in self.archetypes]
        if len(ids) != len(set(ids)):
            raise ValueError("archetypes.yaml: duplicate archetype ids")
        bad = {c.archetype for c in self.spot_checks} - set(ids)
        if bad:
            raise ValueError(f"spot_checks: unknown archetypes {sorted(bad)}")
        return self

    @property
    def ids(self) -> list[str]:
        return [a.id for a in self.archetypes]

    def label(self, aid: str) -> str:
        return next((a.label for a in self.archetypes if a.id == aid), aid)

    def definitions_hash(self) -> str:
        """The archetype definitions only: what the tags depend on, besides `version`."""
        blob = json.dumps([a.model_dump() for a in self.archetypes], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    def prompt_text(self) -> str:
        return "\n".join(
            f"- {a.id}: {a.definition} FITS: {'; '.join(a.positive)}. "
            f"DOES NOT FIT: {'; '.join(a.negative)}. E.g. {', '.join(a.examples)}."
            for a in self.archetypes
        )


def archetypes_hash() -> str:
    return hashlib.sha256(ARCHETYPES_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> ArchetypeTaxonomy:
    return ArchetypeTaxonomy.model_validate(yaml.safe_load(ARCHETYPES_FILE.read_text("utf-8")))


def load_archetypes() -> ArchetypeTaxonomy:
    return _load(archetypes_hash())
