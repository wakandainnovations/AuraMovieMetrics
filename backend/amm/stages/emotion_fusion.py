"""emotion_fusion: expressed emotion per time step, per line and per scene (PLAN.md §4.2), each
with its per-source contributions (amm/services/emotion_fusion, emotion_math).

* Steps (`step_s`, default 0.5 s): face mix (size x centrality x speaking) + the line's voice and
  text + the BGM cue's mood + audio events, fused by reliability x confidence, smoothed, nuances
  from the mapping rules → `emotion/steps.parquet` (families, nuances, intensity, valence,
  arousal, each source's share / families / intensity), series `emotion.expressed` (a column per
  expressed family) and `emotion.affect` (valence, arousal, intensity).
* Lines: the speaker's face + voice + text → `utterances.data.emotion`.
* Scenes: time-integrated face / voice / text + music mood + events + the visual-mood hook (P12)
  → `scenes.expressed_emotion` (with the peak moment).
* Faces: each face reading's family / nuance / intensity → `emotion/faces.parquet` (overlay).
* `emotion/summary.json`: film-level mix and per-source calibration statistics.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select, update

from amm.db.models import AudioEvent, BgmCue, Character, FaceTrack, Scene, Utterance
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import emotion_fusion as ef
from amm.services import emotion_math as em


class FaceWeightConfig(StageConfig):
    size_lo: float
    size_hi: float
    size_floor: float
    center_falloff: float
    speaking_boost: float


class SourceWeights(StageConfig):
    face: float
    voice: float
    text: float
    music: float = 0.0
    events: float = 0.0
    visual: float = 0.0


class EmotionFusionConfig(StageConfig):
    step_s: float
    smooth_s: float
    weights: SourceWeights
    line_weights: SourceWeights
    scene_weights: SourceWeights
    face_weight: FaceWeightConfig
    speaking_p: float
    speaker_bonus: float
    music_energy_floor: float
    event_conf_lo: float
    event_conf_hi: float
    min_step_weight: float
    scene_intensity_floor: float


@register
class EmotionFusionStage(Stage):
    name = "emotion_fusion"
    version = "2"  # v2: + the visual mood of `cinematography` (P12)
    depends_on = ("facial_emotion", "speech_emotion", "text_emotion", "active_speaker",
                  "characters", "bgm_cues", "audio_events", "refine_scenes",
                  "cinematography")  # fmt: skip
    resource = "cpu"
    config_model = EmotionFusionConfig
    label = "Emotion fusion"
    description = "Face + voice + text + music → expressed emotion per moment, line and scene"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.emotion_map import mapping_hash

        return {"emotion_mapping": mapping_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: EmotionFusionConfig = ctx.config
        space = em.get_space()
        p = self._params(cfg)
        duration = float(ctx.movie.duration_s or 0.0)

        ctx.progress(0.05, "loading readings")
        with ctx.db() as s:
            lines, langs, voice_by, text_by = self._lines(ctx, s)
            clusters = select(Utterance.id, Utterance.speaker_cluster).where(
                Utterance.movie_id == ctx.movie.id, Utterance.speaker_cluster.is_not(None)
            )
            voice_of = {int(r.id): f"voice:{r.speaker_cluster}" for r in s.execute(clusters)}
            track_char = {int(t): c for t, c in s.execute(
                select(FaceTrack.track_id, FaceTrack.character_id)
                .where(FaceTrack.movie_id == ctx.movie.id)).all()}  # fmt: skip
            cues = [ef.Cue(r.start_s, r.end_s, dict(r.mood or {}), float(r.energy or 0.0))
                    for r in s.scalars(select(BgmCue).where(BgmCue.movie_id == ctx.movie.id)
                                       .order_by(BgmCue.start_s))]  # fmt: skip
            events = [
                ef.Event(r.start_s, r.end_s, r.label, float(r.confidence))
                for r in s.scalars(
                    select(AudioEvent)
                    .where(AudioEvent.movie_id == ctx.movie.id)
                    .order_by(AudioEvent.start_s)
                )
            ]
            scenes = [
                (r.id, r.idx, r.start_s, r.end_s)
                for r in s.scalars(
                    select(Scene).where(Scene.movie_id == ctx.movie.id).order_by(Scene.idx)
                )
            ]
        faces, fps = self._faces(ctx, space, p, track_char)
        duration = max(duration, faces.t.max(initial=0.0), max((ln.end for ln in lines),
                                                               default=0.0))  # fmt: skip
        voiced = [ln for ln in lines if (voice_by.get(ln.id) or {}).get("probs")]
        fixed = dict(zip((ln.id for ln in voiced), ef.voice_baseline(
            space, [voice_by[ln.id]["probs"] for ln in voiced],
            [ln.speaker_key or voice_of.get(ln.id) for ln in voiced]), strict=True))  # fmt: skip
        for ln in lines:
            v = voice_by.get(ln.id)
            t = text_by.get(ln.id)
            ln.voice = (
                ef.voice_reading(
                    space,
                    fixed.get(ln.id),
                    (v or {}).get("prosody"),
                    p.line_weights["voice"],
                    langs.get(ln.id),
                )
                if v
                else None
            )
            ln.text = (
                ef.text_reading(
                    space,
                    (t or {}).get("en"),
                    (t or {}).get("original"),
                    langs.get(ln.id),
                    p.line_weights["text"],
                )
                if t
                else None
            )

        ctx.progress(0.2, "fusing per step")
        steps = ef.fuse_steps(space, duration, faces, lines, cues, events, p)
        ctx.check_cancelled()

        ctx.progress(0.55, "fusing per line")
        line_views = self._fuse_lines(space, faces, lines, track_char, cues, events, p)
        ctx.progress(0.7, "fusing per scene")
        scene_views, visual_status = self._fuse_scenes(ctx, space, scenes, steps, lines, cues,
                                                       events, p)  # fmt: skip
        ctx.progress(0.8, "writing")
        self._write_steps(ctx, space, steps)
        n_faces = self._write_faces(ctx, space, faces)
        with ctx.db() as s:
            self._store(ctx, s, space, steps, line_views, scene_views)
        summary = self._summary(space, steps, faces, lines, line_views, scene_views, visual_status)
        with ctx.atomic(ef.SUMMARY_JSON) as tmp:
            Path(tmp).write_text(json.dumps(summary, separators=(",", ":")))
        mix = summary["film"]["families"]
        ctx.log(
            f"{len(steps.t)} steps ({summary['film']['coverage']:.0%} with evidence), "
            f"{len(line_views)} lines, {len(scene_views)} scenes, {n_faces} faces; film mix "
            + ", ".join(f"{k} {v:.0%}" for k, v in list(mix.items())[:5])
            + f"; visual mood: {visual_status}"
        )
        return {
            "files": [ef.STEPS_PARQUET, ef.FACES_PARQUET, ef.SUMMARY_JSON],
            "steps_parquet": ef.STEPS_PARQUET,
            "faces_parquet": ef.FACES_PARQUET,
            "summary_json": ef.SUMMARY_JSON,
            "step_s": p.step_s,
            "face_fps": fps,
            "mapping_version": space.mapping.version,
            "metrics": {
                "steps": len(steps.t),
                "coverage": summary["film"]["coverage"],
                "lines": len(line_views),
                "scenes": len(scene_views),
                "faces": n_faces,
                "film_top": list(mix)[:3],
                "visual": visual_status,
            },
        }

    # -- inputs -------------------------------------------------------------------------------
    @staticmethod
    def _params(cfg: EmotionFusionConfig) -> ef.Params:
        return ef.Params(
            step_s=cfg.step_s, smooth_s=cfg.smooth_s, weights=cfg.weights.model_dump(),
            line_weights=cfg.line_weights.model_dump(),
            scene_weights=cfg.scene_weights.model_dump(),
            face=em.FaceWeightParams(**cfg.face_weight.model_dump()),
            speaking_p=cfg.speaking_p, speaker_bonus=cfg.speaker_bonus,
            music_energy_floor=cfg.music_energy_floor, event_conf_lo=cfg.event_conf_lo,
            event_conf_hi=cfg.event_conf_hi, min_step_weight=cfg.min_step_weight,
            scene_intensity_floor=cfg.scene_intensity_floor,
        )  # fmt: skip

    def _faces(self, ctx: StageContext, space: em.EmotionSpace, p: ef.Params,
               track_char: dict[int, int | None]) -> tuple[ef.FaceReadings, float]:  # fmt: skip
        from amm.services.active_speaker import load_scores, window_mean
        from amm.services.face_emotion import load_face_readings

        fe_out = ctx.upstream["facial_emotion"]
        tab = load_face_readings(ctx.path(fe_out["face_parquet"]))
        labels = tuple(fe_out["labels"])
        fps = 4.0
        try:
            plan = json.loads(ctx.path("faces/characters_plan.json").read_text())
            fps = float(plan.get("fps") or fps)
        except (OSError, json.JSONDecodeError):
            pass
        speaking = np.zeros(len(tab["t"]))
        asd_rel = ctx.upstream["active_speaker"].get("asd_parquet")
        if asd_rel and ctx.path(asd_rel).is_file() and len(tab["t"]):
            scores = load_scores(ctx.path(asd_rel))
            for i, (tr, t) in enumerate(zip(tab["track"], tab["t"], strict=True)):
                ts = scores.get(int(tr))
                if ts is not None:
                    m, nf = window_mean(ts, float(t), float(t) + 1.0 / fps)
                    speaking[i] = m if nf else 0.0
        group = [track_char.get(int(t)) or -1 for t in tab["track"]]
        return ef.face_readings(space, tab, labels, speaking, p, group), fps

    def _lines(
        self, ctx: StageContext, s: Any
    ) -> tuple[list[ef.Line], dict[int, str | None], dict[int, Any], dict[int, Any]]:
        keys = {str((c.stats or {}).get("key")): c.id for c in s.scalars(
            select(Character).where(Character.movie_id == ctx.movie.id))}  # fmt: skip
        rows = s.execute(
            select(Utterance.id, Utterance.start_s, Utterance.end_s, Utterance.language,
                   Utterance.data)
            .where(Utterance.movie_id == ctx.movie.id, Utterance.kind == "dialogue")
            .order_by(Utterance.start_s)
        ).all()  # fmt: skip
        lines, langs = [], {}
        for r in rows:
            key = ((r.data or {}).get("speaker_id") or {}).get("key")
            lines.append(ef.Line(int(r.id), float(r.start_s), float(r.end_s), key,
                                 keys.get(str(key)) if key else None))  # fmt: skip
            langs[int(r.id)] = r.language

        def by_id(stage: str, key: str) -> dict[int, Any]:
            rel = ctx.upstream[stage].get(key)
            if not rel or not ctx.path(rel).is_file():
                return {}
            doc = json.loads(ctx.path(rel).read_text())
            return {int(x["id"]): x for x in doc.get("lines", [])}

        return lines, langs, by_id("speech_emotion", "voice_json"), by_id("text_emotion",
                                                                         "text_json")  # fmt: skip

    # -- fusion -------------------------------------------------------------------------------
    def _fuse_lines(self, space: em.EmotionSpace, faces: ef.FaceReadings,
                    lines: list[ef.Line], track_char: dict[int, int | None], cues: list[ef.Cue],
                    events: list[ef.Event], p: ef.Params) -> dict[int, dict[str, Any]]:  # fmt: skip
        cue_starts = np.asarray([c.start for c in cues])
        out: dict[int, dict[str, Any]] = {}
        for ln in lines:
            face = ef.line_face(space, faces, ln, track_char, p)
            mid = (ln.start + ln.end) / 2
            j = int(np.searchsorted(cue_starts, mid, "right")) - 1 if len(cues) else -1
            mood = cues[j].mood if j >= 0 and cues[j].end > mid else {}
            evs = frozenset(e.label for e in events if e.end > ln.start and e.start < ln.end)
            fu = ef.fuse_line(space, ln, face, em.Context(music=mood, events=evs))
            if fu is not None:
                out[ln.id] = em.fused_view(space, fu)
        return out

    def _fuse_scenes(self, ctx: StageContext, space: em.EmotionSpace, scenes: list[Any],
                     steps: ef.Steps, lines: list[ef.Line], cues: list[ef.Cue],
                     events: list[ef.Event], p: ef.Params
                     ) -> tuple[dict[int, dict[str, Any]], str]:  # fmt: skip
        spans = [(float(a), float(b)) for _, _, a, b in scenes]
        visual: list[dict[str, float] | None] = [None] * len(scenes)
        providers = ef.visual_providers()
        status = "no provider (P12)" if not providers else ""
        for name, fn in providers.items():
            try:
                got = fn(ctx, spans)
            except Exception as exc:  # a hook must not break the fusion
                ctx.log(f"visual mood provider {name} failed: {exc}", "warning")
                continue
            for i, v in enumerate(got[: len(scenes)]):
                if v and visual[i] is None:
                    visual[i] = dict(v)
            status = name
        out: dict[int, dict[str, Any]] = {}
        for (sid, _, a, b), vis in zip(scenes, visual, strict=True):
            rs, cctx = ef.scene_sources(space, a, b, steps, lines, cues, events, vis, p)
            fu = em.fuse(space, rs, cctx)
            if fu is not None:
                out[int(sid)] = ef.scene_view(space, fu, a, b, steps,
                                              "used" if vis else status)  # fmt: skip
        return out, status

    # -- outputs ------------------------------------------------------------------------------
    def _write_steps(self, ctx: StageContext, space: em.EmotionSpace, steps: ef.Steps) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        from amm.services.series import write_series

        cols = ef.steps_columns(space, steps)
        with ctx.atomic(ef.STEPS_PARQUET) as tmp:
            pq.write_table(pa.table(cols), tmp, compression="zstd")
        hz = 1.0 / (steps.t[1] - steps.t[0]) if len(steps.t) > 1 else 1.0
        expressed = [f for i, f in enumerate(space.families) if space.expressed[i]]
        with ctx.db() as s:
            write_series(s, ctx.movie_dir, ctx.movie.id, ef.SERIES_FAMILIES, steps.t,
                         {f: steps.fam[:, space.fam_index(f)] for f in expressed}, hz,
                         self.version, {"mapping_version": space.mapping.version})  # fmt: skip
            write_series(s, ctx.movie_dir, ctx.movie.id, ef.SERIES_AFFECT, steps.t,
                         {"valence": steps.valence, "arousal": steps.arousal,
                          "intensity": steps.intensity}, hz, self.version)  # fmt: skip

    def _write_faces(self, ctx: StageContext, space: em.EmotionSpace,
                     faces: ef.FaceReadings) -> int:  # fmt: skip
        import pyarrow.parquet as pq

        tab = ef.faces_table(space, faces)
        n = len(faces.t)
        with ctx.atomic(ef.FACES_PARQUET) as tmp:
            pq.write_table(tab, tmp, compression="zstd")
        return n

    def _store(
        self,
        ctx: StageContext,
        s: Any,
        space: em.EmotionSpace,
        steps: ef.Steps,
        lines: dict[int, dict[str, Any]],
        scenes: dict[int, dict[str, Any]],
    ) -> None:
        import sqlalchemy as sa
        from sqlalchemy.dialects.postgresql import JSONB

        # clear earlier fusion results (lines whose fusion now has no evidence)
        s.execute(update(Utterance).where(Utterance.movie_id == ctx.movie.id)
                  .values(data=Utterance.data.op("-")(sa.literal("emotion", sa.Text))))  # fmt: skip
        for uid, view in lines.items():
            s.execute(update(Utterance).where(Utterance.id == uid).values(
                data=Utterance.data.op("||")(sa.literal({"emotion": view}, JSONB))))  # fmt: skip
        s.execute(update(Scene).where(Scene.movie_id == ctx.movie.id).values(expressed_emotion={}))
        for sid, view in scenes.items():
            s.execute(update(Scene).where(Scene.id == sid).values(expressed_emotion=view))

    def _summary(
        self,
        space: em.EmotionSpace,
        steps: ef.Steps,
        faces: ef.FaceReadings,
        lines: list[ef.Line],
        line_views: dict[int, dict[str, Any]],
        scene_views: dict[int, dict[str, Any]],
        visual: str,
    ) -> dict[str, Any]:
        ok = steps.weight > 0
        w = np.where(ok, np.nan_to_num(steps.intensity), 0.0)
        mix = (steps.fam[:, : space.neutral] * w[:, None]).sum(0)
        mix = mix / mix.sum() if mix.sum() > 0 else mix

        def pct(x: np.ndarray) -> dict[str, float] | None:
            x = x[np.isfinite(x)]
            if not len(x):
                return None
            return {f"p{q}": round(float(np.percentile(x, q)), 3) for q in (10, 50, 90, 95)}

        vp = [em.peak(space, ln.voice.fam)[0] for ln in lines if ln.voice is not None]
        tp = [em.peak(space, ln.text.fam)[0] for ln in lines if ln.text is not None]
        fp = em.peak(space, faces.fam) if len(faces.t) else np.zeros(0)
        share_mean = {src: round(float(steps.shares[src][ok].mean()), 3) if ok.any() else 0.0
                      for src in ef.STEP_SOURCES}  # fmt: skip
        return {
            "mapping_version": space.mapping.version,
            "film": {
                "families": em.families_dict(space, np.r_[mix, 0.0]),
                "coverage": round(float(ok.mean()), 3),
                "mean_intensity": round(float(np.nanmean(steps.intensity[ok])), 1)
                if ok.any() else None,
                "mean_valence": round(float(np.nanmean(steps.valence[ok])), 3)
                if ok.any() else None,
                "source_share": share_mean,
            },
            # the top-family probability per source: what the intensity calibration ramps
            "calibration": {"face": pct(fp), "voice": pct(np.asarray(vp)),
                            "text": pct(np.asarray(tp))},
            "lines": {"fused": len(line_views), "dialogue": len(lines),
                      "with_face": sum(1 for v in line_views.values() if "face" in v["sources"])},
            "scenes": {"fused": len(scene_views),
                       "dominant": _count(v["family"] for v in scene_views.values())},
            "visual": visual,
        }  # fmt: skip


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
