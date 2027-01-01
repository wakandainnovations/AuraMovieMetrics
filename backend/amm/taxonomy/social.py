"""Social validation taxonomy (social.yaml, P18): source mapping, matching, weights, sentiment and
emotion lexicons, linking thresholds, comparison levels and tuner settings.

Validated at load: every table / column name is a plain SQL identifier (they are interpolated
into read-only queries), emotion families exist in emotions.yaml, ranges are ordered.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SOCIAL_FILE = Path(__file__).with_name("social.yaml")
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def ident(name: str) -> str:
    """A SQL identifier from the YAML, quoted. Refuses anything that is not a plain name."""
    if not _IDENT.match(name):
        raise ValueError(f"not a plain SQL identifier: {name!r}")
    return f'"{name}"'


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_ident(v: str | None) -> str | None:
    if v is not None and not _IDENT.match(v):
        raise ValueError(f"not a plain SQL identifier: {v!r}")
    return v


class PlatformSource(_S):
    table: str
    kind: Literal["post", "comment"]
    id: str
    text: list[str]
    time: str
    author: str | None = None
    permalink: str | None = None
    language: str | None = None
    intent: str | None = None
    author_type: str | None = None
    promo: str | None = None
    repost: str | None = None
    video_id: str | None = None
    video_title: str | None = None
    engagement: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _idents(self) -> PlatformSource:
        for v in (
            self.table,
            self.id,
            self.time,
            self.author,
            self.permalink,
            self.language,
            self.intent,
            self.author_type,
            self.promo,
            self.repost,
            self.video_id,
            self.video_title,
            *self.text,
            *self.engagement.values(),
        ):
            _check_ident(v)
        return self


class VideoSource(_S):
    table: str
    id: str
    video_id: str
    title: str
    channel: str
    time: str
    permalink: str
    engagement: dict[str, str]

    @model_validator(mode="after")
    def _idents(self) -> VideoSource:
        for v in (
            self.table,
            self.id,
            self.video_id,
            self.title,
            self.channel,
            self.time,
            self.permalink,
            *self.engagement.values(),
        ):
            _check_ident(v)
        return self


class TableRef(_S):
    table: str
    entities: str | None = None

    @model_validator(mode="after")
    def _idents(self) -> TableRef:
        _check_ident(self.table)
        _check_ident(self.entities)
        return self


class Source(_S):
    schema_: str = Field(alias="schema")
    window_days_before: int = Field(ge=0)
    window_days_after: int = Field(ge=0)
    max_posts: int = Field(ge=1)
    exclude_author_types: list[str]
    platforms: dict[str, PlatformSource]
    videos: VideoSource
    mentions: TableRef
    mention_platforms: dict[str, str]
    rescores: TableRef
    feedback: TableRef
    releases: TableRef
    entities: TableRef
    keywords: TableRef

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @field_validator("schema_")
    @classmethod
    def _schema(cls, v: str) -> str:
        _check_ident(v)
        return v

    @model_validator(mode="after")
    def _platforms(self) -> Source:
        bad = set(self.mention_platforms.values()) - set(self.platforms)
        if bad:
            raise ValueError(f"mention_platforms name unknown platforms: {sorted(bad)}")
        return self


class Match(_S):
    tmdb_confidence: float = Field(gt=0, le=1)
    title_min: float = Field(ge=0, le=100)
    year_tolerance: int = Field(ge=0)
    year_bonus: float = Field(ge=0)
    year_penalty: float = Field(ge=0)
    auto_accept: float = Field(gt=0, le=1)
    part_confidence: float = Field(ge=0, le=1)
    title_noise: list[str]


class Fold(_S):
    strip_diacritics: bool
    collapse_repeats: bool
    rules: list[tuple[str, str]]
    drop_final_vowels: bool
    drop_inner_i: bool


class Engagement(_S):
    likes: float = Field(ge=0)
    comments: float = Field(ge=0)
    shares: float = Field(ge=0)
    views: float = Field(ge=0)
    cap: float = Field(gt=0)


class Weights(_S):
    intent: dict[str, float]
    default: float = Field(ge=0, le=1)
    promo: float = Field(ge=0, le=1)
    repost: float = Field(ge=0, le=1)
    rescored_irrelevant: float = Field(ge=0, le=1)
    engagement: Engagement


class Sentiment(_S):
    labels: dict[str, int]
    analyser_confidence: float = Field(gt=0, le=1)
    lexicon_confidence: float = Field(gt=0, le=1)
    lexicon_min_hits: int = Field(ge=1)
    shrink_k: float = Field(ge=0)
    positive: list[str]
    negative: list[str]
    negators: list[str]
    intensifiers: list[str]


class SongLink(_S):
    title_min: float
    lyric_min: float
    min_quote_words: int = Field(ge=1)
    video_title_min: float
    video_lyric_min: float
    min_title_chars: int = Field(ge=1)


class DialogueLink(_S):
    min: float
    min_words: int = Field(ge=1)
    min_chars: int = Field(ge=1)
    min_impact: float = Field(ge=0, le=1)
    max_lines: int = Field(ge=1)


class CharacterLink(_S):
    name_min: float
    min_chars: int = Field(ge=2)


class TimestampLink(_S):
    pattern: str
    max_s: float = Field(gt=0)
    song_confidence: float = Field(gt=0, le=1)
    trailer_confidence: float = Field(gt=0, le=1)
    trailer_words: list[str]

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, v: str) -> str:
        re.compile(v)
        return v


class EmbeddingLink(_S):
    backend: Literal["auto", "minilm", "tfidf"]
    model: str
    min_cos: dict[Literal["minilm", "tfidf"], float]
    min_z: float
    min_margin: float = Field(ge=0)
    min_words: int = Field(ge=1)
    top_k: int = Field(ge=1)
    min_scene_s: float = Field(default=1.0, ge=0)
    exclude_regions: list[str] = Field(default_factory=list)


class Ambiguous(_S):
    margin: float = Field(ge=0)
    band: tuple[float, float]

    @model_validator(mode="after")
    def _ordered(self) -> Ambiguous:
        if not self.band[0] < self.band[1]:
            raise ValueError("link.ambiguous.band must be [low, high]")
        return self


class LlmLink(_S):
    batch_size: int = Field(ge=1)
    max_posts: int = Field(ge=0)
    max_usd: float = Field(ge=0)
    accept: float = Field(ge=0, le=1)


class VisualCues(_S):
    bw_saturation_max: float = Field(ge=0, le=1)
    bw_words: str
    require_match: bool = True

    @property
    def bw_terms(self) -> list[str]:
        return [t.strip().lower() for t in self.bw_words.split(",") if t.strip()]


class Link(_S):
    movie_confidence: float = Field(gt=0, le=1)
    min_confidence: float = Field(ge=0, le=1)
    max_links_per_post: int = Field(ge=1)
    song: SongLink
    dialogue: DialogueLink
    character: CharacterLink
    timestamp: TimestampLink
    embedding: EmbeddingLink
    ambiguous: Ambiguous
    llm: LlmLink
    segments: dict[str, list[str]]
    aspect_categories: dict[str, str]
    aspect_confidence: float = Field(gt=0, le=1)
    feedback: dict[str, str]
    feedback_confidence: float = Field(gt=0, le=1)
    climax_types: list[str]
    interval_types: list[str]
    climax_share: float = Field(gt=0, lt=1)
    interval_window_s: float = Field(gt=0)
    visual_cues: VisualCues


class TimeProfile(_S):
    days_before: int = Field(ge=0)
    days_after: int = Field(ge=0)
    phases: dict[str, tuple[int, int]]


class LevelMetric(_S):
    metric: str
    predicted: str
    observed: Literal["approval", "buzz", "readme_score"]


class Compare(_S):
    min_posts: float = Field(ge=1)
    min_targets: int = Field(ge=2)
    calibration_bins: int = Field(ge=2)
    misses: int = Field(ge=1)
    sample_posts: int = Field(ge=0)
    levels: dict[str, list[LevelMetric]]
    segment_predictors: dict[str, str]


class TuneKind(_S):
    targets: list[Literal["approval", "buzz", "rating"]]
    min_samples: int | None = None


class Tune(_S):
    min_samples: int = Field(ge=3)
    l2: float = Field(ge=0)
    max_weight_ratio: float = Field(gt=1)
    accept_gain: float = Field(ge=0)
    annotation_weight: float = Field(gt=0)
    kinds: dict[str, TuneKind]


class SocialTaxonomy(_S):
    version: str
    source: Source
    match: Match
    fold: Fold
    weights: Weights
    sentiment: Sentiment
    emotions: dict[str, list[str]]
    link: Link
    time_profile: TimeProfile
    compare: Compare
    tune: Tune

    @model_validator(mode="after")
    def _families(self) -> SocialTaxonomy:
        from amm.taxonomy.loader import load_emotions

        fams = {f.id for f in load_emotions().families}
        bad = set(self.emotions) - fams
        if bad:
            raise ValueError(f"social.yaml emotions: unknown families {sorted(bad)}")
        return self


def social_hash() -> str:
    return hashlib.sha256(SOCIAL_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> SocialTaxonomy:
    data = yaml.safe_load(SOCIAL_FILE.read_text("utf-8"))
    return SocialTaxonomy.model_validate(data)


def load_social() -> SocialTaxonomy:
    return _load(social_hash())
