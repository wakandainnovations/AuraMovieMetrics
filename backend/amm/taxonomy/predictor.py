"""AuraPredictor feature schema (predictor.yaml, P19): versioned movie-, scene- and song-level
features, their validation, a JSON Schema for consumers, the Markdown reference in
docs/FEATURES.md, and the `/v1/predict/upcoming` request / response mapping.

Validated at load: keys are snake_case and unique per level, ranges are ordered, categories
have values, and `social` features are post-release only.
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

PREDICTOR_FILE = Path(__file__).with_name("predictor.yaml")
LEVELS = ("movie", "scene", "song")
_KEY = re.compile(r"^[a-z][a-z0-9_]*$")

FeatureType = Literal["number", "integer", "string", "category", "boolean", "string_list"]


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Feature(_S):
    key: str
    type: FeatureType
    unit: str = ""
    range: tuple[float, float] | None = None
    values: tuple[str, ...] | None = None
    avail: Literal["pre", "post"]
    source: str
    aura: str | None = None
    definition: str = Field(alias="def")
    group: str = ""  # filled from the YAML section

    @model_validator(mode="after")
    def _check(self) -> Feature:
        if not _KEY.match(self.key):
            raise ValueError(f"feature key is not snake_case: {self.key!r}")
        if self.type in ("number", "integer") and (
            self.range is None or self.range[0] > self.range[1]
        ):
            raise ValueError(f"{self.key}: numeric features need an ordered range")
        if self.type == "category" and not self.values:
            raise ValueError(f"{self.key}: a category needs values")
        return self

    def check(self, v: Any) -> str | None:
        """Why `v` does not fit this feature, or None. Null always fits."""
        if v is None:
            return None
        t = self.type
        if t in ("number", "integer"):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return f"expected {t}, got {type(v).__name__}"
            if isinstance(v, float) and not math.isfinite(v):
                return "not a finite number"
            if t == "integer" and float(v) != int(v):
                return "expected an integer"
            assert self.range is not None
            lo, hi = self.range
            if not lo <= float(v) <= hi:
                return f"{v} outside [{lo:g}, {hi:g}]"
        elif t in ("string", "category"):
            if not isinstance(v, str):
                return f"expected string, got {type(v).__name__}"
            if t == "category" and self.values and v not in self.values:
                return f"{v!r} not one of {list(self.values)}"
        elif t == "boolean":
            if not isinstance(v, bool):
                return f"expected boolean, got {type(v).__name__}"
        elif t == "string_list" and (
            not isinstance(v, list) or not all(isinstance(x, str) for x in v)
        ):
            return "expected a list of strings"
        return None

    def json_schema(self) -> dict[str, Any]:
        t = self.type
        s: dict[str, Any]
        if t == "number" or t == "integer":
            assert self.range is not None
            s = {"type": [t, "null"], "minimum": self.range[0], "maximum": self.range[1]}
        elif t == "category":
            s = {"type": ["string", "null"], "enum": [*list(self.values or ()), None]}
        elif t == "string_list":
            s = {"type": ["array", "null"], "items": {"type": "string"}}
        else:
            s = {"type": [t, "null"]}
        s["description"] = self.definition
        s["x-unit"] = self.unit
        s["x-group"] = self.group
        s["x-availability"] = "pre_release" if self.avail == "pre" else "post_release"
        s["x-source-stage"] = self.source
        if self.aura:
            s["x-aurapredictor"] = self.aura
        return s


class Group(_S):
    label: str
    description: str


class AuraHistoryCfg(_S):
    """AuraPredictor constants.py: revenue / budget tiers and the "last N films" window."""

    window: int = 3
    flop_max_ratio: float = 2.0
    hit_max_ratio: float = 3.0


class AuraPredictorMap(_S):
    base_url: str
    path: str
    health_path: str = "/healthz"
    timeout_s: float = 20.0
    request: dict[str, str]
    required: tuple[str, ...] = ()
    default_ratings: tuple[float, ...] = (4.0, 6.0, 8.0)
    rating_ceiling: float = 8.05
    max_supporting: int = 4
    rating_scale: float = 1.0
    languages: dict[str, str] = Field(default_factory=dict)
    cbfc: dict[str, str] = Field(default_factory=dict)
    budget_unit: str | None = None
    history: AuraHistoryCfg = Field(default_factory=AuraHistoryCfg)


class CompareRow(_S):
    key: str
    label: str
    better: Literal["up", "down"]


class CompareCfg(_S):
    arc_points: int = 101
    max_movies: int = 4
    scorecard: tuple[CompareRow, ...] = ()


class PredictorSchema(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    groups: dict[str, Group]
    levels: dict[str, tuple[Feature, ...]]
    aura_predictor: AuraPredictorMap
    compare: CompareCfg
    hash: str

    def features(self, level: str = "movie") -> tuple[Feature, ...]:
        return self.levels[level]

    def feature(self, key: str, level: str = "movie") -> Feature | None:
        return next((f for f in self.levels[level] if f.key == key), None)

    def keys(self, level: str = "movie") -> list[str]:
        return [f.key for f in self.levels[level]]

    def validate_values(self, values: dict[str, Any], level: str = "movie") -> list[dict[str, str]]:
        """Every mismatch between `values` and the schema: a missing or unknown key, a wrong
        type, a value out of range. An empty list means the record is valid."""
        errs: list[dict[str, str]] = []
        known = {f.key: f for f in self.levels[level]}
        for k in values:
            if k not in known:
                errs.append({"key": k, "error": "not in the schema"})
        for k, f in known.items():
            if k not in values:
                errs.append({"key": k, "error": "missing"})
                continue
            why = f.check(values[k])
            if why:
                errs.append({"key": k, "error": why})
        return errs

    def json_schema(self, level: str = "movie") -> dict[str, Any]:
        """A JSON Schema (draft 2020-12) for one record of this level."""
        feats = self.levels[level]
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"amm://predictor-features/{level}/{self.version}",
            "title": f"AuraMovieMetrics {level} features v{self.version}",
            "type": "object",
            "additionalProperties": False,
            "required": [f.key for f in feats],
            "properties": {f.key: f.json_schema() for f in feats},
        }

    def pre_release(self, values: dict[str, Any], level: str = "movie") -> dict[str, Any]:
        """`values` without its post-release features."""
        post = {f.key for f in self.levels[level] if f.avail == "post"}
        return {k: v for k, v in values.items() if k not in post}


def _load(path: Path) -> PredictorSchema:
    raw = yaml.safe_load(path.read_text())
    groups = {k: Group.model_validate(v) for k, v in (raw.get("groups") or {}).items()}
    levels: dict[str, tuple[Feature, ...]] = {}
    for level in LEVELS:
        feats: list[Feature] = []
        seen: set[str] = set()
        for g, items in (raw.get(level) or {}).items():
            if g not in groups:
                raise ValueError(f"predictor.yaml: {level}: unknown group {g!r}")
            for item in items:
                f = Feature.model_validate({**item, "group": g})
                if f.key in seen:
                    raise ValueError(f"predictor.yaml: {level}: duplicate key {f.key!r}")
                if g == "social" and f.avail != "post":
                    raise ValueError(f"predictor.yaml: {f.key}: social features are post-release")
                seen.add(f.key)
                feats.append(f)
        levels[level] = tuple(feats)
    return PredictorSchema(
        version=str(raw["version"]),
        groups=groups,
        levels=levels,
        aura_predictor=AuraPredictorMap.model_validate(raw["aura_predictor"]),
        compare=_compare(raw.get("compare") or {}, levels["movie"]),
        hash=hashlib.sha256(path.read_bytes()).hexdigest()[:16],
    )


def _compare(raw: dict[str, object], movie: tuple[Feature, ...]) -> CompareCfg:
    cfg = CompareCfg.model_validate(raw)
    known = {f.key for f in movie}
    bad = [r.key for r in cfg.scorecard if r.key not in known]
    if bad:
        raise ValueError(f"predictor.yaml compare.scorecard: unknown features {bad}")
    return cfg


def load_predictor_from(path: Path) -> PredictorSchema:
    return _load(path)


@lru_cache
def _cached(digest: str) -> PredictorSchema:
    return _load(PREDICTOR_FILE)


def predictor_hash() -> str:
    return hashlib.sha256(PREDICTOR_FILE.read_bytes()).hexdigest()[:16]


def load_predictor() -> PredictorSchema:
    return _cached(predictor_hash())


# -- docs/FEATURES.md --------------------------------------------------------------------------
DOC_BEGIN = (
    "<!-- predictor-features:begin (generated by `amm features doc`; edit predictor.yaml) -->"
)
DOC_END = "<!-- predictor-features:end -->"


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def render_markdown(schema: PredictorSchema) -> str:
    """The generated "Predictor features" reference: one table per level and group."""
    out = [
        DOC_BEGIN,
        "",
        f"Schema version **{schema.version}** (`backend/amm/taxonomy/predictor.yaml`). "
        "Every feature may be null (not measured on this film). *Pre* = known before release "
        "(from the film, its credits, track records before the release date, TMDB metadata); "
        "*post* = only after release, never sent as a pre-release input. "
        "**AuraPredictor** names the equivalent column in `movie_prediction_features` or "
        "`factor_definitions` when one exists.",
        "",
    ]
    titles = {"movie": "Movie level", "scene": "Scene level", "song": "Song level"}
    for level in LEVELS:
        feats = schema.levels[level]
        out += [f"### {titles[level]} ({len(feats)} features)", ""]
        for g, meta in schema.groups.items():
            gf = [f for f in feats if f.group == g]
            if not gf:
                continue
            out += [f"#### {meta.label}", "", _cell(meta.description), ""]
            out += [
                "| Feature | Definition | Type | Unit | Range | Source stage | Avail. "
                "| AuraPredictor |",
                "|---|---|---|---|---|---|---|---|",
            ]
            for f in gf:
                if f.range is not None:
                    rng = f"{f.range[0]:g} \u2013 {f.range[1]:g}"
                elif f.values:
                    rng = ", ".join(f.values)
                else:
                    rng = "—"
                out.append(
                    f"| `{f.key}` | {_cell(f.definition)} | {f.type} | {_cell(f.unit) or '—'} | "
                    f"{_cell(rng)} | `{f.source}` | {f.avail} | "
                    f"{('`' + f.aura + '`') if f.aura else '—'} |"
                )
            out.append("")
    out.append(DOC_END)
    return "\n".join(out)


def splice_markdown(doc: str, schema: PredictorSchema) -> str:
    """`doc` with its generated section replaced (or appended when it has none)."""
    block = render_markdown(schema)
    if DOC_BEGIN in doc and DOC_END in doc:
        head, rest = doc.split(DOC_BEGIN, 1)
        _, tail = rest.split(DOC_END, 1)
        return head + block + tail
    return doc.rstrip() + "\n\n## Predictor features (P19)\n\n" + block + "\n"
