"""Virtual Audience taxonomy (audience.yaml) and the scene-type rubrics (rubrics/*.yaml), P14.

Both are validated at load: ids, vocabularies (scene types, emotion families, narrative
functions), and the names of the features and signals they read, which are defined in code
(`amm.services.audience_model.FEATURES`, `amm.services.scene_signals.SIGNALS`). A typo fails
loudly instead of silently scoring 0.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

AUDIENCE_FILE = Path(__file__).with_name("audience.yaml")
RUBRICS_DIR = Path(__file__).with_name("rubrics")
REACTIONS = ("laugh", "whistle", "applause", "gasp", "tears", "cringe", "boredom")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------------------------
# audience.yaml
# --------------------------------------------------------------------------------------------
class Reaction(_Strict):
    label: str
    bias: float
    weights: dict[str, float] = Field(min_length=1)
    marker_p: float = Field(gt=0, lt=1)
    min_gap_s: float = Field(gt=0)


class Induced(_Strict):
    weights: dict[Literal["llm", "signals", "reactions"], float]
    expressed_to_induced: dict[str, dict[str, float]]
    villain_on_screen: dict[str, dict[str, float]] = {}
    reactions_to_induced: dict[str, dict[str, float]]


class Norm(_Strict):
    duration_s: tuple[float, float]
    cut_rate: tuple[float, float]


class Drag(_Strict):
    overrun: float
    max_slope: float
    below_median: bool
    risk_share: float


class Novelty(_Strict):
    sim_lo: float
    sim_hi: float
    min_refs: int


class Skippable(_Strict):
    bias: float
    weights: dict[str, float]


class Craft(_Strict):
    pacing: dict[str, float]
    cinematography: dict[str, float]
    aesthetic_ramp: tuple[float, float]
    sound: dict[str, float]
    snr_ramp_db: tuple[float, float]
    dynamics_ramp_db: tuple[float, float]
    performance_ramp: tuple[float, float]
    dialogue: dict[str, float]
    action_types: list[str]


class Scores(_Strict):
    emotion: dict[str, float]
    memorability: dict[str, float]
    skippable: Skippable
    important_functions: list[str]
    filler_types: list[str]
    drag: Drag
    novelty: Novelty
    craft: Craft


class AudienceTaxonomy(_Strict):
    version: str
    reactions: dict[str, Reaction]
    induced: Induced
    pacing_norms: dict[str, Norm]
    scores: Scores

    @model_validator(mode="after")
    def _check(self) -> AudienceTaxonomy:
        if set(self.reactions) != set(REACTIONS):
            raise ValueError(f"reactions must be exactly {REACTIONS}")
        if "default" not in self.pacing_norms:
            raise ValueError("pacing_norms needs a 'default'")
        for k, n in self.pacing_norms.items():
            if n.duration_s[0] >= n.duration_s[1] or n.cut_rate[0] >= n.cut_rate[1]:
                raise ValueError(f"pacing_norms.{k}: ranges must be [lo, hi] with lo < hi")
        return self

    def norm(self, scene_type: str | None) -> tuple[str, Norm]:
        if scene_type and scene_type in self.pacing_norms:
            return scene_type, self.pacing_norms[scene_type]
        return "default", self.pacing_norms["default"]


# --------------------------------------------------------------------------------------------
# rubrics/*.yaml
# --------------------------------------------------------------------------------------------
class Criterion(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    signal: str
    params: dict[str, Any] = {}
    weight: float = Field(gt=0)
    mode: Literal["range", "up", "down"]
    target: tuple[float, float]
    tolerance: float | None = Field(None, gt=0)
    why: str

    @model_validator(mode="after")
    def _range(self) -> Criterion:
        if self.target[0] > self.target[1]:
            raise ValueError(f"criterion {self.id}: target must be [lo, hi]")
        if self.mode != "range" and self.target[0] == self.target[1]:
            raise ValueError(f"criterion {self.id}: a ramp needs lo < hi")
        return self

    def score(self, value: float) -> float:
        """0..1 for a signal value (see rubrics/README.md)."""
        lo, hi = self.target
        if self.mode == "up":
            return min(1.0, max(0.0, (value - lo) / (hi - lo)))
        if self.mode == "down":
            return min(1.0, max(0.0, (hi - value) / (hi - lo)))
        if lo <= value <= hi:
            return 1.0
        tol = self.tolerance or max(hi - lo, abs(hi) * 0.5, 1e-6)
        d = lo - value if value < lo else value - hi
        return max(0.0, 1.0 - d / tol)


class Benchmark(_Strict):
    source: Literal["heuristic", "learned"]
    n_films: int = 0


class Rubric(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    version: str
    applies_to: list[str] = Field(min_length=1)
    description: str
    benchmark: Benchmark
    criteria: list[Criterion] = Field(min_length=2)

    @model_validator(mode="after")
    def _unique(self) -> Rubric:
        ids = [c.id for c in self.criteria]
        if len(ids) != len(set(ids)):
            raise ValueError(f"rubric {self.id}: duplicate criterion ids")
        return self


class RubricSet(_Strict):
    rubrics: list[Rubric]

    def for_type(self, scene_type: str) -> Rubric | None:
        for r in self.rubrics:
            if scene_type in r.applies_to:
                return r
        return None


# --------------------------------------------------------------------------------------------
# loading (cached by file hash, validated against the code's feature/signal registries)
# --------------------------------------------------------------------------------------------
def audience_hash() -> str:
    return hashlib.sha256(AUDIENCE_FILE.read_bytes()).hexdigest()[:16]


def rubrics_hash() -> str:
    h = hashlib.sha256()
    for f in sorted(RUBRICS_DIR.glob("*.yaml")):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def _vocab() -> tuple[set[str], set[str], set[str]]:
    from amm.taxonomy.loader import load_emotions, load_scene_types
    from amm.taxonomy.story import load_story

    types = {t.id for t in load_scene_types().scene_types}
    fams = {f.id for f in load_emotions().families}
    funcs = set(load_story().ids("narrative_functions"))
    return types, fams, funcs


@lru_cache(maxsize=4)
def _load_audience(h: str) -> AudienceTaxonomy:
    from amm.services.audience_model import FEATURES

    tax = AudienceTaxonomy.model_validate(yaml.safe_load(AUDIENCE_FILE.read_text("utf-8")))
    types, fams, funcs = _vocab()
    for name, r in tax.reactions.items():
        bad = set(r.weights) - set(FEATURES)
        if bad:
            raise ValueError(f"reactions.{name}: unknown features {sorted(bad)}")
    ind = tax.induced
    for src, spread in (
        *ind.expressed_to_induced.items(),
        *ind.villain_on_screen.items(),
    ):
        if src not in fams or not set(spread) <= fams:
            raise ValueError(f"induced mapping {src}: unknown family in {sorted(spread)}")
    for src, spread in ind.reactions_to_induced.items():
        if src not in REACTIONS or not set(spread) <= fams:
            raise ValueError(f"induced.reactions_to_induced.{src}: bad reaction or family")
    bad = set(tax.pacing_norms) - types - {"default"}
    if bad:
        raise ValueError(f"pacing_norms: unknown scene types {sorted(bad)}")
    sc = tax.scores
    bad = (set(sc.filler_types) | set(sc.craft.action_types)) - types
    if bad:
        raise ValueError(f"scores: unknown scene types {sorted(bad)}")
    if set(sc.important_functions) - funcs:
        raise ValueError("scores.important_functions: unknown narrative functions")
    return tax


@lru_cache(maxsize=4)
def _load_rubrics(h: str) -> RubricSet:
    from amm.services.scene_signals import SIGNALS

    types, fams, _ = _vocab()
    out: list[Rubric] = []
    seen: dict[str, str] = {}
    for f in sorted(RUBRICS_DIR.glob("*.yaml")):
        r = Rubric.model_validate(yaml.safe_load(f.read_text("utf-8")))
        if r.id != f.stem:
            raise ValueError(f"{f.name}: id {r.id!r} must match the file name")
        for t in r.applies_to:
            if t not in types:
                raise ValueError(f"{f.name}: unknown scene type {t!r}")
            if t in seen:
                raise ValueError(f"scene type {t!r} has two rubrics ({seen[t]}, {r.id})")
            seen[t] = r.id
        for c in r.criteria:
            spec = SIGNALS.get(c.signal)
            if spec is None:
                raise ValueError(f"{f.name}: criterion {c.id} reads unknown signal {c.signal!r}")
            spec.check(c.params, fams)
        out.append(r)
    return RubricSet(rubrics=out)


def load_audience() -> AudienceTaxonomy:
    return _load_audience(audience_hash())


def load_rubrics() -> RubricSet:
    return _load_rubrics(rubrics_hash())
