"""Structured outputs of the P13 LLM stages (Pydantic) and their JSON schemas.

Labels that come from a taxonomy are plain strings in the models, marked with
`json_schema_extra={"x-enum": <vocabulary>}`. `schema_for` swaps each marker for the vocabulary's
ids (so the API constrains Claude's answer to them), and the validators drop any label that is
not in the vocabulary (Ollama's grammar may be looser) and clamp scores into range, instead of
failing a whole scene for one stray label.
"""

from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from amm.llm.schema import strict_schema


def _enum(name: str) -> Any:
    return {"x-enum": name}


TIME_OF_DAY = ["dawn", "day", "dusk", "night", "unknown"]
LINK_KINDS = ["setup_payoff", "callback", "foreshadowing", "continuation", "contrast"]
REFINE_ACTIONS = ["keep", "merge", "split"]


@lru_cache(maxsize=1)
def vocabularies() -> dict[str, list[str]]:
    from amm.taxonomy.loader import load_emotions, load_scene_types
    from amm.taxonomy.story import load_story

    st = load_scene_types()
    story = load_story()
    em = load_emotions()
    return {
        "scene_types": [t.id for t in st.scene_types],
        "genres": [g.id for g in st.genres],
        "families": [f.id for f in em.families],
        "nuances": sorted({n for f in em.families for n in f.nuances}),
        "narrative_functions": story.ids("narrative_functions"),
        "dialogue_impacts": story.ids("dialogue_impacts"),
        "tonalities": story.ids("tonalities"),
        "story_roles": story.ids("story_roles"),
        "key_segments": story.ids("key_segments"),
        "bgm_theme_roles": story.ids("bgm_theme_roles"),
        "acts": list(story.narrative_acts),
        "time_of_day": TIME_OF_DAY,
        "link_kinds": LINK_KINDS,
        "refine_actions": REFINE_ACTIONS,
    }


def _clamp(v: Any, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, x))


def _in(vocab: str, v: str) -> bool:
    return v in vocabularies()[vocab]


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --------------------------------------------------------------------------------------------
# scene_understanding
# --------------------------------------------------------------------------------------------
class TypeScore(_M):
    type: str = Field(json_schema_extra=_enum("scene_types"))
    confidence: float = Field(description="0..1")
    why: str

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class GenreWeight(_M):
    genre: str = Field(json_schema_extra=_enum("genres"))
    weight: float = Field(description="share of the scene, 0..1; the weights sum to 1")

    @field_validator("weight", mode="before")
    @classmethod
    def _w(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class NarrativeFunction(_M):
    primary: str = Field(json_schema_extra=_enum("narrative_functions"))
    secondary: list[str] = Field(json_schema_extra={"items": _enum("narrative_functions")})
    why: str


class EmotionCall(_M):
    family: str = Field(json_schema_extra=_enum("families"))
    nuance: str = Field(json_schema_extra=_enum("nuances"))
    intensity: float = Field(description="0..100")
    why: str

    @field_validator("intensity", mode="before")
    @classmethod
    def _i(cls, v: Any) -> float:
        return _clamp(v, 0, 100)


class ImpactKind(_M):
    kind: str = Field(json_schema_extra=_enum("dialogue_impacts"))
    score: float = Field(description="0..1")

    @field_validator("score", mode="before")
    @classmethod
    def _s(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class LineImpact(_M):
    line: int = Field(description="the L-number of the line in the transcript")
    kinds: list[ImpactKind]
    why: str


class SceneLink(_M):
    scene: int = Field(description="the number of an EARLIER scene")
    kind: str = Field(json_schema_extra=_enum("link_kinds"))
    why: str


class SceneAnalysis(_M):
    summary: str = Field(description="1-2 sentences")
    scene_types: list[TypeScore]
    genre_mix: list[GenreWeight]
    location: str
    time_of_day: str = Field(json_schema_extra=_enum("time_of_day"))
    narrative_function: NarrativeFunction
    expressed_emotion: EmotionCall
    induced_emotion: EmotionCall
    tonality: list[str] = Field(json_schema_extra={"items": _enum("tonalities")})
    key_characters: list[str]
    dialogue_impact: list[LineImpact]
    links: list[SceneLink]
    open_threads: list[str] = Field(description="setups/questions this scene leaves open")

    @model_validator(mode="after")
    def _vocab(self) -> SceneAnalysis:
        self.scene_types = [t for t in self.scene_types if _in("scene_types", t.type)]
        g = [x for x in self.genre_mix if _in("genres", x.genre)]
        tot = sum(x.weight for x in g)
        self.genre_mix = [
            GenreWeight(genre=x.genre, weight=round(x.weight / tot, 3))
            for x in g
            if tot > 0 and x.weight > 0
        ]
        if not _in("time_of_day", self.time_of_day):
            self.time_of_day = "unknown"
        nf = self.narrative_function
        if not _in("narrative_functions", nf.primary):
            nf.primary = "transition"
        nf.secondary = [x for x in nf.secondary if _in("narrative_functions", x)]
        self.tonality = [x for x in self.tonality if _in("tonalities", x)]
        for line in self.dialogue_impact:
            line.kinds = [k for k in line.kinds if _in("dialogue_impacts", k.kind)]
        self.dialogue_impact = [x for x in self.dialogue_impact if x.kinds]
        self.links = [x for x in self.links if _in("link_kinds", x.kind)]
        for e in (self.expressed_emotion, self.induced_emotion):
            if not _in("families", e.family):
                raise ValueError(f"unknown emotion family {e.family!r}")
        return self


# --------------------------------------------------------------------------------------------
# refine_scenes
# --------------------------------------------------------------------------------------------
class BoundaryDecision(_M):
    candidate: int
    action: str = Field(json_schema_extra=_enum("refine_actions"))
    confidence: float = Field(description="0..1")
    why: str

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> float:
        return _clamp(v, 0, 1)

    @field_validator("action")
    @classmethod
    def _a(cls, v: str) -> str:
        return v if v in REFINE_ACTIONS else "keep"


class RefineAnswer(_M):
    decisions: list[BoundaryDecision]


# --------------------------------------------------------------------------------------------
# roles
# --------------------------------------------------------------------------------------------
class RoleCall(_M):
    character: str = Field(description="the character key exactly as listed (e.g. C3)")
    role: str = Field(json_schema_extra=_enum("story_roles"))
    confidence: float
    why: str

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class ThemeCall(_M):
    theme: int
    role: str = Field(json_schema_extra=_enum("bgm_theme_roles"))
    character: str = Field(description="character key, or empty when the theme has no owner")
    confidence: float
    why: str

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class SegmentCall(_M):
    kind: str = Field(json_schema_extra=_enum("key_segments"))
    start_scene: int
    end_scene: int
    confidence: float
    why: str

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> float:
        return _clamp(v, 0, 1)


class RolesAnswer(_M):
    roles: list[RoleCall]
    themes: list[ThemeCall]
    key_segments: list[SegmentCall]

    @model_validator(mode="after")
    def _vocab(self) -> RolesAnswer:
        self.roles = [r for r in self.roles if _in("story_roles", r.role)]
        self.themes = [t for t in self.themes if _in("bgm_theme_roles", t.role)]
        self.key_segments = [k for k in self.key_segments if _in("key_segments", k.kind)]
        return self


# --------------------------------------------------------------------------------------------
# movie_synthesis
# --------------------------------------------------------------------------------------------
class Act(_M):
    act: str = Field(json_schema_extra=_enum("acts"))
    start_scene: int
    end_scene: int
    summary: str


class Point(_M):
    point: str
    scenes: list[int]
    why: str


class GenreCall(_M):
    primary: str = Field(json_schema_extra=_enum("genres"))
    secondary: list[str] = Field(json_schema_extra={"items": _enum("genres")})
    why: str


class ToneCall(_M):
    tonalities: list[str] = Field(json_schema_extra={"items": _enum("tonalities")})
    why: str


class AudienceCall(_M):
    segments: list[str]
    certification_guess: str
    why: str


class Synthesis(_M):
    logline: str
    plot_summary: str
    acts: list[Act]
    themes: list[Point]
    genre: GenreCall
    tone: ToneCall
    target_audience: AudienceCall
    what_worked: list[Point]
    what_didnt: list[Point]

    @model_validator(mode="after")
    def _vocab(self) -> Synthesis:
        self.acts = [a for a in self.acts if _in("acts", a.act)]
        self.genre.secondary = [g for g in self.genre.secondary if _in("genres", g)]
        self.tone.tonalities = [t for t in self.tone.tonalities if _in("tonalities", t)]
        return self


# --------------------------------------------------------------------------------------------
def _fill(node: Any, vocab: dict[str, list[str]]) -> Any:
    if isinstance(node, list):
        return [_fill(x, vocab) for x in node]
    if not isinstance(node, dict):
        return node
    out = {k: _fill(v, vocab) for k, v in node.items() if k != "x-enum"}
    if "x-enum" in node:
        out["type"] = "string"
        out["enum"] = list(vocab[node["x-enum"]])
    return out


@lru_cache(maxsize=8)
def _schema(model_name: str) -> dict[str, Any]:
    model = {m.__name__: m for m in (SceneAnalysis, RefineAnswer, RolesAnswer, Synthesis)}[
        model_name
    ]
    return dict(_fill(strict_schema(model), vocabularies()))


def schema_for(model: type[BaseModel]) -> dict[str, Any]:
    return copy.deepcopy(_schema(model.__name__))
