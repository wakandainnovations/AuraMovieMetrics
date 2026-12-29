"""scene_scores: per-scene scores from the Virtual Audience and the craft signals (P14).

For every scene: the headline emotion score, craft scores (pacing vs its type's norm,
cinematography, BGM fit, sound, performance intensity, dialogue), the rubric score for each of
its types that has a rubric (taxonomy/rubrics), memorability, the drag flag, the skippable
probability and novelty (embedding distance to the benchmark library's scenes, else to the rest
of the film). Each score keeps its inputs and a rationale → `scenes.scores`.
`scores/summary.json` lists the film's drag scenes, the best and worst scenes and the rubric
scores of its key segments.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select, update

from amm.db.models import AudioEvent, BgmCue, Scene, Shot, Utterance
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import benchmarks as bm
from amm.services import scene_scores as ss
from amm.services.scene_signals import SceneCtx
from amm.stages.audience_model import STEPS_PARQUET, load_roles_on

SUMMARY_JSON = "scores/summary.json"
SCORES_VERSION = "3"
SERIES = (
    "emotion.affect",
    "audio.loudness",
    "audio.class",
    "audio.intelligibility",
    "audio.dynamics",
    "audio.music_energy",
    "visual.cut_rate",
    "visual.motion",
    "visual.aesthetic",
    "visual.pose",
    "audio.events",
)


class SceneScoresConfig(StageConfig):
    min_type_confidence: float  # rubrics are scored for scene types at least this confident
    skip_regions: list[str]  # scenes in these regions get no scores


@register
class SceneScoresStage(Stage):
    name = "scene_scores"
    version = SCORES_VERSION
    depends_on = ("audience_model",)
    resource = "cpu"
    config_model = SceneScoresConfig
    label = "Scene scores"
    description = "Emotion, craft, rubric, memorability, drag, skippable and novelty per scene"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.services.tuning import active_hash
        from amm.taxonomy.audience import audience_hash, rubrics_hash
        from amm.taxonomy.music_moods import music_moods_hash

        out = {
            "audience": audience_hash(),
            "rubrics": rubrics_hash(),
            "music_moods": music_moods_hash(),
        }
        tuned = active_hash("scene_emotion")
        if tuned != "baseline":  # only when a tuned version is active (keeps old fingerprints)
            out["tuning"] = tuned
        return out

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.series import read_series, series_relpath
        from amm.taxonomy.audience import load_audience, load_rubrics

        cfg: SceneScoresConfig = ctx.config
        from amm.services.tuning import active_weights

        tax, rubrics = load_audience(), load_rubrics()
        tuned = active_weights("scene_emotion")  # P18 tuner: an activated version wins
        if tuned:
            w = {k: float(tuned.get(k, v)) for k, v in tax.scores.emotion.items()}
            tax = tax.model_copy(update={"scores": tax.scores.model_copy(update={"emotion": w})})
        mid = ctx.movie.id
        ctx.progress(0.05, "loading")
        series: dict[str, dict[str, np.ndarray]] = {}
        for key in SERIES:
            path = ctx.path(series_relpath(key))
            if path.is_file():
                sd = read_series(path)
                series[key] = {"t": sd.t, **sd.columns}
        steps = self._steps(ctx)

        with ctx.db() as s:
            scenes = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
            shots = [
                {"start": float(r.start_s), "end": float(r.end_s), "cin": r.cinematography or {}}
                for r in s.scalars(select(Shot).where(Shot.movie_id == mid).order_by(Shot.idx))
            ]
            lines = [
                {
                    "start": float(r.start_s),
                    "end": float(r.end_s),
                    "kinds": {
                        str(k): float(v) for k, v in ((r.impact or {}).get("kinds") or {}).items()
                    },
                    "words": len((r.text_en or r.text_original or "").split()),
                }
                for r in s.scalars(
                    select(Utterance)
                    .where(Utterance.movie_id == mid, Utterance.kind == "dialogue")
                    .order_by(Utterance.start_s)
                )
            ]
            events = [
                (float(r.start_s), str(r.label), float(r.confidence))
                for r in s.execute(
                    select(AudioEvent.start_s, AudioEvent.label, AudioEvent.confidence).where(
                        AudioEvent.movie_id == mid
                    )
                )
            ]
            cues = [
                {
                    "start": float(c.start_s),
                    "end": float(c.end_s),
                    "role": c.theme_role,
                    "drops": [float(x["t"]) for x in (c.data or {}).get("drops") or [] if "t" in x],
                }
                for c in s.scalars(select(BgmCue).where(BgmCue.movie_id == mid))
            ]
            roles_on = load_roles_on(s, mid)
            own = bm.scene_embeddings(s, ctx.movie_dir, mid)
            refs = bm.reference_scenes(s, ctx.movie_dir.parent, mid, own[0]) if own else []
        ref = self._novelty_ref(own, refs, scenes)

        story = [sc for sc in scenes if sc.region not in cfg.skip_regions]
        means = [
            float(sc.engagement["mean"])
            for sc in story
            if (sc.engagement or {}).get("mean") is not None
        ]
        film = ss.Film(float(np.median(means)) if means else 50.0, cfg.min_type_confidence)
        duration = max(
            float(ctx.movie.duration_s or 0.0), max((sc.end_s for sc in scenes), default=0.0)
        )
        ctx.progress(0.3, f"scoring {len(story)} scenes")
        out: dict[int, dict[str, Any]] = {}
        for k, sc in enumerate(story):
            ctx.check_cancelled()
            sctx = self._ctx(sc, duration, shots, lines, events, roles_on, cues, series, steps)
            emb = own[1].get(int(sc.idx)) if own else None
            res = ss.score_scene(sctx, tax, rubrics, film, emb, ref)
            out[int(sc.id)] = {"version": SCORES_VERSION, "taxonomy": tax.version, **res}
            ctx.progress(0.3 + 0.6 * (k + 1) / max(1, len(story)))
        with ctx.db() as s:
            s.execute(update(Scene).where(Scene.movie_id == mid).values(scores={}))
            for sid, v in out.items():
                s.execute(update(Scene).where(Scene.id == sid).values(scores=v))
        summary = self._summary(scenes, out, ref.basis, len(refs), film)
        with ctx.atomic(SUMMARY_JSON) as tmp:
            Path(tmp).write_text(json.dumps(summary, separators=(",", ":")))
        ctx.log(
            f"{len(out)} scenes scored; {summary['drag_count']} drag; novelty vs "
            f"{ref.basis} ({len(refs)} library scenes)"
        )
        return {
            "files": [SUMMARY_JSON],
            "summary_json": SUMMARY_JSON,
            "metrics": {
                "scenes": len(out),
                "drag": summary["drag_count"],
                "novelty_basis": ref.basis,
                "library_scenes": len(refs),
                "mean_emotion": summary["mean_emotion"],
            },
        }

    # -- inputs -------------------------------------------------------------------------------
    def _steps(self, ctx: StageContext) -> dict[str, np.ndarray]:
        import pyarrow.parquet as pq

        rel = ctx.upstream.get("audience_model", {}).get("steps_parquet", STEPS_PARQUET)
        path = ctx.path(rel)
        if not path.is_file():
            return {}
        tab = pq.read_table(path)
        return {c: tab.column(c).to_numpy() for c in tab.column_names}

    @staticmethod
    def _ctx(
        sc: Scene,
        duration: float,
        shots: list[dict[str, Any]],
        lines: list[dict[str, Any]],
        events: list[tuple[float, str, float]],
        roles_on: dict[str, list[tuple[float, float]]],
        cues: list[dict[str, Any]],
        series: dict[str, dict[str, np.ndarray]],
        steps: dict[str, np.ndarray],
    ) -> SceneCtx:
        a, b = float(sc.start_s), float(sc.end_s)
        types: dict[str, float] = {}
        for t in sc.scene_types or []:
            if isinstance(t, dict) and t.get("type"):
                types[str(t["type"])] = max(
                    types.get(str(t["type"]), 0.0), float(t.get("confidence") or 0.0)
                )
        st: dict[str, np.ndarray] = {}
        if steps:
            m = (steps["t"] >= a) & (steps["t"] < b)
            st = {k: v[m] for k, v in steps.items()}
        mid_in = [ln for ln in lines if a <= (ln["start"] + ln["end"]) / 2 < b]
        return SceneCtx(
            idx=int(sc.idx),
            start=a,
            end=b,
            film_duration=duration,
            types=types,
            visual=sc.visual or {},
            expressed=sc.expressed_emotion or {},
            llm=sc.llm_analysis or {},
            engagement=sc.engagement or {},
            audience=sc.audience_emotion or {},
            shots=[x for x in shots if x["end"] > a and x["start"] < b],
            lines=mid_in,
            events=[e for e in events if a <= e[0] < b],
            roles_on=roles_on,
            theme_cues=cues,
            series=series,
            steps=st,
        )

    @staticmethod
    def _novelty_ref(
        own: tuple[str, dict[int, np.ndarray]] | None, refs: list[bm.RefScene], scenes: list[Scene]
    ) -> ss.NoveltyRef:
        if refs:
            return ss.NoveltyRef(
                "library",
                np.stack([r.emb for r in refs]),
                [
                    {
                        "movie_id": r.movie_id,
                        "title": r.title,
                        "label": r.label,
                        "idx": r.idx,
                        "type": r.type,
                    }
                    for r in refs
                ],
            )
        if own and own[1]:
            types = {int(sc.idx): bm.top_type(sc.scene_types) for sc in scenes}
            keys = sorted(own[1])
            return ss.NoveltyRef(
                "film",
                np.stack([own[1][k] for k in keys]),
                [
                    {"movie_id": None, "title": None, "label": None, "idx": k, "type": types.get(k)}
                    for k in keys
                ],
            )
        return ss.NoveltyRef("none", None, [])

    @staticmethod
    def _summary(
        scenes: list[Scene], out: dict[int, dict[str, Any]], basis: str, n_refs: int, film: ss.Film
    ) -> dict[str, Any]:
        rows = []
        for sc in scenes:
            v = out.get(int(sc.id))
            if not v:
                continue
            rows.append(
                {
                    "scene": sc.idx,
                    "start_s": sc.start_s,
                    "end_s": sc.end_s,
                    "type": bm.top_type(sc.scene_types),
                    "emotion": v["emotion"]["value"],
                    "rubric": (v["rubric"] or {}).get("value"),
                    "rubric_id": (v["rubric"] or {}).get("id"),
                    "drag": v["drag"]["flag"],
                    "skippable": v["skippable"]["value"],
                    "memorability": v["memorability"]["value"],
                    "novelty": v["novelty"]["value"],
                }
            )
        emo = [r["emotion"] for r in rows if r["emotion"] is not None]
        by = sorted((r for r in rows if r["emotion"] is not None), key=lambda r: -r["emotion"])
        return {
            "version": SCORES_VERSION,
            "scenes": len(rows),
            "mean_emotion": round(float(np.mean(emo)), 1) if emo else None,
            "film_median_engagement": round(film.median_engagement, 1),
            "drag_count": sum(1 for r in rows if r["drag"]),
            "drag": [r for r in rows if r["drag"]],
            "top": by[:8],
            "bottom": by[-8:][::-1],
            "rubrics": [r for r in rows if r["rubric_id"]],
            "novelty_basis": basis,
            "library_scenes": n_refs,
        }
