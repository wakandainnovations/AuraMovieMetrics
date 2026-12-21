"""audience_model: the Virtual Audience (P14, PLAN.md §6 heuristic v1) on a 1 s grid.

Reads the fused emotion (P11), audio (P06), visual (P12) series, the BGM cues and their roles,
who is on screen (P09 tracks + P13 story roles), line impact and the per-scene LLM judgment
(P13), and writes:

* `audience/steps.parquet`: engagement, attention, fatigue, stimulus, drop risk, overrun, every
  feature, each stimulus feature's share, reaction probabilities and the induced emotion.
* series `audience.engagement` (engagement, risk, stimulus, fatigue), `audience.reactions` (a
  column per reaction) and `audience.induced` (a column per emotion family, boredom included).
* `audience/reactions.json`: reaction markers (local peaks, with their inputs) and sustained
  attention-drop windows.
* `scenes.engagement` and `scenes.audience_emotion` (with inputs and rationale).
* `audience/summary.json`: film-level stats, peaks/dips, which inputs were missing.

The math is in `amm/services/audience_model.py`; reaction models, the induced mapping and pacing
norms in `taxonomy/audience.yaml`; dynamics in profiles.yaml.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select, update

from amm.db.models import BgmCue, Character, FaceTrack, Movie, Scene, Shot, Utterance
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import audience_model as am

STEPS_PARQUET = "audience/steps.parquet"
REACTIONS_JSON = "audience/reactions.json"
SUMMARY_JSON = "audience/summary.json"
SERIES_ENGAGEMENT = "audience.engagement"
SERIES_REACTIONS = "audience.reactions"
SERIES_INDUCED = "audience.induced"
INPUT_SERIES = (
    "emotion.affect",
    "emotion.expressed",
    "audio.music_energy",
    "audio.events",
    "audio.class",
    "audio.loudness",
    "audio.flux",
    "visual.motion",
    "visual.cut_rate",
    "visual.aesthetic",
    "faces.people",
)


class StimulusWeights(StageConfig):
    arousal: float
    change: float
    star: float
    novelty: float
    music: float
    dialogue: float
    events: float
    spectacle: float
    sound: float
    feeling: float


class AudienceConfig(StageConfig):
    step_s: float
    stimulus: StimulusWeights
    attack_s: float  # attention rises with this time constant…
    release_s: float  # …and decays with this one
    floor: float  # engagement of a seated, unstimulated audience (0..1)
    fatigue_weight: float  # engagement x (1 - this · fatigue)
    fatigue_low: float  # attention below this builds fatigue…
    fatigue_high: float  # …stimulus above this burns it off
    fatigue_tau_s: float
    recover_tau_s: float
    overrun_tau_s: float  # extra fatigue while a scene runs past its norm
    overrun_span: float  # overrun reaches 1 at norm · (1 + span)
    drag_weight: float  # stimulus x (1 - this · overrun)
    risk_low: float
    risk_window_s: float
    risk_fatigue_w: float
    risk_low_w: float
    drop_risk: float  # a "phone-check" window: risk ≥ this…
    drop_min_s: float  # …for at least this long
    onset_tau_s: float  # novelty of a new scene decays with this
    reset_at_interval: bool
    contrast: float  # stimulus = (1 - c) · absolute + c · film-relative (p5 → p98)
    shot_novelty_window_s: float


def load_roles_on(s: Any, mid: int) -> dict[str, list[tuple[float, float]]]:
    """Face-track spans per story role (hero / villain / heroine, P13) and of every lead."""
    chars = {c.id: c for c in s.scalars(select(Character).where(Character.movie_id == mid))}
    roles_on: dict[str, list[tuple[float, float]]] = {}
    for tr in s.execute(
        select(FaceTrack.start_s, FaceTrack.end_s, FaceTrack.character_id).where(
            FaceTrack.movie_id == mid, FaceTrack.character_id.is_not(None)
        )
    ):
        c = chars.get(int(tr.character_id))
        if c is None:
            continue
        span = (float(tr.start_s), float(tr.end_s))
        role = {"secondary_villain": "villain"}.get(c.story_role or "", c.story_role)
        if role in ("hero", "villain", "heroine"):
            roles_on.setdefault(role, []).append(span)
        if c.is_lead or role in ("hero", "villain", "heroine"):
            roles_on.setdefault("lead", []).append(span)
    return roles_on


@register
class AudienceModelStage(Stage):
    name = "audience_model"
    version = "1"
    depends_on = (
        "emotion_fusion",
        "cinematography",
        "audio_events",
        "audio_features",
        "bgm_cues",
        "characters",
        "shot_embeddings",
        "roles",
    )
    resource = "cpu"
    config_model = AudienceConfig
    label = "Virtual audience"
    description = "Per-second engagement, fatigue, drop risk, reactions and induced emotion"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.services.tuning import active_hash
        from amm.taxonomy.audience import audience_hash

        out = {"audience": audience_hash()}
        tuned = active_hash("audience_stimulus")
        if tuned != "baseline":  # only when a tuned version is active (keeps old fingerprints)
            out["tuning"] = tuned
        return out

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.taxonomy.audience import load_audience
        from amm.taxonomy.loader import load_emotions

        cfg: AudienceConfig = ctx.config
        tax = load_audience()
        families = [f.id for f in load_emotions().families]
        ctx.progress(0.05, "loading signals")
        inp = self._inputs(ctx, cfg)
        g = am.make_grid(inp, cfg.step_s)
        p = self._params(cfg)

        ctx.progress(0.3, "features")
        f, missing = am.features(inp, g, cfg.onset_tau_s)
        over = am.overrun_series(inp, g, tax.norm, p)
        ctx.progress(0.45, "engagement dynamics")
        d = am.dynamics(f, over, g, p, inp.interval_end)
        f["low_attention"] = 1.0 - d.attention
        f["fatigue"] = d.fatigue
        f["overrun"] = over
        f["failed_comedy"] = f["comedy_scene"] * (
            1 - np.maximum(f["humor_line"], f["laughter_event"])
        )
        ctx.check_cancelled()
        ctx.progress(0.6, "reactions + induced emotion")
        rx = am.reactions(f, tax)
        markers = am.reaction_markers(rx, f, g, tax, inp)
        ind = am.induced(inp, g, f, rx, families, tax)

        story = np.ones(g.n, dtype=bool)
        for k, sc in enumerate(inp.scenes):
            if sc.region == "end_credits":
                story[g.scene_of == k] = False
        film_median = float(np.median(d.engagement[story])) if story.any() else 50.0
        eng_views, aud_views = {}, {}
        for k, sc in enumerate(inp.scenes):
            ev = am.scene_engagement(k, sc, g, d, rx, markers, tax.norm, film_median)
            av = am.scene_audience(k, sc, g, ind, d, rx)
            if ev:
                eng_views[sc.id] = ev
            if av:
                aud_views[sc.id] = av

        ctx.progress(0.8, "writing")
        self._write(ctx, g, d, f, rx, ind)
        doc = {
            "version": self.version,
            "taxonomy": tax.version,
            "markers": markers,
            "drops": d.drops,
        }
        with ctx.atomic(REACTIONS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        with ctx.db() as s:
            s.execute(
                update(Scene)
                .where(Scene.movie_id == ctx.movie.id)
                .values(engagement={}, audience_emotion={})
            )
            for sid, v in eng_views.items():
                s.execute(update(Scene).where(Scene.id == sid).values(engagement=v))
            for sid, v in aud_views.items():
                s.execute(update(Scene).where(Scene.id == sid).values(audience_emotion=v))
        summary = self._summary(g, d, rx, markers, missing, story, inp, eng_views, tax)
        with ctx.atomic(SUMMARY_JSON) as tmp:
            Path(tmp).write_text(json.dumps(summary, separators=(",", ":")))
        counts = summary["markers"]
        ctx.log(
            f"engagement mean {summary['film']['mean']:.0f} (first 20 min "
            f"{summary['film']['first_20_min']}), {len(d.drops)} drop windows, markers "
            + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
            + (f"; missing: {', '.join(sorted(missing))}" if missing else "")
        )
        return {
            "files": [STEPS_PARQUET, REACTIONS_JSON, SUMMARY_JSON],
            "steps_parquet": STEPS_PARQUET,
            "reactions_json": REACTIONS_JSON,
            "summary_json": SUMMARY_JSON,
            "step_s": cfg.step_s,
            "taxonomy_version": tax.version,
            "metrics": {
                "mean_engagement": summary["film"]["mean"],
                "drops": len(d.drops),
                "markers": counts,
                "scenes": len(eng_views),
                "missing": sorted(missing),
            },
        }

    # -- inputs -------------------------------------------------------------------------------
    @staticmethod
    def _params(cfg: AudienceConfig) -> am.Params:
        from amm.services.tuning import active_weights

        d = cfg.model_dump()
        d["stimulus_weights"] = d.pop("stimulus")
        tuned = active_weights("audience_stimulus")  # P18 tuner: an activated version wins
        if tuned:
            d["stimulus_weights"] = {
                k: float(tuned.get(k, v)) for k, v in d["stimulus_weights"].items()
            }
        d.pop("shot_novelty_window_s")
        return am.Params(**d)

    def _inputs(self, ctx: StageContext, cfg: AudienceConfig) -> am.Inputs:
        from amm.services.series import read_series, series_relpath

        series: dict[str, dict[str, np.ndarray]] = {}
        for key in INPUT_SERIES:
            path = ctx.path(series_relpath(key))
            if path.is_file():
                sd = read_series(path)
                series[key] = {"t": sd.t, **sd.columns}
        mid = ctx.movie.id
        with ctx.db() as s:
            scenes = [
                self._scene(r)
                for r in s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
            ]
            lines = []
            for r in s.execute(
                select(Utterance.start_s, Utterance.end_s, Utterance.impact)
                .where(Utterance.movie_id == mid, Utterance.kind == "dialogue")
                .order_by(Utterance.start_s)
            ):
                kinds = (r.impact or {}).get("kinds") or {}
                lines.append(
                    am.LineIn(
                        float(r.start_s),
                        float(r.end_s),
                        {str(k): float(v) for k, v in kinds.items()},
                    )
                )
            cues = []
            for c in s.scalars(
                select(BgmCue).where(BgmCue.movie_id == mid).order_by(BgmCue.start_s)
            ):
                drops = [
                    (float(x["t"]), float(x.get("rise") or 0.4))
                    for x in (c.data or {}).get("drops") or []
                    if "t" in x
                ]
                cues.append(
                    am.CueIn(
                        float(c.start_s),
                        float(c.end_s),
                        c.theme_role,
                        {str(k): float(v) for k, v in (c.mood or {}).items()},
                        drops,
                    )
                )
            roles_on = load_roles_on(s, mid)
            movie = s.get(Movie, mid)
            interval_end = None
            for k in ((movie.story or {}).get("key_segments") or []) if movie else []:
                if k.get("kind") == "interval_block" and k.get("end_s"):
                    interval_end = float(k["end_s"])
            shots = [
                (int(r.idx), float(r.start_s), float(r.end_s))
                for r in s.execute(
                    select(Shot.idx, Shot.start_s, Shot.end_s)
                    .where(Shot.movie_id == mid)
                    .order_by(Shot.idx)
                )
            ]
        duration = float(ctx.movie.duration_s or 0.0)
        duration = max(
            [
                duration,
                *(sc.end for sc in scenes),
                *(float(v["t"][-1]) for v in series.values() if v["t"].size),
            ]
        )
        return am.Inputs(
            duration,
            series,
            scenes,
            lines,
            cues,
            roles_on,
            self._shot_novelty(ctx, shots, cfg.shot_novelty_window_s),
            interval_end,
        )

    @staticmethod
    def _scene(r: Scene) -> am.SceneIn:
        types: dict[str, float] = {}
        for t in r.scene_types or []:
            if isinstance(t, dict) and t.get("type"):
                k = str(t["type"])
                types[k] = max(types.get(k, 0.0), float(t.get("confidence") or 0.0))
        a = r.llm_analysis or {}
        ie = a.get("induced_emotion") or {}
        return am.SceneIn(
            id=int(r.id),
            idx=int(r.idx),
            start=float(r.start_s),
            end=float(r.end_s),
            types=types,
            llm_family=ie.get("family"),
            llm_nuance=ie.get("nuance"),
            llm_intensity=float(ie.get("intensity") or 0.0),
            llm_why=ie.get("why"),
            function=(a.get("narrative_function") or {}).get("primary"),
            region=r.region,
            expressed_nuances=(r.expressed_emotion or {}).get("nuances") or {},
        )

    @staticmethod
    def _shot_novelty(
        ctx: StageContext, shots: list[tuple[int, float, float]], window_s: float
    ) -> list[tuple[float, float, float]] | None:
        """Per shot: cosine distance to the mean of the shots of the last `window_s`, as a
        film-relative 0..1 (only with real image embeddings; the colour fallback is skipped)."""
        path = ctx.path("embeddings/shots.npz")
        if not path.is_file() or not shots:
            return None
        z = np.load(path, allow_pickle=False)
        model = str(z["model"]) if "model" in z.files else ""
        if "shot_mean" not in z.files or "color" in model:
            return None
        e = z["shot_mean"].astype(np.float64)
        if e.shape[0] != len(shots):
            return None
        e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
        starts = np.asarray([a for _, a, _ in shots])
        dist = np.zeros(len(shots))
        j0 = 0
        for i, (_, a, _) in enumerate(shots):
            while starts[j0] < a - window_s:
                j0 += 1
            if j0 >= i:
                continue
            m = e[j0:i].mean(0)
            m /= max(float(np.linalg.norm(m)), 1e-9)
            dist[i] = 1.0 - float(e[i] @ m)
        nov = am.rel(dist, 50, 98)
        return [(a, b, float(v)) for (_, a, b), v in zip(shots, nov, strict=True) if v > 0]

    # -- outputs ------------------------------------------------------------------------------
    def _write(
        self,
        ctx: StageContext,
        g: am.Grid,
        d: am.Dynamics,
        f: dict[str, np.ndarray],
        rx: dict[str, np.ndarray],
        ind: am.Induced,
    ) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        from amm.services.series import write_series

        cols: dict[str, np.ndarray] = {
            "t": g.t,
            "scene": g.scene_of.astype(np.float64),
            "engagement": d.engagement,
            "attention": d.attention,
            "fatigue": d.fatigue,
            "stimulus": d.stimulus,
            "risk": d.risk,
            "overrun": d.overrun,
        }
        cols |= {f"f_{k}": v for k, v in f.items()}
        cols |= {f"c_{k}": v for k, v in d.contrib.items()}
        cols |= {f"r_{k}": v for k, v in rx.items()}
        cols |= {f"i_{fam}": ind.mat[:, i] for i, fam in enumerate(ind.families)}
        with ctx.atomic(STEPS_PARQUET) as tmp:
            pq.write_table(
                pa.table({k: np.asarray(v, np.float64) for k, v in cols.items()}),
                tmp,
                compression="zstd",
            )
        hz = 1.0 / g.step
        with ctx.db() as s:
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_ENGAGEMENT,
                g.t,
                {
                    "engagement": d.engagement,
                    "risk": d.risk,
                    "stimulus": d.stimulus,
                    "fatigue": d.fatigue,
                },
                hz,
                self.version,
                {"label": "Engagement", "range": [0, 100]},
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_REACTIONS,
                g.t,
                rx,
                hz,
                self.version,
                {"label": "Reactions", "range": [0, 1]},
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_INDUCED,
                g.t,
                {fam: ind.mat[:, i] for i, fam in enumerate(ind.families)},
                hz,
                self.version,
                {"label": "Audience emotion"},
            )

    def _summary(
        self,
        g: am.Grid,
        d: am.Dynamics,
        rx: dict[str, np.ndarray],
        markers: list[dict[str, Any]],
        missing: dict[str, str],
        story: np.ndarray,
        inp: am.Inputs,
        eng: dict[int, dict[str, Any]],
        tax: Any,
    ) -> dict[str, Any]:
        e = d.engagement
        es = e[story] if story.any() else e
        first = e[g.t < 1200]

        def extremes(sign: int, k: int = 8) -> list[dict[str, Any]]:
            # one per scene: the scenes with the highest (or lowest) mean engagement
            rows = sorted(
                (
                    (v["mean"], sc)
                    for sc in inp.scenes
                    if (v := eng.get(sc.id)) and sc.region != "end_credits"
                ),
                key=lambda x: -sign * x[0],
            )
            return [
                {
                    "scene": sc.idx,
                    "start_s": sc.start,
                    "end_s": sc.end,
                    "mean": m,
                    "type": sc.top_type,
                    "llm": sc.llm_family,
                }
                for m, sc in rows[:k]
            ]

        return {
            "version": self.version,
            "taxonomy": tax.version,
            "film": {
                "mean": round(float(es.mean()), 1) if es.size else 0.0,
                "median": round(float(np.median(es)), 1) if es.size else 0.0,
                "p10": round(float(np.percentile(es, 10)), 1) if es.size else 0.0,
                "p90": round(float(np.percentile(es, 90)), 1) if es.size else 0.0,
                "first_20_min": round(float(first.mean()), 1) if first.size else None,
                "drop_seconds": int((d.risk[story] >= 0.5).sum()),
                "interval_reset_s": inp.interval_end,
            },
            "markers": {k: sum(1 for m in markers if m["kind"] == k) for k in rx},
            "drops": d.drops,
            "top_scenes": extremes(1),
            "bottom_scenes": extremes(-1),
            "missing": missing,
        }
