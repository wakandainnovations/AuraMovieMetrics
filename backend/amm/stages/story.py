"""P13 story stages (LLM): scene_understanding -> roles -> movie_synthesis.

- `scene_understanding` (Sonnet per scene): types, genre mix, summary, narrative function,
  expressed vs induced emotion, dialogue impact, tonality, links (services/scene_understanding).
- `roles` (Opus, one call): hero / heroine / villains / comic and supporting roles, BGM theme
  ownership, key segments (services/story_roles).
- `movie_synthesis` (Opus, one call): plot, acts, themes, genre, tone, audience, draft verdict
  (services/movie_synthesis).

Every response is cached by request hash under `llm/<stage>/`: an unchanged re-run is free and an
interrupted one resumes at the first uncached call. The per-movie budget is checked before every
live call (amm/llm/budget).
"""

from __future__ import annotations

import json
from typing import Any

from amm.llm.provider import LLMError, LLMUnavailable
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageContext, StageError
from amm.services import movie_synthesis as syn
from amm.services import scene_understanding as su
from amm.services import story_roles as roles_svc
from amm.services.story_evidence import FilmEvidence
from amm.stages import _llm

STORY_SCENES_JSON = "story/scenes.json"
STORY_ROLES_JSON = "story/roles.json"


def _llm_failure(exc: LLMError) -> StageError:
    if isinstance(exc, LLMUnavailable):
        return NonRetryableError(str(exc))
    return StageError(str(exc))


def _evidence(ctx: StageContext, letterbox: Any = None) -> FilmEvidence:
    with ctx.db() as s:
        return FilmEvidence.load(s, ctx.movie_dir, ctx.movie.id, letterbox=letterbox)


def _disabled(ctx: StageContext, why: str) -> dict[str, Any]:
    ctx.log(f"skipped: {why}", "warning")
    return {"files": [], "available": False, "reason": why, "metrics": {"available": False}}


# --------------------------------------------------------------------------------------------
class SceneUnderstandingConfig(_llm.LLMStageConfig):
    min_type_confidence: float
    keyframes_min: int
    keyframes_max: int
    keyframe_every_s: float
    frame_width: int
    max_lines: int
    open_threads: int
    skip_regions: list[str]


def su_config(cfg: SceneUnderstandingConfig) -> su.SUConfig:
    return su.SUConfig(
        min_type_confidence=cfg.min_type_confidence,
        keyframes_min=cfg.keyframes_min,
        keyframes_max=cfg.keyframes_max,
        keyframe_every_s=cfg.keyframe_every_s,
        frame_width=cfg.frame_width,
        max_lines=cfg.max_lines,
        open_threads=cfg.open_threads,
        skip_regions=tuple(cfg.skip_regions),
    )


@register
class SceneUnderstandingStage(Stage):
    name = "scene_understanding"
    version = "1"
    depends_on = (
        "refine_scenes",
        "characters",
        "emotion_fusion",
        "cinematography",
        "visual_tags",
        "bgm_cues",
        "audio_events",
    )
    resource = "io"
    overlap = True  # waits on the API; pose_energy runs meanwhile
    config_model = SceneUnderstandingConfig
    label = "Scene understanding (LLM)"
    description = "Per scene: types, genre mix, summary, function, emotions, dialogue impact"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return _llm.fingerprint("scene_understanding")

    def evidence(self, ctx: StageContext) -> FilmEvidence:
        return _evidence(ctx, ctx.upstream["cinematography"].get("letterbox"))

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: SceneUnderstandingConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            return _disabled(ctx, "LLM provider is 'none'")
        scfg = su_config(cfg)
        prompt = _llm.prompt("scene_understanding")
        provider = _llm.make_provider(cfg, su.PURPOSE)
        ev = self.evidence(ctx)
        n = len(ev.scenes)
        cost = {"usd": 0.0, "live": 0}

        def on_scene(i: int, a: Any, res: Any) -> None:
            if res is not None:
                cost["usd"] += res.cost_usd
                cost["live"] += 0 if res.cached else 1
            label = (
                a.scene_types[0].type
                if a and a.scene_types
                else ("skipped" if a is None else "untyped")
            )
            ctx.progress((i + 1) / max(1, n), f"scene {i + 1}/{n}: {label}")

        ctx.log(f"{n} scenes via {provider.name} ({provider.model}), prompt {prompt.tag}")
        try:
            results = su.analyse(
                ev,
                provider,
                prompt,
                scfg,
                cache_dir=_llm.cache_dir(ctx, su.PURPOSE),
                budget=_llm.budget(ctx),
                sessions=ctx._sessions,
                should_stop=lambda: ctx.cancelled,
                on_scene=on_scene,
            )
        except InterruptedError:
            ctx.check_cancelled()
            raise
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        with ctx.db() as s:
            counts = su.persist(s, ev, results, scfg, prompt.tag)
        types: dict[str, int] = {}
        for a, _ in results:
            for t in a.scene_types if a else []:
                if t.confidence >= 0.5:
                    types[t.type] = types.get(t.type, 0) + 1
        summary = {
            "provider": provider.name,
            "model": provider.model,
            "prompt": prompt.tag,
            "scenes": counts["scenes"],
            "impact_lines": counts["impact_lines"],
            "live_calls": cost["live"],
            "cost_usd": round(cost["usd"], 4),
            "types": dict(sorted(types.items(), key=lambda kv: -kv[1])),
        }
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(STORY_SCENES_JSON) as tmp:
            tmp.write_text(json.dumps(summary, indent=1))
        ctx.log(
            f"{counts['scenes']} scenes analysed ({cost['live']} live calls, "
            f"${cost['usd']:.3f}); {counts['impact_lines']} notable lines"
        )
        return {
            "files": [STORY_SCENES_JSON],
            **summary,
            "metrics": {
                k: summary[k] for k in ("scenes", "impact_lines", "live_calls", "cost_usd", "model")
            },
        }


# --------------------------------------------------------------------------------------------
class RolesConfig(_llm.LLMStageConfig):
    max_characters: int
    min_theme_cues: int
    impact_min: float
    min_confidence: float


@register
class RolesStage(Stage):
    name = "roles"
    version = "1"
    depends_on = ("scene_understanding", "characters", "bgm_cues")
    resource = "io"
    config_model = RolesConfig
    label = "Story roles (LLM)"
    description = "Hero, heroine, villains, BGM themes -> characters, key segments"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return _llm.fingerprint("roles")

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: RolesConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            return _disabled(ctx, "LLM provider is 'none'")
        rcfg = roles_svc.RolesConfig(
            max_characters=cfg.max_characters,
            min_theme_cues=cfg.min_theme_cues,
            impact_min=cfg.impact_min,
            min_confidence=cfg.min_confidence,
        )
        prompt = _llm.prompt("roles")
        provider = _llm.make_provider(cfg, roles_svc.PURPOSE)
        ev = _evidence(ctx)
        ctx.progress(0.1, f"deciding roles via {provider.model}")
        try:
            ans, meta, chars = roles_svc.decide(
                ev,
                provider,
                prompt,
                rcfg,
                cache_dir=_llm.cache_dir(ctx, roles_svc.PURPOSE),
                budget=_llm.budget(ctx),
                sessions=ctx._sessions,
            )
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        with ctx.db() as s:
            counts = roles_svc.persist(s, ev, ans, meta, chars, rcfg)
        with ctx.db() as s:
            from amm.db.models import Movie

            mv = s.get(Movie, ctx.movie.id)

            assert mv is not None

            story = dict(mv.story or {})
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        out = {k: story.get(k) for k in ("roles", "themes", "key_segments", "roles_meta")}
        with ctx.atomic(STORY_ROLES_JSON) as tmp:
            tmp.write_text(json.dumps(out, indent=1, ensure_ascii=False))
        for r in story.get("roles") or []:
            ctx.log(f"{r['role']}: {r['name']} ({r['confidence']:.2f})")
        for k in story.get("key_segments") or []:
            ctx.log(
                f"{k['kind']}: scenes {k['start_scene'] + 1}-{k['end_scene'] + 1} "
                f"({k['start_s']:.0f}-{k['end_s']:.0f} s, {k['confidence']:.2f})"
            )
        hero = next((r["name"] for r in story.get("roles") or [] if r["role"] == "hero"), None)
        return {
            "files": [STORY_ROLES_JSON],
            **counts,
            "cost_usd": meta["cost_usd"],
            "model": meta["model"],
            "metrics": {**counts, "hero": hero, "cost_usd": meta["cost_usd"]},
        }


# --------------------------------------------------------------------------------------------
class MovieSynthesisConfig(_llm.LLMStageConfig):
    lines_per_scene: int


@register
class MovieSynthesisStage(Stage):
    name = "movie_synthesis"
    version = "1"
    depends_on = ("roles",)
    resource = "io"
    config_model = MovieSynthesisConfig
    label = "Movie synthesis (LLM)"
    description = "Plot, acts, themes, genre, tone, audience, what worked / didn't"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return _llm.fingerprint("movie_synthesis")

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: MovieSynthesisConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            return _disabled(ctx, "LLM provider is 'none'")
        prompt = _llm.prompt("movie_synthesis")
        provider = _llm.make_provider(cfg, syn.PURPOSE)
        ev = _evidence(ctx)
        from amm.db.models import Movie

        with ctx.db() as s:
            mv = s.get(Movie, ctx.movie.id)
            assert mv is not None
            story = dict(mv.story or {})
        ctx.progress(0.1, f"synthesising via {provider.model}")
        try:
            ans, meta = syn.synthesise(
                ev,
                story,
                provider,
                prompt,
                syn.SynthesisConfig(lines_per_scene=cfg.lines_per_scene),
                cache_dir=_llm.cache_dir(ctx, syn.PURPOSE),
                budget=_llm.budget(ctx),
                sessions=ctx._sessions,
            )
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        data = {**ans.model_dump(), "meta": meta}
        with ctx.db() as s:
            m = s.get(Movie, ctx.movie.id)
            assert m is not None
            m.story = {**(m.story or {}), "synthesis": data}
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(syn.SYNTHESIS_JSON) as tmp:
            tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        ctx.log(f"logline: {ans.logline}")
        return {
            "files": [syn.SYNTHESIS_JSON],
            "genre": ans.genre.primary,
            "cost_usd": meta["cost_usd"],
            "model": meta["model"],
            "metrics": {
                "genre": ans.genre.primary,
                "acts": len(ans.acts),
                "cost_usd": meta["cost_usd"],
            },
        }
