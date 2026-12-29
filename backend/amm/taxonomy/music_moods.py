"""Which music moods go with which audience feelings (music_moods.yaml), for `bgm_fit`."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, model_validator

MOODS_FILE = Path(__file__).with_name("music_moods.yaml")


class MusicMoods(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    not_in_music: list[str]
    related: list[tuple[str, str, float]]

    @model_validator(mode="after")
    def _check(self) -> MusicMoods:
        seen: set[frozenset[str]] = set()
        for a, b, v in self.related:
            pair = frozenset((a, b))
            if a == b or pair in seen:
                raise ValueError(f"related: {a} / {b} is listed twice or pairs a mood with itself")
            if not 0 < v < 1:
                raise ValueError(f"related: {a} / {b} must be between 0 and 1")
            if pair & set(self.not_in_music):
                raise ValueError(f"related: {a} / {b} is also in not_in_music")
            seen.add(pair)
        return self

    def matrix(self, moods: list[str]) -> np.ndarray:
        """How much each mood counts as each other one: 1 on the diagonal. The listed pairs are
        brought to the nearest true similarity (negative eigenvalues cut), so that no two sets of
        moods can agree by more than 1."""
        listed = sorted({x for a, b, _ in self.related for x in (a, b)} | set(moods))
        m = np.eye(len(listed))
        at = {k: i for i, k in enumerate(listed)}
        for a, b, v in self.related:
            m[at[a], at[b]] = m[at[b], at[a]] = v
        val, vec = np.linalg.eigh(m)
        m = (vec * np.clip(val, 0.0, None)) @ vec.T
        d = np.sqrt(np.diag(m))
        m = m / np.outer(d, d)
        i = [at[k] for k in moods]
        out: np.ndarray = m[np.ix_(i, i)]
        return out


def music_moods_hash() -> str:
    return hashlib.sha256(MOODS_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(h: str) -> MusicMoods:
    return MusicMoods.model_validate(yaml.safe_load(MOODS_FILE.read_text()))


def load_music_moods() -> MusicMoods:
    return _load(music_moods_hash())
