"""Director Studio settings (studio.yaml), checked against the vocabularies they refer to."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from amm.taxonomy.audience import Criterion

STUDIO_FILE = Path(__file__).with_name("studio.yaml")


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Limits(_S):
    min_s: float = Field(gt=0)
    max_s: float = Field(gt=0)
    upload_max_bytes: int = Field(gt=0)
    video_ext: tuple[str, ...]
    audio_ext: tuple[str, ...]


class BenchmarkCfg(_S):
    min_type_confidence: float = Field(ge=0, le=1)
    min_scene_s: float = Field(ge=0)
    min_cue_s: float = Field(ge=0)
    min_refs: int = Field(ge=1)
    thin_refs: int = Field(ge=1)
    max_refs: int = Field(ge=1)
    closest: int = Field(ge=1)
    min_shared: float = Field(gt=0, le=1)


class TimingCriterion(Criterion):
    types: tuple[str, ...]  # empty = every scene type


class Findings(_S):
    weak_score: float
    weak_percentile: float
    strong_score: float
    strong_percentile: float
    sync_ok_s: float
    sync_window_s: float
    min_reveal_s: float = Field(ge=0)
    key_line_impact: float
    masked_below: float
    intent_min_share: float
    long_shot_s: float
    max_items: int = Field(ge=1)


class CompareCfg(_S):
    tie_margin: float = Field(ge=0)
    min_gap: float = Field(ge=0)
    max_reasons: int = Field(ge=1)


class StudioTaxonomy(_S):
    version: str
    limits: Limits
    song_types: tuple[str, ...]
    key_role: dict[str, str]
    theme_role: dict[str, str]
    benchmark: BenchmarkCfg
    skip_signals: tuple[str, ...]
    relabel: dict[str, str]
    timing: tuple[TimingCriterion, ...]
    generic: tuple[Criterion, ...]
    bgm: tuple[Criterion, ...]
    bgm_moods: dict[str, tuple[str, ...]]
    group_weights: dict[str, float]
    song_subscores: tuple[str, ...]
    findings: Findings
    compare: CompareCfg
    advice: dict[str, str]

    @model_validator(mode="after")
    def _weights(self) -> StudioTaxonomy:
        if set(self.group_weights) != {"scene", "song", "bgm"}:
            raise ValueError("group_weights needs scene, song and bgm")
        return self


def studio_hash() -> str:
    return hashlib.sha256(STUDIO_FILE.read_bytes()).hexdigest()[:16]


@lru_cache(maxsize=4)
def _load(digest: str) -> StudioTaxonomy:
    from amm.services.clip_measure import CLIP_SIGNALS
    from amm.services.scene_signals import ROLES, SIGNALS, THEME_ROLES
    from amm.taxonomy.loader import load_audio, load_emotions, load_scene_types

    tax = StudioTaxonomy.model_validate(yaml.safe_load(STUDIO_FILE.read_text("utf-8")))
    types = {t.id for t in load_scene_types().scene_types}
    used = {*tax.song_types, *tax.key_role, *tax.theme_role, *tax.bgm_moods}
    used |= {t for c in tax.timing for t in c.types}
    if used - types:
        raise ValueError(f"studio.yaml: unknown scene types {sorted(used - types)}")
    if set(tax.key_role.values()) - set(ROLES):
        raise ValueError("studio.yaml key_role: unknown role")
    if set(tax.theme_role.values()) - set(THEME_ROLES):
        raise ValueError("studio.yaml theme_role: unknown role")
    moods = {m.id for m in load_audio().bgm_moods}
    if {m for ms in tax.bgm_moods.values() for m in ms} - moods:
        raise ValueError("studio.yaml bgm_moods: unknown mood")
    fams = {f.id for f in load_emotions().families}
    for c in (*tax.timing, *tax.generic, *tax.bgm):
        if c.signal in CLIP_SIGNALS:
            continue
        spec = SIGNALS.get(c.signal)
        if spec is None:
            raise ValueError(f"studio.yaml: criterion {c.id} reads unknown signal {c.signal!r}")
        spec.check(c.params, fams)
    if set(tax.skip_signals) - set(SIGNALS):
        raise ValueError("studio.yaml skip_signals: unknown signal")
    return tax


def load_studio() -> StudioTaxonomy:
    return _load(studio_hash())
