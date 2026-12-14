"""Load and validate taxonomy YAML. Validation runs on load, so a bad edit fails fast (and in
tests) instead of silently producing wrong labels."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

TAXONOMY_DIR = Path(__file__).resolve().parent
_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class TaxonomyError(ValueError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_id(v: str) -> str:
    if not _ID.match(v):
        raise ValueError(f"id {v!r} must be snake_case")
    return v


def _check_unique(ids: list[str], what: str) -> None:
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate {what}: {dupes}")


class EmotionFamily(_Strict):
    id: str
    label: str
    description: str | None = None
    color: str
    color_light: str
    scope: Literal["both", "audience"]
    valence: float = Field(ge=-1, le=1)
    arousal: float = Field(ge=0, le=1)
    nuances: list[str] = Field(min_length=1)

    _id = field_validator("id")(_check_id)

    @field_validator("color", "color_light")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not _HEX.match(v):
            raise ValueError(f"color {v!r} must be #RRGGBB")
        return v

    @field_validator("nuances")
    @classmethod
    def _nuances(cls, v: list[str]) -> list[str]:
        for n in v:
            _check_id(n)
        _check_unique(v, "nuances")
        return v


class EmotionTaxonomy(_Strict):
    version: str
    reading_sources: list[str]
    intensity_range: tuple[int, int]
    families: list[EmotionFamily] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> EmotionTaxonomy:
        if not _SEMVER.match(self.version):
            raise ValueError("version must be MAJOR.MINOR.PATCH")
        _check_unique([f.id for f in self.families], "family ids")
        # nuance ids are globally unique so a reading can name a nuance alone
        _check_unique([n for f in self.families for n in f.nuances], "nuance ids across families")
        if self.intensity_range != (0, 100):
            raise ValueError("intensity_range must be [0, 100]")
        return self

    @property
    def family_ids(self) -> list[str]:
        return [f.id for f in self.families]

    def family(self, family_id: str) -> EmotionFamily:
        for f in self.families:
            if f.id == family_id:
                return f
        raise KeyError(family_id)

    def family_of(self, nuance: str) -> str:
        for f in self.families:
            if nuance in f.nuances:
                return f.id
        raise KeyError(nuance)

    def expressed_families(self) -> list[str]:
        return [f.id for f in self.families if f.scope == "both"]


class Labeled(_Strict):
    id: str
    label: str

    _id = field_validator("id")(_check_id)


class SceneType(Labeled):
    group: str


class SceneTypeTaxonomy(_Strict):
    version: str
    groups: list[Labeled]
    scene_types: list[SceneType] = Field(min_length=1)
    genres: list[Labeled] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> SceneTypeTaxonomy:
        if not _SEMVER.match(self.version):
            raise ValueError("version must be MAJOR.MINOR.PATCH")
        _check_unique([g.id for g in self.groups], "group ids")
        _check_unique([s.id for s in self.scene_types], "scene type ids")
        _check_unique([g.id for g in self.genres], "genre ids")
        groups = {g.id for g in self.groups}
        unknown = sorted({s.group for s in self.scene_types} - groups)
        if unknown:
            raise ValueError(f"scene types reference unknown groups: {unknown}")
        return self

    @property
    def scene_type_ids(self) -> list[str]:
        return [s.id for s in self.scene_types]

    @property
    def genre_ids(self) -> list[str]:
        return [g.id for g in self.genres]


def _load_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise TaxonomyError(f"{path.name}: {exc}") from exc


def load_emotions_from(path: Path) -> EmotionTaxonomy:
    try:
        return EmotionTaxonomy.model_validate(_load_yaml(path))
    except ValidationError as exc:
        raise TaxonomyError(f"{path.name}: {exc}") from exc


def load_scene_types_from(path: Path) -> SceneTypeTaxonomy:
    try:
        return SceneTypeTaxonomy.model_validate(_load_yaml(path))
    except ValidationError as exc:
        raise TaxonomyError(f"{path.name}: {exc}") from exc


@lru_cache
def load_emotions() -> EmotionTaxonomy:
    return load_emotions_from(TAXONOMY_DIR / "emotions.yaml")


@lru_cache
def load_scene_types() -> SceneTypeTaxonomy:
    return load_scene_types_from(TAXONOMY_DIR / "scene_types.yaml")
