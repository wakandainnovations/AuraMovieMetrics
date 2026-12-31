"""Whole-film judgement taxonomy (judgement.yaml): the aspects a viewer judges, their criteria and
what a score means."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

JUDGEMENT_FILE = Path(__file__).with_name("judgement.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Criterion(_S):
    weight: float = Field(gt=0)
    label: str
    ask: str


class Needs(_S):
    """What a film must have for an aspect to be judged."""

    types: list[str] = []
    min_minutes: float = Field(default=0.0, ge=0)
    roles: list[str] = []

    @model_validator(mode="after")
    def _one(self) -> Needs:
        if bool(self.types) == bool(self.roles):
            raise ValueError("needs: give either scene types or story roles")
        return self


class Aspect(_S):
    label: str
    frames: bool = False  # judged in a call of its own that sees frames of the key scenes
    half: bool = False  # about one half of the film, judged in a call that knows the break
    needs: Needs | None = None  # judged only in films that have it
    criteria: dict[str, Criterion] = Field(min_length=2)


class JudgementTaxonomy(_S):
    version: str
    anchors: list[tuple[float, str]] = Field(min_length=3)
    max_scenes: int = Field(ge=1)
    min_confidence: float = Field(ge=0, le=1)
    aspects: dict[str, Aspect] = Field(min_length=1)

    def part(self, frames: bool, half: bool = False) -> JudgementTaxonomy:
        """Only the aspects of one call: with or without frames, or about the halves."""
        keep = {k: a for k, a in self.aspects.items() if (a.frames, a.half) == (frames, half)}
        return self.model_copy(update={"aspects": keep})

    def without(self, names: Iterable[str]) -> JudgementTaxonomy:
        drop = set(names)
        keep = {k: a for k, a in self.aspects.items() if k not in drop}
        return self.model_copy(update={"aspects": keep})


@lru_cache
def load_judgement() -> JudgementTaxonomy:
    from amm.taxonomy.loader import load_scene_types
    from amm.taxonomy.story import load_story

    tx = JudgementTaxonomy.model_validate(yaml.safe_load(JUDGEMENT_FILE.read_text()))
    types = {t.id for t in load_scene_types().scene_types}
    roles = {r.id for r in load_story().story_roles}
    for name, a in tx.aspects.items():
        if a.needs and (bad := {*a.needs.types} - types | {*a.needs.roles} - roles):
            raise ValueError(f"judgement.yaml: {name} needs unknown {sorted(bad)}")
    return tx


def judgement_hash() -> str:
    return hashlib.sha256(JUDGEMENT_FILE.read_bytes()).hexdigest()[:16]
