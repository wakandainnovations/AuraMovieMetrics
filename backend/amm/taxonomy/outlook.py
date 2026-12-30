"""Rating outlook taxonomy (outlook.yaml, P22): real-rating sources, the base rate, the provisional
map, calibration rules, improvement rules, strengths and genre expectations.

Validated at load: component ids are the scorecard's rating components, penalty ids its penalties,
expectation scene types exist in scene_types.yaml and genres in its genre list.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

OUTLOOK_FILE = Path(__file__).with_name("outlook.yaml")
SCENE_TYPES_FILE = Path(__file__).with_name("scene_types.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TruthSource(_S):
    id: Literal["whistle", "imdb", "aura_rating_10", "tmdb"]
    label: str
    min_votes: int = 0
    min_rating_range: int = 0


class Truth(_S):
    sources: tuple[TruthSource, ...] = Field(min_length=1)


class Prior(_S):
    min_rating_range: int = 1000
    min_films: int = 20
    fallback: dict[str, float]


class Provisional(_S):
    va_center: float = 6.0
    center_films: float = Field(2.0, gt=0)
    slope: float = Field(0.5, ge=0)


class Calibration(_S):
    min_films: int = Field(8, ge=3)
    min_films_components: int = Field(30, ge=5)
    ridge_films: float = Field(4.0, ge=0)
    ridge_components: float = Field(3.0, ge=0)
    accept_gain: float = Field(0.05, ge=0)
    interval_k: float = Field(1.25, gt=0)


class Rule(_S):
    title: str
    suggestion: str


class Improvements(_S):
    target: float = 65.0
    works_at: dict[str, float] = {}
    max_items: int = 10
    min_impact: float = 0.05
    weakest_scenes: int = 3
    components: dict[str, Rule]
    penalties: dict[str, Rule]


class Strengths(_S):
    good_at: float = 70.0
    max_items: int = 8
    peaks: int = 3


Check = Literal["type", "metric", "segment", "role"]


class Alt(_S):
    kind: Check
    id: str
    min: float = 1


class Expectation(_S):
    kind: Check
    id: str
    min: float = 1
    alt: tuple[Alt, ...] = ()
    label: str
    why: str


class Expectations(_S):
    min_confidence: float = 0.5
    genres: dict[str, tuple[Expectation, ...]]


class OutlookTaxonomy(_S):
    version: str
    truth: Truth
    prior: Prior
    provisional: Provisional
    calibration: Calibration
    improvements: Improvements
    strengths: Strengths
    expectations: Expectations

    @model_validator(mode="after")
    def _refs(self) -> OutlookTaxonomy:
        from amm.taxonomy.judgement import load_judgement
        from amm.taxonomy.scorecard import load_scorecard

        sc = load_scorecard().rating
        bad = set(self.improvements.components) | set(self.improvements.works_at)
        bad -= {*sc.weights, "first_half", "second_half", "pacing", "direction_praise"}
        bad -= {*load_judgement().aspects}
        if bad:
            raise ValueError(f"improvements.components not in scorecard rating weights: {bad}")
        bad = set(self.improvements.penalties) - set(sc.penalties)
        if bad:
            raise ValueError(f"improvements.penalties not in scorecard penalties: {bad}")
        st = yaml.safe_load(SCENE_TYPES_FILE.read_text())
        types = {t["id"] for t in st["scene_types"]}
        genres = {g["id"] for g in st["genres"]} | {"all"}
        for g, items in self.expectations.genres.items():
            if g not in genres:
                raise ValueError(f"expectations: unknown genre {g!r}")
            for e in items:
                checks: list[Expectation | Alt] = [e, *e.alt]
                for c in checks:
                    if c.kind in ("type", "segment") and c.id not in types:
                        raise ValueError(f"expectations.{g}: unknown scene type {c.id!r}")
        return self


def load_outlook_from(path: Path) -> OutlookTaxonomy:
    return OutlookTaxonomy.model_validate(yaml.safe_load(path.read_text()))


@lru_cache
def load_outlook() -> OutlookTaxonomy:
    return load_outlook_from(OUTLOOK_FILE)


def outlook_hash() -> str:
    return hashlib.sha256(OUTLOOK_FILE.read_bytes()).hexdigest()[:16]
