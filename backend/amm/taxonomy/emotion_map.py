"""Load and validate `emotion_mapping.yaml` (P11): model labels → emotion families, nuance hints,
nuance rules and per-source intensity calibration. Every id is checked against emotions.yaml,
so a typo fails on load (and in tests) instead of silently dropping evidence."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from amm.taxonomy.loader import (
    _SEMVER,
    TAXONOMY_DIR,
    EmotionTaxonomy,
    TaxonomyError,
    _load_yaml,
    _Strict,
    load_emotions,
)

MAPPING_FILE = "emotion_mapping.yaml"
SOURCES = ("face", "voice", "text", "music", "events", "visual")
NEUTRAL = "neutral"


class Calibration(_Strict):
    floor: float = Field(ge=0, le=1)
    ceil: float = Field(gt=0, le=1)
    gamma: float = Field(gt=0)

    @model_validator(mode="after")
    def _order(self) -> Calibration:
        if self.ceil <= self.floor:
            raise ValueError("intensity ceil must be above floor")
        return self


class SourceMap(_Strict):
    model: str
    labels: dict[str, dict[str, float]]
    hints: dict[str, dict[str, float]] = Field(default_factory=dict)
    intensity: Calibration
    valence_arousal: Literal["model", "priors"]
    prosody_arousal_weight: float = Field(0.0, ge=0, le=1)
    languages_trained: list[str] = Field(default_factory=list)
    original_weight_trained: float = Field(0.0, ge=0, le=1)
    original_weight_other: float = Field(0.0, ge=0, le=1)
    # voice: the reliability multiplier for lines whose language is not in languages_trained
    # (an empty list = every language counts fully)
    other_language_reliability: float = Field(1.0, ge=0, le=1)
    # labels that mean "the model cannot tell" (emotion2vec other/unk): their mass lowers the
    # reading's confidence instead of being renormalised away
    uncertain_labels: list[str] = Field(default_factory=list)
    # faces: divide each class probability by the character's own mean ** alpha (a label-shift
    # prior), so an actor's resting face does not read as a steady emotion; 0 = off
    baseline_alpha: float = Field(0.0, ge=0, le=1)
    baseline_min_n: int = Field(30, ge=1)  # readings a group needs for its own baseline


class Conditions(_Strict):
    arousal_min: float | None = None
    arousal_max: float | None = None
    valence_min: float | None = None
    valence_max: float | None = None
    family_min: dict[str, float] = Field(default_factory=dict)
    music_any: list[str] = Field(default_factory=list)
    events_any: list[str] = Field(default_factory=list)


class NuanceRule(_Strict):
    nuance: str
    when: Conditions
    weight: float = Field(gt=0)


class VA(_Strict):
    valence: float = Field(ge=-1, le=1)
    arousal: float = Field(ge=0, le=1)


class EmotionMapping(_Strict):
    version: str
    taxonomy: str
    neutral: VA
    nuance_prior: float = Field(ge=0)
    sources: dict[str, SourceMap]
    music_min: float = Field(ge=0, le=1)
    rules: list[NuanceRule]

    @model_validator(mode="after")
    def _semver(self) -> EmotionMapping:
        if not _SEMVER.match(self.version):
            raise ValueError("version must be MAJOR.MINOR.PATCH")
        missing = [s for s in SOURCES if s not in self.sources]
        if missing:
            raise ValueError(f"sources missing: {missing}")
        return self

    def check(self, tax: EmotionTaxonomy) -> EmotionMapping:
        """Cross-check every family / nuance id against the taxonomy."""
        fams = set(tax.family_ids)
        nuances = {n for f in tax.families for n in f.nuances}
        errs: list[str] = []
        if self.taxonomy != tax.version:
            errs.append(f"written for emotions.yaml {self.taxonomy}, loaded {tax.version}")
        for sid, src in self.sources.items():
            for lab, spread in src.labels.items():
                bad = sorted(set(spread) - fams - {NEUTRAL})
                if bad:
                    errs.append(f"{sid}.labels.{lab}: unknown families {bad}")
                total = sum(spread.values())
                if abs(total - 1.0) > 1e-6:
                    errs.append(f"{sid}.labels.{lab}: weights sum to {total:g}, not 1")
                if any(v < 0 for v in spread.values()):
                    errs.append(f"{sid}.labels.{lab}: negative weight")
            for lab, hint in src.hints.items():
                if lab not in src.labels:
                    errs.append(f"{sid}.hints.{lab}: not a mapped label")
                bad = sorted(set(hint) - nuances)
                if bad:
                    errs.append(f"{sid}.hints.{lab}: unknown nuances {bad}")
                else:  # a hint must point into a family the label maps to
                    allowed = set(src.labels.get(lab, {}))
                    off = sorted(n for n in hint if tax.family_of(n) not in allowed)
                    if off:
                        errs.append(f"{sid}.hints.{lab}: nuances {off} are outside the label's "
                                    "families")  # fmt: skip
        moods = set(self.sources["music"].labels)
        events = set(self.sources["events"].labels)
        for i, r in enumerate(self.rules):
            if r.nuance not in nuances:
                errs.append(f"rules[{i}]: unknown nuance {r.nuance!r}")
            bad = sorted(set(r.when.family_min) - fams)
            if bad:
                errs.append(f"rules[{i}]: unknown families {bad}")
            bad = sorted(set(r.when.music_any) - moods)
            if bad:
                errs.append(f"rules[{i}]: unknown music moods {bad}")
            bad = sorted(set(r.when.events_any) - events)
            if bad:
                errs.append(f"rules[{i}]: unknown events {bad}")
        if errs:
            raise TaxonomyError(f"{MAPPING_FILE}: " + "; ".join(errs))
        return self


def load_mapping_from(path: Path, tax: EmotionTaxonomy | None = None) -> EmotionMapping:
    try:
        m = EmotionMapping.model_validate(_load_yaml(path))
    except ValidationError as exc:
        raise TaxonomyError(f"{path.name}: {exc}") from exc
    return m.check(tax or load_emotions())


def mapping_hash() -> str:
    """sha256 of emotion_mapping.yaml + emotions.yaml: the emotion stages' fingerprint input."""
    h = hashlib.sha256((TAXONOMY_DIR / MAPPING_FILE).read_bytes())
    h.update((TAXONOMY_DIR / "emotions.yaml").read_bytes())
    return h.hexdigest()[:16]


def load_mapping() -> EmotionMapping:
    """The mapping, re-read when the file changes (a long-running worker must use the tables its
    fingerprint was computed from)."""
    return _load(mapping_hash())


@lru_cache(maxsize=4)
def _load(file_hash: str) -> EmotionMapping:
    return load_mapping_from(TAXONOMY_DIR / MAPPING_FILE)
