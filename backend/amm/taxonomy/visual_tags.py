"""`visual_tags.yaml`: the SigLIP zero-shot tag bank (P12) and the visual-mood mapping.

Validated on load: snake_case ids, unique tags across groups (a tag id is global, e.g. `fire`),
known group modes, and every mood / cue family must be an emotion family in `emotions.yaml`
(or `neutral`). The file hash is part of the visual stages' fingerprints.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from amm.taxonomy.loader import TaxonomyError, _check_id, load_emotions

VISUAL_TAGS_FILE = Path(__file__).resolve().parent / "visual_tags.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Tag(_Strict):
    label: str
    prompts: list[str] = Field(min_length=1)
    threshold: float | None = Field(default=None, gt=0, lt=1)
    fallback: bool = False  # a catch-all ("an indoor room"): soaks up share, never the answer
    ui: bool = True


class Group(_Strict):
    label: str
    mode: Literal["single", "multi"]
    temperature: float = Field(default=1.0, gt=0)
    min_share: float = Field(default=0.3, ge=0, le=1)
    prior_alpha: float = Field(default=0.0, ge=0, le=1)
    threshold: float = Field(default=0.01, gt=0, lt=1)
    min_z: float = 2.0
    tags: dict[str, Tag] = Field(min_length=2)

    @field_validator("tags")
    @classmethod
    def _ids(cls, v: dict[str, Tag]) -> dict[str, Tag]:
        for k in v:
            _check_id(k)
        return v

    def threshold_of(self, tag: str) -> float:
        t = self.tags[tag].threshold
        return self.threshold if t is None else t


class Cue(_Strict):
    weight: float = Field(ge=0)
    families: dict[str, float]


class Cues(_Strict):
    low_key: Cue
    high_key: Cue
    warm_saturated: Cue
    cool_desaturated: Cue
    hero_shot: Cue
    high_motion: Cue
    tags: dict[str, dict[str, float]]
    tag_weight: float = Field(ge=0)

    def items(self) -> dict[str, Cue]:
        return {
            k: getattr(self, k)
            for k in (
                "low_key",
                "high_key",
                "warm_saturated",
                "cool_desaturated",
                "hero_shot",
                "high_motion",
            )
        }


class VisualTagBank(_Strict):
    version: str
    groups: dict[str, Group]
    mood_families: dict[str, dict[str, float]]
    cues: Cues

    @model_validator(mode="after")
    def _consistent(self) -> VisualTagBank:
        seen: dict[str, str] = {}
        for g, grp in self.groups.items():
            _check_id(g)
            for t in grp.tags:
                if t in seen:
                    raise ValueError(f"tag {t!r} is in both {seen[t]!r} and {g!r}")
                seen[t] = g
        if "mood" not in self.groups or self.groups["mood"].mode != "single":
            raise ValueError("a single-choice 'mood' group is required")
        fams = {f.id for f in load_emotions().families} | {"neutral"}
        missing = set(self.groups["mood"].tags) - set(self.mood_families)
        if missing:
            raise ValueError(f"mood tags without mood_families: {sorted(missing)}")
        spreads = [
            *self.mood_families.values(),
            *(c.families for c in self.cues.items().values()),
            *self.cues.tags.values(),
        ]
        bad = sorted({f for s in spreads for f in s if f not in fams})
        if bad:
            raise ValueError(f"unknown emotion families: {bad}")
        unknown_tags = sorted(t for t in self.cues.tags if t not in seen)
        if unknown_tags:
            raise ValueError(f"cues.tags not in the bank: {unknown_tags}")
        return self

    def group_of(self, tag: str) -> str:
        for g, grp in self.groups.items():
            if tag in grp.tags:
                return g
        raise KeyError(tag)

    def label(self, tag: str) -> str:
        return self.groups[self.group_of(tag)].tags[tag].label


@lru_cache(maxsize=4)
def _load(digest: str) -> VisualTagBank:
    try:
        return VisualTagBank.model_validate(yaml.safe_load(VISUAL_TAGS_FILE.read_text("utf-8")))
    except (ValidationError, yaml.YAMLError) as exc:
        raise TaxonomyError(f"visual_tags.yaml: {exc}") from exc


def visual_tags_hash() -> str:
    return hashlib.sha256(VISUAL_TAGS_FILE.read_bytes()).hexdigest()[:16]


def load_visual_tags() -> VisualTagBank:
    """Cached per file content, so an edited file is picked up by a long-running worker."""
    return _load(visual_tags_hash())
