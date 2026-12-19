"""refine_scenes (P13): an LLM reviews uncertain scene boundaries and suggests merges/splits
(amm/services/scene_refine). Suggestions at confidence >= `apply_threshold` are applied by
re-deriving the scenes from the plan + refinements + human edits, and logged with their reason in
`scenes/refinements.json`.

It runs right after the transcript is translated and the speakers are named, **before** every
stage that computes per-scene results (characters, visual tags, cinematography, emotion fusion,
scene understanding), so all of them see the final boundaries.
"""

from __future__ import annotations

import json
from typing import Any

from amm.llm.provider import LLMError, LLMUnavailable
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import scene_refine as svc
from amm.services import scenes as scenes_svc
from amm.stages import _llm


class RefineScenesConfig(_llm.LLMStageConfig):
    enabled: bool
    merge_below: float
    short_scene_s: float
    split_above_s: float
    split_min_score: float
    split_per_scene: int
    max_candidates: int
    batch_size: int
    context_lines: int
    apply_threshold: float
    frame_width: int


def service_config(cfg: RefineScenesConfig, plan: scenes_svc.ScenePlan) -> svc.RefineConfig:
    return svc.RefineConfig(
        merge_below=cfg.merge_below,
        short_scene_s=cfg.short_scene_s,
        split_above_s=cfg.split_above_s,
        split_min_score=cfg.split_min_score,
        split_per_scene=cfg.split_per_scene,
        max_candidates=cfg.max_candidates,
        batch_size=cfg.batch_size,
        context_lines=cfg.context_lines,
        apply_threshold=cfg.apply_threshold,
        min_scene_s=float(plan.config.get("min_scene_s", 8.0)),
        frame_width=cfg.frame_width,
    )


@register
class RefineScenesStage(Stage):
    name = "refine_scenes"
    version = "1"
    depends_on = ("scenes", "shots", "translate", "speaker_identity")
    resource = "io"
    config_model = RefineScenesConfig
    label = "Scene refinement (LLM)"
    description = "LLM merge/split review of uncertain scene boundaries"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return _llm.fingerprint("refine_scenes", taxonomies=False)

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.story_evidence import FilmEvidence

        cfg: RefineScenesConfig = ctx.config
        plan_path = ctx.path(scenes_svc.PLAN_JSON)
        plan = scenes_svc.ScenePlan.from_json(json.loads(plan_path.read_text()))
        provider_name = _llm.resolve(cfg.provider)
        if not cfg.enabled or provider_name == "none":
            result: dict[str, Any] = {
                "plan_key": scenes_svc.plan_key(plan),
                "applied": [],
                "kept": [],
                "below_threshold": [],
                "candidates": [],
                "disabled": True,
            }
        else:
            scfg = service_config(cfg, plan)
            provider = _llm.make_provider(cfg, svc.PURPOSE)
            with ctx.db() as s:
                ev = FilmEvidence.load(s, ctx.movie_dir, ctx.movie.id, with_characters=False)
            ctx.progress(0.05, "reviewing uncertain boundaries")
            try:
                result = svc.review(
                    ev,
                    plan,
                    provider,
                    _llm.prompt("refine_scenes"),
                    scfg,
                    cache_dir=_llm.cache_dir(ctx, svc.PURPOSE),
                    budget=_llm.budget(ctx),
                    sessions=ctx._sessions,
                    should_stop=lambda: ctx.cancelled,
                    on_batch=lambda i, n: ctx.progress(
                        0.05 + 0.85 * (i + 1) / max(1, n), f"batch {i + 1}/{n}"
                    ),
                )
            except InterruptedError:
                ctx.check_cancelled()
                raise
            except LLMError as exc:
                # Refinement is optional: never block the per-scene stages behind it.
                kind = "unavailable" if isinstance(exc, LLMUnavailable) else "failed"
                ctx.log(f"LLM {kind}, keeping the automatic boundaries: {exc}", "warning")
                result = {
                    "plan_key": scenes_svc.plan_key(plan),
                    "applied": [],
                    "kept": [],
                    "below_threshold": [],
                    "candidates": [],
                    "error": str(exc)[:500],
                }
            result["provider"], result["model"] = provider.name, provider.model
        svc.write(ctx.movie_dir, result)
        with ctx.db() as s:
            n, _ = scenes_svc.rederive(s, ctx.movie_dir, ctx.movie.id)
        for r in result.get("applied", []):
            ctx.log(f"{r['op']} at {r['t']:.1f} s ({r['confidence']:.2f}): {r.get('why', '')}")
        summary = {
            "candidates": len(result.get("candidates", [])),
            "applied": len(result.get("applied", [])),
            "merges": sum(1 for r in result.get("applied", []) if r["op"] == "merge"),
            "splits": sum(1 for r in result.get("applied", []) if r["op"] == "split"),
            "below_threshold": len(result.get("below_threshold", [])),
            "scenes": n,
            "cost_usd": result.get("cost_usd", 0.0),
        }
        ctx.log(
            f"{summary['candidates']} candidates; applied {summary['merges']} merge(s) and "
            f"{summary['splits']} split(s); {n} scenes"
        )
        return {
            "files": [scenes_svc.REFINEMENTS_JSON],
            "refinements": scenes_svc.REFINEMENTS_JSON,
            **summary,
            "metrics": summary,
        }
