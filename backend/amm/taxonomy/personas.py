"""Audience persona taxonomy (personas.yaml, P23): sources, window, truth order, minimum counts,
the genuine-post filter, personas (composites weighted by market size), sub-audiences, people
aliases, fan-war / bombing thresholds, trait settings, sensitive themes and the LLM settings.

Validated at load: table / column names are plain SQL identifiers (they are interpolated into
read-only queries), persona and segment ids are unique, a composite only names languages it
pools, every region is one of `regions`, and ranges are ordered.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PERSONAS_FILE = Path(__file__).with_name("personas.yaml")
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_ID = re.compile(r"^[a-z][a-z0-9_]*$")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _ident(v: str) -> str:
    if not _IDENT.match(v):
        raise ValueError(f"not a plain SQL identifier: {v!r}")
    return v


class Source(_S):
    schema_: str = Field(alias="schema")
    films: str
    cast: str
    post_columns: dict[Literal["region", "topic", "category"], str]
    author_id: dict[str, str]
    word_count_min_text: int = Field(ge=0)

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="after")
    def _idents(self) -> Source:
        for v in (self.schema_, self.films, self.cast, *self.post_columns.values()):
            _ident(v)
        for v in self.author_id.values():
            _ident(v)
        return self


class Recency(_S):
    half_life_months: float = Field(gt=0)
    trend_months: int = Field(ge=1)


class Truth(_S):
    min_rating_range: int = Field(ge=0)
    hit_values: dict[str, float]

    @field_validator("hit_values")
    @classmethod
    def _range(cls, v: dict[str, float]) -> dict[str, float]:
        if not {"hit", "avg", "flop"} <= set(v) or any(not 0 <= x <= 1 for x in v.values()):
            raise ValueError("hit_values needs hit / avg / flop in 0..1")
        return v


class MinCounts(_S):
    films: int = Field(ge=1)
    person_films: int = Field(ge=1)
    supporting_films: int = Field(ge=1)
    posts: int = Field(ge=1)
    person_posts: int = Field(ge=1)
    supporting_posts: int = Field(ge=1)
    theme_posts: int = Field(ge=1)
    emotion_posts: int = Field(ge=1)
    segment_posts: int = Field(ge=1)
    cross_language_posts: int = Field(ge=1)
    persona_films: int = Field(ge=1)
    top_person_films: int = Field(ge=1)
    top_person_posts: int = Field(ge=1)


class Shrinkage(_S):
    films_k: float = Field(ge=0)
    posts_k: float = Field(ge=0)


class Genuine(_S):
    drop_categories: list[str]
    fan_intents: list[str]
    fan_author_types: list[str]
    exclude_intents: list[str]
    exclude_author_types: list[str]
    exclude_promotional: bool
    opinion_intents: list[str]
    opinion_author_types: list[str]


class Persona(_S):
    id: str
    label: str
    enabled: bool
    languages: list[str] = Field(min_length=1)
    regions: list[str]
    composite: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError(f"persona id must be lower_snake: {v!r}")
        return v

    @property
    def home_regions(self) -> list[str]:
        return [r for r in self.regions if r != "diaspora_international"]


class Rule(_S):
    platforms: list[str] = Field(default_factory=list)
    author_types: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    min_words: int = 0
    keywords: list[str] = Field(default_factory=list)
    llm_tags: list[str] = Field(default_factory=list)
    min_author_fan_share: float | None = Field(default=None, ge=0, le=1)


class Segment(_S):
    id: str
    label: str
    description: str
    min_posts: int = Field(ge=1)
    rules: list[Rule] = Field(min_length=1)


class People(_S):
    entity_roles: list[Literal["lead_1", "lead_2", "director", "music_director"]]
    min_name_chars: int = Field(ge=2)
    ambiguous_single_names: list[str]
    aliases: dict[str, str]


class RoleFlag(_S):
    min_films: int = Field(ge=1)
    min_supporting_share: float | None = Field(default=None, ge=0, le=1)
    min_comedy_share: float | None = Field(default=None, ge=0, le=1)


class Supporting(_S):
    min_billing: int = Field(ge=2)
    character_actor: RoleFlag
    comedian: RoleFlag


class Capture(_S):
    every_hours: float = Field(gt=0, le=24 * 27)  # must run well inside the 28-day text life


class FanWar(_S):
    min_fan_posts: int = Field(ge=1)
    negative_max_polarity: float = Field(le=0)
    film_level: bool = True
    max_fandoms: int = Field(ge=1)


class Bursts(_S):
    window_hours: float = Field(gt=0)
    min_cluster: int = Field(ge=2)
    similarity: float = Field(gt=0, le=1)
    low_history_max_posts: int = Field(ge=1)
    low_history_share: float = Field(ge=0, le=1)
    min_words: int = Field(ge=1)


class RatingBombing(_S):
    residual: float = Field(gt=0)
    vote_band_factor: float = Field(ge=1)
    weight: float = Field(ge=0, le=1)
    sentiment_slope: float = Field(ge=0)
    min_posts_for_sentiment: int = Field(ge=1)


class Clash(_S):
    days: int = Field(ge=1)
    min_budget_usd: float = Field(ge=0)
    min_screens: int = Field(ge=0)


class Traits(_S):
    top_n: int = Field(ge=1)
    table_rows: int = Field(ge=1)
    min_genre_pair_films: int = Field(ge=2)
    disagreement_z: float = Field(ge=0)
    support_weights: dict[Literal["rating", "hit", "sentiment"], float]
    diff_rating: float = Field(gt=0)
    diff_hit: float = Field(gt=0)
    diff_support_pct: float = Field(gt=0)
    diff_sentiment: float = Field(gt=0)
    split_min_gap: float = Field(gt=0)
    examples: int = Field(ge=0)
    runtime_bands: list[tuple[float, float, str]]
    festival_event_types: list[str]
    clash: Clash
    theme_reward_gap: float = Field(ge=0)

    @field_validator("runtime_bands")
    @classmethod
    def _bands(cls, v: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
        for lo, hi, _ in v:
            if lo >= hi:
                raise ValueError("runtime_bands: each band needs lo < hi")
        return v


class Theme(_S):
    id: str
    label: str
    keywords: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    certificates: list[str] = Field(default_factory=list)


class LLMCfg(_S):
    provider: Literal["auto", "claude", "ollama", "fixture", "none"]
    tag_batch: int = Field(ge=1, le=200)
    tag_max_posts: int = Field(ge=0)
    tag_min_chars: int = Field(ge=0)
    budget_usd: float = Field(ge=0)
    profile: bool
    fixtures: str | None = None


class PersonaTaxonomy(_S):
    version: str
    source: Source
    window_years: int = Field(ge=1, le=20)
    cadence: Literal["monthly"]
    recency: Recency
    truth: Truth
    min_counts: MinCounts
    shrinkage: Shrinkage
    genuine: Genuine
    regions: list[str]
    region_aliases: dict[str, list[str]]
    unknown_regions: list[str]
    language_market_size: dict[str, float]
    personas: list[Persona]
    segments: list[Segment]
    people: People
    supporting: Supporting
    capture: Capture
    fan_war: FanWar
    bursts: Bursts
    rating_bombing: RatingBombing
    traits: Traits
    themes: list[Theme]
    llm: LLMCfg

    @model_validator(mode="after")
    def _check(self) -> PersonaTaxonomy:
        ids = [p.id for p in self.personas]
        if len(ids) != len(set(ids)):
            raise ValueError("personas.yaml: duplicate persona ids")
        segs = [s.id for s in self.segments]
        if len(segs) != len(set(segs)) or "all" in segs:
            raise ValueError("personas.yaml: segment ids must be unique and not 'all'")
        regions = set(self.regions)
        for p in self.personas:
            bad = set(p.regions) - regions
            if bad:
                raise ValueError(f"persona {p.id}: unknown regions {sorted(bad)}")
            if p.composite and not set(p.composite) <= set(p.languages):
                raise ValueError(f"persona {p.id}: composite names a language it does not pool")
        for r in self.region_aliases:
            if r not in regions:
                raise ValueError(f"region_aliases: unknown region {r!r}")
        for s in self.segments:
            for rule in s.rules:
                if set(rule.regions) - regions:
                    raise ValueError(f"segment {s.id}: unknown region")
        if any(v < 0 for v in self.language_market_size.values()):
            raise ValueError("language_market_size: weights must be ≥ 0")
        return self

    # ----------------------------------------------------------------------------------------
    def persona(self, pid: str) -> Persona:
        for p in self.personas:
            if p.id == pid:
                return p
        raise KeyError(pid)

    @property
    def enabled(self) -> list[Persona]:
        return [p for p in self.personas if p.enabled]

    def segment(self, sid: str) -> Segment:
        for s in self.segments:
            if s.id == sid:
                return s
        raise KeyError(sid)

    def region(self, raw: str | None) -> str | None:
        """A classifier region in canonical form; None for missing / unknown / irrelevant."""
        if not raw:
            return None
        r = raw.strip().lower()
        if r in self.regions:
            return r
        for canon, alts in self.region_aliases.items():
            if r in alts:
                return canon
        return None

    def language_weights(self, persona: Persona) -> dict[str, float]:
        """Composite weights (sum 1): market sizes, equal when any is missing or all are 0."""
        langs = persona.composite or persona.languages
        sizes = [self.language_market_size.get(lang) for lang in langs]
        if any(s is None for s in sizes) or not sum(s or 0 for s in sizes):
            return {lang: 1 / len(langs) for lang in langs}
        tot = sum(s or 0 for s in sizes)
        return {lang: (s or 0) / tot for lang, s in zip(langs, sizes, strict=True)}


def personas_hash() -> str:
    return hashlib.sha256(PERSONAS_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> PersonaTaxonomy:
    return PersonaTaxonomy.model_validate(yaml.safe_load(PERSONAS_FILE.read_text("utf-8")))


def load_personas() -> PersonaTaxonomy:
    return _load(personas_hash())
