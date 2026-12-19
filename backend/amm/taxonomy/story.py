"""Story vocabularies (story.yaml) for the P13 LLM stages, validated at load."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

STORY_FILE = Path(__file__).with_name("story.yaml")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Term(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    description: str | None = None


class KeySegment(Term):
    single: bool


class StoryTaxonomy(_Strict):
    version: str
    narrative_functions: list[Term] = Field(min_length=1)
    dialogue_impacts: list[Term] = Field(min_length=1)
    tonalities: list[Term] = Field(min_length=1)
    story_roles: list[Term] = Field(min_length=1)
    key_segments: list[KeySegment] = Field(min_length=1)
    bgm_theme_roles: list[Term] = Field(min_length=1)
    narrative_acts: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> StoryTaxonomy:
        for name in (
            "narrative_functions",
            "dialogue_impacts",
            "tonalities",
            "story_roles",
            "key_segments",
            "bgm_theme_roles",
        ):
            ids = [t.id for t in getattr(self, name)]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate ids in {name}")
        return self

    def ids(self, name: str) -> list[str]:
        return [t.id for t in getattr(self, name)]


def story_hash() -> str:
    return hashlib.sha256(STORY_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(h: str) -> StoryTaxonomy:
    return StoryTaxonomy.model_validate(yaml.safe_load(STORY_FILE.read_text("utf-8")))


def load_story() -> StoryTaxonomy:
    return _load(story_hash())
