"""Movie scorecard taxonomy (scorecard.yaml, P17): arc shapes, thresholds, rating weights.

Validated at load: shape control points span 0..1 in order, scene types exist in
scene_types.yaml, rating weights are positive, verdicts and certification bands are ordered.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

SCORECARD_FILE = Path(__file__).with_name("scorecard.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Shape(_S):
    id: str
    label: str
    gloss: str
    points: list[tuple[float, float]] = Field(min_length=2)

    @model_validator(mode="after")
    def _span(self) -> Shape:
        xs = [p[0] for p in self.points]
        if xs[0] != 0 or xs[-1] != 1 or xs != sorted(xs):
            raise ValueError(f"arc shape {self.id}: points must run from x=0 to x=1 in order")
        return self


class Arc(_S):
    points: int = Field(ge=20)
    smooth_frac: float = Field(gt=0, lt=0.5)
    display_points: int = Field(ge=50)
    min_fit: float = Field(ge=0, le=1)
    shapes: list[Shape] = Field(min_length=6)


class Peaks(_S):
    max_peaks: int = Field(ge=1)
    min_prominence: float = Field(gt=0)
    min_distance_s: float = Field(gt=0)
    smooth_s: float = Field(gt=0)


class Variety(_S):
    min_share: float = Field(ge=0, lt=1)
    switches_per_hour_full: float = Field(gt=0)


class FirstAct(_S):
    window_s: float = Field(gt=0)
    good: float
    weak: float


class Sagging(_S):
    span: tuple[float, float]
    below_median: float = Field(ge=0)
    min_s: float = Field(gt=0)
    full_s: float = Field(gt=0)
    smooth_s: float = Field(gt=0)

    @model_validator(mode="after")
    def _grows(self) -> Sagging:
        if self.full_s <= self.min_s:
            raise ValueError("sagging_middle.full_s must be longer than min_s")
        return self

    def share(self, longest_s: float) -> float:
        """How much of the penalty a sag this long costs, 0..1."""
        return min(1.0, max(0.0, (longest_s - self.min_s) / (self.full_s - self.min_s)))


class SecondHalf(_S):
    drop_at: float = Field(ge=0)
    min_half_s: float = Field(gt=0)
    weights: dict[Literal["story", "emotion", "engagement"], float]


class Pacing(_S):
    weights: dict[str, float]
    lull_min: tuple[float, float]


class Interval(_S):
    window_s: float = Field(gt=0)
    max_window_s: float = Field(gt=0)
    weights: dict[str, float]
    lift_full: float = Field(gt=0)


class Climax(_S):
    weights: dict[str, float]
    lift_full: float = Field(gt=0)
    fallback_share: float = Field(gt=0, lt=0.5)
    judged_share: float = Field(ge=0, le=1)
    judged: list[str]  # aspect.criterion of judgement.yaml


class Balance(_S):
    villain_ratio_ideal: tuple[float, float]
    heroine_share_low: float = Field(ge=0, le=1)


class Moments(_S):
    whistle_min_p: float = Field(ge=0, le=1)
    elevation_types: list[str]
    elevation_min_confidence: float = Field(ge=0, le=1)


class Songs(_S):
    placement_bands: list[tuple[float, float, str]]
    speed_breaker_at: float = Field(ge=0, le=1)


class Violence(_S):
    fight_share_full: float = Field(gt=0)
    events: list[str]
    event_rate_full: float = Field(gt=0)
    tonality: str


class Language(_S):
    rate_full: float = Field(gt=0)
    words: list[str]


class Sensuality(_S):
    types: dict[str, float]
    share_full: float = Field(gt=0)


class Vulgarity(_S):
    types: dict[str, float]
    share_full: float = Field(gt=0)


class Disturbing(_S):
    tonality: str
    fear_share_full: float = Field(gt=0)


class Certification(_S):
    violence: Violence
    language: Language
    sensuality: Sensuality
    vulgarity: Vulgarity
    disturbing: Disturbing
    confidence_min: float = Field(ge=0, le=1)
    bands: list[tuple[float, str]] = Field(min_length=2)

    def band(self, score: float) -> str:
        out = self.bands[0][1]
        for edge, label in self.bands:
            if score >= edge:
                out = label
        return out


class RepeatValue(_S):
    weights: dict[str, float]
    memorable_at: float
    memorable_full: int = Field(ge=1)
    quotable_min: float
    quotable_full: int = Field(ge=1)
    whistles_full: int = Field(ge=1)


class Verdict(_S):
    min: float
    label: str
    line: str


class Rating(_S):
    weights: dict[str, float]
    engagement_scale: tuple[float, float]
    penalties: dict[str, float]
    drag_share_full: float = Field(gt=0)
    verdicts: list[Verdict] = Field(min_length=2)

    @model_validator(mode="after")
    def _ordered(self) -> Rating:
        mins = [v.min for v in self.verdicts]
        if mins != sorted(mins, reverse=True) or mins[-1] != 0:
            raise ValueError("rating.verdicts must run from the highest min down to 0")
        if any(w <= 0 for w in self.weights.values()):
            raise ValueError("rating.weights must be positive")
        return self

    def verdict(self, rating: float) -> Verdict:
        return next(v for v in self.verdicts if rating >= v.min)


class Findings(_S):
    max_each: int = Field(ge=1)
    good_at: float
    bad_at: float


class Comparables(_S):
    k: int = Field(ge=1)
    min_movies: int = Field(ge=2)


class ScorecardTaxonomy(_S):
    version: str
    arc: Arc
    peaks: Peaks
    variety: Variety
    first_act: FirstAct
    pacing: Pacing
    sagging_middle: Sagging
    second_half: SecondHalf
    interval: Interval
    climax: Climax
    balance: Balance
    moments: Moments
    songs: Songs
    certification: Certification
    repeat_value: RepeatValue
    rating: Rating
    findings: Findings
    comparables: Comparables


def load_scorecard_from(path: Path) -> ScorecardTaxonomy:
    from amm.taxonomy.loader import load_scene_types

    tx = ScorecardTaxonomy.model_validate(yaml.safe_load(path.read_text()))
    known = {t.id for t in load_scene_types().scene_types}
    used = set(tx.moments.elevation_types) | set(tx.certification.sensuality.types)
    used |= set(tx.certification.vulgarity.types)
    unknown = sorted(used - known)
    if unknown:
        raise ValueError(f"scorecard.yaml: unknown scene types {unknown}")
    return tx


@lru_cache
def load_scorecard() -> ScorecardTaxonomy:
    return load_scorecard_from(SCORECARD_FILE)


def scorecard_hash() -> str:
    return hashlib.sha256(SCORECARD_FILE.read_bytes()).hexdigest()[:16]
