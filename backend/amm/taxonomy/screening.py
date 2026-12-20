"""Screening Room taxonomy (screening.yaml, P16): moments-feed thresholds and the 1-5 rating bands.

Validated at load: scene-type ids exist in scene_types.yaml, the rating bands are increasing and
have one label each.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

SCREENING_FILE = Path(__file__).with_name("screening.yaml")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReactionMoments(_Strict):
    min_p: float = Field(ge=0, le=1)
    drop_min_p: float = Field(ge=0, le=1)


class LineKind(_Strict):
    label: str
    min: float = Field(ge=0, le=1)


class LineMoments(_Strict):
    kinds: dict[str, LineKind] = Field(min_length=1)


class DropMoments(_Strict):
    min_rise: float = Field(ge=0)
    max_per_hour: float | None = Field(None, gt=0)


class SceneTypeMoments(_Strict):
    min_confidence: float = Field(ge=0, le=1)
    types: list[str] = Field(min_length=1)


class Moments(_Strict):
    reactions: ReactionMoments
    lines: LineMoments
    bgm_drops: DropMoments
    scene_types: SceneTypeMoments
    songs: bool = True
    merge_within_s: float = Field(ge=0)
    preroll_s: float = Field(ge=0)


class Ratings(_Strict):
    bands: list[float] = Field(min_length=5, max_length=5)
    labels: list[str] = Field(min_length=5, max_length=5)
    intensity_tolerance: int = Field(ge=0, le=4)

    @model_validator(mode="after")
    def _increasing(self) -> Ratings:
        if sorted(self.bands) != list(self.bands) or len(set(self.bands)) != len(self.bands):
            raise ValueError("ratings.bands must be strictly increasing")
        return self

    def band(self, score: float | None) -> int | None:
        """The model's 0-100 score as a 1-5 band (None when there is no score)."""
        if score is None:
            return None
        return max(k + 1 for k, edge in enumerate(self.bands) if score >= edge or k == 0)


class ScreeningTaxonomy(_Strict):
    version: str
    moments: Moments
    ratings: Ratings


def load_screening_from(path: Path) -> ScreeningTaxonomy:
    from amm.taxonomy.loader import load_scene_types

    tx = ScreeningTaxonomy.model_validate(yaml.safe_load(path.read_text()))
    known = {t.id for t in load_scene_types().scene_types}
    unknown = [t for t in tx.moments.scene_types.types if t not in known]
    if unknown:
        raise ValueError(f"screening.yaml: unknown scene types {unknown}")
    return tx


@lru_cache
def load_screening() -> ScreeningTaxonomy:
    return load_screening_from(SCREENING_FILE)
