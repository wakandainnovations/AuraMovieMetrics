"""`credits.yaml`: credit roles, card labels, TMDB job mapping, page groups and thresholds."""

from __future__ import annotations

import hashlib
import re
from functools import cached_property, lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from amm.taxonomy.loader import TaxonomyError

CREDITS_FILE = Path(__file__).resolve().parent / "credits.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Group(_Strict):
    id: str
    label: str


class Role(_Strict):
    id: str
    label: str
    group: str
    department: str
    labels: list[str]
    also: dict[str, list[str]] = Field(default_factory=dict)  # label → extra roles it implies
    tmdb_jobs: list[str]


class Patterns(_Strict):
    director_film: str
    company_production: str
    presents: str
    as_character: str


class ParseCfg(_Strict):
    min_name_chars: int = Field(ge=1)
    max_name_words: int = Field(ge=1)
    max_line_words: int = Field(ge=1)
    min_line_confidence: float = Field(ge=0, le=1)
    min_name_confidence: float = Field(ge=0, le=1)
    label_fuzzy: float = Field(ge=0, le=100)
    variant_merge: float = Field(ge=0, le=100)
    unlabeled_min_height: float = Field(ge=0, le=1)


class MatchCfg(_Strict):
    accept: float = Field(ge=0, le=100)
    accept_role_bonus: float = Field(ge=0, le=100)
    min_initials_ratio: float = Field(ge=0, le=100)
    phonetic_accept: float = Field(ge=0, le=100)
    title_accept: float = Field(ge=0, le=100)


class MovieSearchCfg(_Strict):
    max_candidates: int = Field(ge=1)
    w_title: float = Field(ge=0)
    w_year: float = Field(ge=0)
    w_language: float = Field(ge=0)
    w_people: float = Field(ge=0)
    people_saturation: int = Field(ge=1)
    min_score: float = Field(ge=0, le=1)
    min_margin: float = Field(ge=0, le=1)


class ConflictCfg(_Strict):
    key_roles: list[str]


class ConfidenceCfg(_Strict):
    ocr_base: float = Field(ge=0, le=1)
    ocr_unlabeled: float = Field(ge=0, le=1)
    ocr_llm_bonus: float = Field(ge=0, le=1)
    tmdb_only: float = Field(ge=0, le=1)
    both: float = Field(ge=0, le=1)
    manual: float = Field(ge=0, le=1)


def norm_label(text: str) -> str:
    """Upper case, '&' → AND, punctuation → space, single spaces: how labels are compared."""
    t = text.upper().replace("&", " AND ").replace("’", "'")  # noqa: RUF001
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


class CreditsTaxonomy(_Strict):
    version: str
    groups: list[Group]
    roles: list[Role]
    ignore_labels: list[str]
    ignore_prefixes: list[str]
    label_words: list[str]
    patterns: Patterns
    company_words: list[str]
    not_name_words: list[str]
    parse: ParseCfg
    match: MatchCfg
    movie_search: MovieSearchCfg
    conflicts: ConflictCfg
    confidence: ConfidenceCfg

    @model_validator(mode="after")
    def _consistent(self) -> CreditsTaxonomy:
        ids = [r.id for r in self.roles]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate role ids")
        gids = {g.id for g in self.groups}
        bad = [r.id for r in self.roles if r.group not in gids]
        if bad:
            raise ValueError(f"roles with unknown groups: {bad}")
        for r in self.roles:
            for label, extra in r.also.items():
                if label not in r.labels:
                    raise ValueError(f"{r.id}.also: {label!r} is not one of its labels")
                unknown = [x for x in extra if x not in ids]
                if unknown:
                    raise ValueError(f"{r.id}.also: unknown roles {unknown}")
        missing = [x for x in self.conflicts.key_roles if x not in ids]
        if missing:
            raise ValueError(f"conflicts.key_roles: unknown roles {missing}")
        for p in (self.patterns.director_film, self.patterns.company_production):
            re.compile(p)
        return self

    def role(self, rid: str) -> Role | None:
        return next((r for r in self.roles if r.id == rid), None)

    @cached_property
    def label_index(self) -> dict[str, tuple[str, ...]]:
        """Normalised label → the roles it names (empty tuple: an ignored label)."""
        out: dict[str, tuple[str, ...]] = {norm_label(x): () for x in self.ignore_labels}
        for r in self.roles:
            for label in r.labels:
                out[norm_label(label)] = (r.id, *r.also.get(label, []))
        return out

    @cached_property
    def tmdb_job_index(self) -> dict[str, str]:
        return {job.lower(): r.id for r in self.roles for job in r.tmdb_jobs}

    @cached_property
    def company_word_set(self) -> frozenset[str]:
        return frozenset(norm_label(w) for w in self.company_words)

    @cached_property
    def label_word_set(self) -> frozenset[str]:
        return frozenset(norm_label(w) for w in self.label_words)

    @cached_property
    def ignore_prefix_list(self) -> tuple[str, ...]:
        return tuple(sorted((norm_label(w) for w in self.ignore_prefixes), key=len, reverse=True))

    @cached_property
    def not_name_set(self) -> frozenset[str]:
        return frozenset(norm_label(w) for w in self.not_name_words)


@lru_cache(maxsize=4)
def _load(digest: str) -> CreditsTaxonomy:
    try:
        return CreditsTaxonomy.model_validate(yaml.safe_load(CREDITS_FILE.read_text("utf-8")))
    except (ValidationError, yaml.YAMLError) as exc:
        raise TaxonomyError(f"credits.yaml: {exc}") from exc


def credits_taxonomy_hash() -> str:
    return hashlib.sha256(CREDITS_FILE.read_bytes()).hexdigest()[:16]


def load_credits_taxonomy() -> CreditsTaxonomy:
    """Cached per file content, so an edited file is picked up by a long-running worker."""
    return _load(credits_taxonomy_hash())
