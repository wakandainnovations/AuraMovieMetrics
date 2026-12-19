"""scenes: group shots into scenes (see `amm.services.scenes` for the algorithm and the hooks).

Writes `scenes/plan.json`: every shot boundary's signals and score, the chosen boundaries and the
config used. The API re-derives scenes from it after a human split/merge, without re-running
models. Then it replaces the movie's `scenes` rows with human edits applied. Per-scene analysis
from later stages is kept for scenes whose span did not change.

P06/P07: add your stage to `depends_on` and publish `outputs.scene_features.{audio|transcript}`
(a per-second parquet: `t` + feature columns). The audio/transcript signals pick it up.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import scenes as svc


@register
class ScenesStage(Stage):
    name = "scenes"
    version = "1"
    depends_on = ("shots", "shot_embeddings", "credit_regions", "audio_features", "diarization")
    resource = "cpu"
    config_model = svc.ScenesConfig  # type: ignore[assignment]
    label = "Scenes"
    description = "Shots → scenes (visual, transition, audio and transcript signals)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.stages.shot_embeddings import load_shot_embeddings

        cfg: svc.ScenesConfig = ctx.config
        shots = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())["shots"]
        emb = load_shot_embeddings(ctx.path(ctx.upstream["shot_embeddings"]["npz"]))
        duration = float(shots[-1]["end_s"]) if shots else 0.0
        with ctx.db() as s:
            regions = svc.load_regions(s, ctx.movie.id)
        inp = svc.SceneInputs(
            shots=shots,
            shot_mean=np.asarray(emb["shot_mean"], dtype=np.float32),
            regions=regions,
            upstream=ctx.upstream,
            movie_dir=ctx.movie_dir,
            duration=duration,
        )
        ctx.progress(0.1, "scoring shot boundaries")
        plan = svc.plan_scenes(inp, cfg)
        ctx.path("scenes").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(svc.PLAN_JSON) as tmp:
            tmp.write_text(json.dumps(plan.to_json(), separators=(",", ":")))
        for name, why in plan.unavailable.items():
            ctx.log(f"signal {name!r} unavailable: {why}", "debug")

        ctx.progress(0.7, "applying human edits")
        with ctx.db() as s:
            edits = svc.load_edits(s, ctx.movie.id)
            # P13: keep the LLM refinements made for this exact plan (refine_scenes re-runs
            # downstream anyway when the plan changed)
            refined = svc.apply_refinements(plan, svc.load_refinements(ctx.movie_dir, plan))
            choices, outcomes = svc.apply_edits(refined, edits)
            rows = svc.build_scenes(choices, shots, duration, regions)
            n = svc.persist_scenes(s, ctx.movie.id, rows)

        lengths = [r.end_s - r.start_s for r in rows]
        confs = [r.confidence for r in rows[1:]]
        ctx.log(
            f"{n} scenes from {len(shots)} shots (median {np.median(lengths):.0f} s; "
            f"signals: {', '.join(plan.weights) or 'none'}; {len(edits)} human edit(s))"
            if rows
            else "no scenes (no shots)"
        )
        return {
            "files": [svc.PLAN_JSON],
            "plan": svc.PLAN_JSON,
            "count": n,
            "signals": sorted(plan.weights),
            "unavailable": plan.unavailable,
            "edits": len(edits),
            "edits_unapplied": sum(1 for o in outcomes if o.applied_s is None),
            "metrics": {
                "scenes": n,
                "median_scene_s": round(float(np.median(lengths)), 1) if lengths else None,
                "mean_confidence": round(float(np.mean(confs)), 3) if confs else None,
                "signals": sorted(plan.weights),
            },
        }

    def outputs_ok(self, ctx: StageContext, outputs: dict[str, Any]) -> bool:
        if not super().outputs_ok(ctx, outputs):
            return False
        from sqlalchemy import func, select

        from amm.db.models import Scene

        with ctx.db() as s:
            n = s.scalar(
                select(func.count()).select_from(Scene).where(Scene.movie_id == ctx.movie.id)
            )
        return bool(n) or outputs.get("count") == 0
