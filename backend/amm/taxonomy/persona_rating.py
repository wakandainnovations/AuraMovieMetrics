"""Persona rating taxonomy (persona_rating.yaml, P25): default term weights, caps, the hype and
quality-gate rules, sub-audience shares, similar-film weights and the fit's acceptance rules.

Validated at load: sub-audience, theme and archetype ids exist in their own taxonomies, topics
used by `improvement_topics` are defined, and ranges are ordered.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RATING_FILE = Path(__file__).with_name("persona_rating.yaml")
FittedTerm = Literal[
    "taste", "support", "image_break", "context", "freshness", "disappointment", "sleeper"
]
FITTED: tuple[FittedTerm, ...] = (
    "taste",
    "support",
    "image_break",
    "context",
    "freshness",
    "disappointment",
    "sleeper",
)


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Weights(_S):
    rating: dict[FittedTerm, float]
    hit: dict[FittedTerm, float]

    @model_validator(mode="after")
    def _all(self) -> Weights:
        for d in (self.rating, self.hit):
            if set(d) != set(FITTED) or any(v < 0 for v in d.values()):
                raise ValueError(f"weights: need every one of {FITTED}, each ≥ 0")
        return self


class Craft(_S):
    hit_logit_per_point: float = Field(ge=0)
    unknown_level: float = Field(ge=0, le=1)


class Points(_S):
    per_net: float = Field(ge=0)
    logit_per_point: float = Field(ge=0)


class Taste(_S):
    genre: float = Field(ge=0)
    archetype: float = Field(ge=0)
    format: float = Field(ge=0)
    emotion_per_net: float = Field(ge=0)
    emotion_cap: float = Field(ge=0)
    aspect_per_100: float = Field(ge=0)
    aspect_cap: float = Field(ge=0)
    cap: float = Field(gt=0)


class Aspect(_S):
    label: str
    scores: list[str] = Field(min_length=1)


class Support(_S):
    roles: dict[Literal["lead_1", "lead_2", "director", "music_director", "supporting"], float]
    supporting_max: int = Field(ge=0)
    sentiment: float = Field(ge=0, le=1)
    post_only: float = Field(ge=0, le=1)
    cap: float = Field(gt=0)


class Themes(_S):
    per_net: float = Field(ge=0)
    cap: float = Field(gt=0)
    min_strength: float = Field(ge=0, le=1)
    archetypes: dict[str, dict[str, float]]
    certification: dict[str, str]
    full_at: float = Field(gt=0)
    mentions_full: int = Field(ge=1)
    keyword_themes: list[str]


class NetTerm(_S):
    per_net: float = Field(ge=0)
    cap: float = Field(gt=0)


class Buzz(NetTerm):
    min_posts: int = Field(ge=1)


HypeComponent = Literal["budget", "hero_scale", "pre_release_views", "buzz_volume"]


class Hype(_S):
    components: dict[HypeComponent, float]
    hero_films: int = Field(ge=1)
    min_reference: int = Field(ge=2)
    reference_years: int = Field(ge=1)
    dead_zone: float = Field(ge=0, lt=1)
    cap: float = Field(gt=0)


class Gate(_S):
    floor: float = Field(ge=0, le=1)
    lo: float = Field(ge=0, le=1)
    hi: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _order(self) -> Gate:
        if self.lo >= self.hi:
            raise ValueError("gate: lo must be below hi")
        return self


class Segments(_S):
    shares: dict[str, float | None]
    mood_cap: float = Field(ge=0)
    split_gap: float = Field(gt=0)

    @model_validator(mode="after")
    def _shares(self) -> Segments:
        given = [v for v in self.shares.values() if v is not None]
        if any(v < 0 for v in given) or sum(given) > 1 + 1e-9:
            raise ValueError("segments.shares: each ≥ 0 and together at most 1")
        return self


class Disagreement(_S):
    rating: float = Field(ge=0)
    hit: float = Field(ge=0)


class Similar(_S):
    each: int = Field(ge=1)
    tail: float = Field(gt=0, le=0.5)
    weights: dict[Literal["archetype", "genre", "hero_scale", "themes", "runtime"], float]
    min_similarity: float = Field(ge=0, le=1)
    runtime_scale: float = Field(gt=0)
    hero_scale_log: float = Field(gt=0)


class Notes(_S):
    min_points: float = Field(ge=0)
    max_items: int = Field(ge=1)


class Fit(_S):
    min_films: int = Field(ge=5)
    ridge_films: float = Field(ge=0)
    accept_mae: float = Field(ge=0)
    accept_log_loss: float = Field(ge=0)
    hype_bootstrap: int = Field(ge=100)
    seed: int


class Source(_S):
    snapshots: str = Field(pattern=r"^[a-z_][a-z0-9_]*$")
    videos: str = Field(pattern=r"^[a-z_][a-z0-9_]*$")


class PersonaRatingTaxonomy(_S):
    version: str
    weights: Weights
    max_weight: float = Field(gt=0)
    craft: Craft
    points: Points
    taste: Taste
    aspects: dict[str, Aspect]
    improvement_topics: dict[str, str]
    rerank: tuple[float, float]
    support: Support
    image_break_cap: float = Field(gt=0)
    themes: Themes
    cross_language: NetTerm
    buzz: Buzz
    context_cap: float = Field(gt=0)
    hype: Hype
    gate: Gate
    segments: Segments
    disagreement: Disagreement
    interval_k: float = Field(gt=0)
    similar: Similar
    notes: Notes
    fit: Fit
    source: Source

    @model_validator(mode="after")
    def _check(self) -> PersonaRatingTaxonomy:
        from amm.taxonomy.archetypes import load_archetypes
        from amm.taxonomy.personas import load_personas

        tax = load_personas()
        if set(self.segments.shares) != {s.id for s in tax.segments}:
            raise ValueError("segments.shares must name every personas.yaml segment")
        themes = {t.id for t in tax.themes}
        used = {k for m in self.themes.archetypes.values() for k in m}
        used |= set(self.themes.certification.values()) | set(self.themes.keyword_themes)
        if used - themes:
            raise ValueError(f"themes: unknown ids {sorted(used - themes)}")
        if bad := set(self.themes.archetypes) - set(load_archetypes().ids):
            raise ValueError(f"themes.archetypes: unknown archetypes {sorted(bad)}")
        if bad := set(self.improvement_topics.values()) - set(self.aspects):
            raise ValueError(f"improvement_topics: unknown topics {sorted(bad)}")
        if self.rerank[0] > self.rerank[1]:
            raise ValueError("rerank must be [low, high]")
        return self


def persona_rating_hash() -> str:
    return hashlib.sha256(RATING_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> PersonaRatingTaxonomy:
    return PersonaRatingTaxonomy.model_validate(yaml.safe_load(RATING_FILE.read_text("utf-8")))


def load_persona_rating() -> PersonaRatingTaxonomy:
    return _load(persona_rating_hash())
