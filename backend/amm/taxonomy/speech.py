"""`speech.yaml`: ASR languages, scripts, romanization and script-aware hallucination guards."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from amm.taxonomy.loader import TaxonomyError

SPEECH_FILE = Path(__file__).resolve().parent / "speech.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Language(_Strict):
    code: str
    iso3: str
    name: str
    script: str
    roman: Literal["iso", "none"]


class Guards(_Strict):
    compression_ratio: dict[str, float]
    no_speech_prob: float = Field(ge=0, le=1)
    no_speech_logprob: float
    min_avg_logprob: float
    max_chars_per_s: float = Field(gt=0)
    rate_min_chars: int = Field(ge=0)
    min_vad_overlap: float = Field(ge=0, le=1)
    max_ngram_repeats: int = Field(ge=2)
    min_script_share: float = Field(ge=0, le=1)
    phrase_min_no_speech: float = Field(ge=0, le=1)
    phrase_min_vad_overlap: float = Field(ge=0, le=1)
    phrases: list[str]

    def max_compression(self, script: str) -> float:
        return self.compression_ratio.get(script, self.compression_ratio["default"])


class SpeechTaxonomy(_Strict):
    version: str
    candidates: list[str] = Field(min_length=1)
    movie_language_prior: float = Field(ge=1)
    film_language_prior: float = Field(ge=1)
    languages: list[Language]
    scripts: dict[str, list[tuple[int, int]]]
    guards: Guards

    @model_validator(mode="after")
    def _consistent(self) -> SpeechTaxonomy:
        codes = [lang.code for lang in self.languages]
        if len(set(codes)) != len(codes):
            raise ValueError("duplicate language codes")
        missing = [c for c in self.candidates if c not in codes]
        if missing:
            raise ValueError(f"candidates not in languages: {missing}")
        bad = [lang.script for lang in self.languages if lang.script not in self.scripts]
        if bad:
            raise ValueError(f"unknown scripts: {bad}")
        if "default" not in self.guards.compression_ratio:
            raise ValueError("guards.compression_ratio needs a 'default'")
        return self

    def language(self, code: str | None) -> Language | None:
        return next((lang for lang in self.languages if lang.code == code), None)

    def from_tag(self, tag: str | None) -> str | None:
        """A Whisper code from a container language tag ("eng", "te", "tel-IN"…)."""
        if not tag:
            return None
        t = tag.lower().split("-")[0].split("_")[0]
        lang = next((x for x in self.languages if t in (x.code, x.iso3)), None)
        return lang.code if lang else (t if len(t) == 2 else None)

    def script_of_language(self, code: str | None) -> str:
        lang = self.language(code)
        return lang.script if lang else "latin"


@lru_cache(maxsize=4)
def _load(digest: str) -> SpeechTaxonomy:
    try:
        return SpeechTaxonomy.model_validate(yaml.safe_load(SPEECH_FILE.read_text("utf-8")))
    except (ValidationError, yaml.YAMLError) as exc:
        raise TaxonomyError(f"speech.yaml: {exc}") from exc


def speech_taxonomy_hash() -> str:
    return hashlib.sha256(SPEECH_FILE.read_bytes()).hexdigest()[:16]


def load_speech() -> SpeechTaxonomy:
    """Cached per file content, so an edited file is picked up by a long-running worker."""
    return _load(speech_taxonomy_hash())
