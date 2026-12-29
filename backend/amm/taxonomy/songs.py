"""Songs taxonomy (songs.yaml, P15): song types, sub-score criteria, placement and virality.

Validated at load: song-type ids, the scene types they map from (scene_types.yaml), every
criterion's signal (amm.services.song_scores.SIGNALS) and every virality feature
(amm.services.song_scores.VIRALITY_FEATURES), and that each `explain.fix` key is a criterion.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from amm.taxonomy.audience import Criterion

SONGS_FILE = Path(__file__).with_name("songs.yaml")
SUBSCORES = ("audio", "lyrics", "video", "placement")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SongType(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    scene_types: list[str] = []
    description: str


class SubScore(_Strict):
    label: str
    criteria: list[Criterion] = Field(min_length=1)


class Placement(_Strict):
    before_s: float = Field(gt=0)
    after_s: float = Field(gt=0)
    risk_weights: dict[Literal["drop", "fall", "length"], float]
    fall_scale: float = Field(gt=0)
    long_song_s: float = Field(gt=0)


class Virality(_Strict):
    streaming: dict[str, float] = Field(min_length=1)
    reels: dict[str, float] = Field(min_length=1)
    blend: dict[Literal["streaming", "reels"], float]


class Explain(_Strict):
    works_at: float = Field(ge=0, le=1)
    fix_at: float = Field(ge=0, le=1)
    max_points: int = Field(ge=1)
    fix: dict[str, str]


class SongsTaxonomy(_Strict):
    version: str
    benchmark: dict[str, object]
    song_types: list[SongType] = Field(min_length=1)
    overall_weights: dict[Literal["audio", "lyrics", "video", "placement"], float]
    background_skips: list[str] = []
    lyrics_heard: tuple[float, float]
    subscores: dict[Literal["audio", "lyrics", "video", "placement"], SubScore]
    placement: Placement
    virality: Virality
    explain: Explain

    @model_validator(mode="after")
    def _check(self) -> SongsTaxonomy:
        from amm.services.song_scores import SIGNALS, VIRALITY_FEATURES
        from amm.taxonomy.loader import load_scene_types

        ids = [t.id for t in self.song_types]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate song type ids")
        if "other" not in ids or "background" not in ids:
            raise ValueError("song types must include 'background' and 'other'")
        scene_ids = {t.id for t in load_scene_types().scene_types}
        for t in self.song_types:
            bad = set(t.scene_types) - scene_ids
            if bad:
                raise ValueError(f"song type {t.id}: unknown scene types {sorted(bad)}")
        if set(self.subscores) != set(SUBSCORES):
            raise ValueError(f"subscores must be exactly {SUBSCORES}")
        crit_ids: set[str] = set()
        for name, sub in self.subscores.items():
            for c in sub.criteria:
                if c.signal not in SIGNALS:
                    raise ValueError(f"{name}.{c.id}: unknown song signal {c.signal!r}")
                if c.id in crit_ids:
                    raise ValueError(f"criterion id {c.id!r} used twice")
                crit_ids.add(c.id)
        for ch in ("streaming", "reels"):
            bad = set(getattr(self.virality, ch)) - set(VIRALITY_FEATURES)
            if bad:
                raise ValueError(f"virality.{ch}: unknown features {sorted(bad)}")
        bad = set(self.background_skips) - crit_ids
        if bad:
            raise ValueError(f"background_skips: unknown criteria {sorted(bad)}")
        if not 0 <= self.lyrics_heard[0] < self.lyrics_heard[1] <= 1:
            raise ValueError("lyrics_heard must be [lo, hi] with 0 <= lo < hi <= 1")
        bad = set(self.explain.fix) - crit_ids
        if bad:
            raise ValueError(f"explain.fix: unknown criteria {sorted(bad)}")
        return self

    @property
    def type_ids(self) -> list[str]:
        return [t.id for t in self.song_types]

    def type_for_scene(self, scene_type: str) -> str | None:
        for t in self.song_types:
            if scene_type in t.scene_types:
                return t.id
        return None


def songs_hash() -> str:
    return hashlib.sha256(SONGS_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(h: str) -> SongsTaxonomy:
    return SongsTaxonomy.model_validate(yaml.safe_load(SONGS_FILE.read_text()))


def load_songs() -> SongsTaxonomy:
    return _load(songs_hash())
