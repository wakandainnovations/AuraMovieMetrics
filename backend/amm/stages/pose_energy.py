"""pose_energy: body pose in song and fight scenes (P12).

Spans: the song regions of `audio_segmentation`, and fight spans built from action audio events
(punch, gunshot, sword…) and shots tagged fight / weapon by `visual_tags`, joined and padded.
Inside them the proxy is decoded at `fps` and RTMO-s (`amm.ml.pose`) finds people + 17
keypoints. People shorter than `min_person_h` of the frame are crowd and ignored; people are
matched between samples by box IoU.

Per span (`amm.services.pose_energy`): choreography energy, dancer synchronisation and, for
fights, an intensity score, each with a rationale. Writes `pose/poses.parquet` (every person
sample), `pose/summary.json` and the `visual.pose` series (energy, sync, people; NaN outside the
spans). Resumable per span.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import pose_energy as pe

POSES = "pose/poses.parquet"
SUMMARY = "pose/summary.json"
PARTS = "pose/parts"
SERIES_POSE = "visual.pose"


class PoseEnergyConfig(StageConfig):
    backend: Literal["rtmo", "none"]
    device: Literal["cpu", "coreml"]
    fps: float
    min_score: float
    min_kp_score: float
    min_person_h: float
    max_people: int
    part_s: float
    songs: bool
    fights: bool
    fight_join_s: float
    fight_pad_s: float
    fight_min_s: float
    fight_tags: list[str]
    fight_events: list[str]
    energy_scale: float
    match_iou: float
    sync_min_people: int


@register
class PoseEnergyStage(Stage):
    name = "pose_energy"
    version = "1"
    depends_on = ("proxy", "shots", "visual_tags", "audio_segmentation", "audio_events")
    resource = "gpu-heavy"
    config_model = PoseEnergyConfig
    label = "Pose energy"
    description = "RTMO pose in songs and fights: choreography energy, sync, fight intensity"

    def discard_partial(self, ctx: StageContext) -> None:
        import shutil

        shutil.rmtree(ctx.path(PARTS), ignore_errors=True)

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: PoseEnergyConfig = ctx.config
        proxy = ctx.upstream["proxy"]
        duration = float(proxy.get("duration_s") or ctx.movie.duration_s or 0.0)
        if duration <= 0:
            raise NonRetryableError("proxy has no duration")
        spans = self._spans(ctx, cfg, duration)
        ctx.path(PARTS).mkdir(parents=True, exist_ok=True)
        ctx.log(
            f"{sum(1 for s in spans if s['kind'] == 'song')} song and "
            f"{sum(1 for s in spans if s['kind'] == 'fight')} fight span(s), "
            f"{sum(s['end_s'] - s['start_s'] for s in spans):.0f} s to read"
        )

        model = None
        reason = None
        if cfg.backend == "none":
            reason = "backend none"
        elif spans:
            from amm.core.config import get_settings
            from amm.ml.pose import RTMO, PoseUnavailable

            try:
                model = RTMO(get_settings().amm_model_dir, cfg.device, cfg.min_score)
            except (PoseUnavailable, ImportError, OSError, RuntimeError) as exc:
                reason = f"RTMO unavailable ({exc})"
        if reason:
            ctx.log(f"Pose skipped: {reason}", "warning")

        t0 = time.monotonic()
        state = ctx.checkpoint()
        done: dict[str, Any] = dict(state.get("done", {}))
        summaries: list[dict[str, Any]] = []
        rows: list[dict[str, Any]] = []
        series: list[tuple[float, float | None, float | None, int]] = []
        try:
            for k, sp in enumerate(spans):
                ctx.check_cancelled()
                key = f"{sp['kind']}:{sp['start_s']}:{sp['end_s']}"
                part = ctx.path(f"{PARTS}/span_{k:04d}.json")
                if key in done and part.is_file():
                    got = json.loads(part.read_text())
                elif model is not None:
                    got = self._span(ctx, cfg, model, sp, k, len(spans))
                    with ctx.atomic(f"{PARTS}/span_{k:04d}.json") as tmp:
                        Path(tmp).write_text(json.dumps(got, separators=(",", ":")))
                    done[key] = True
                    ctx.save_checkpoint({"done": done})
                else:
                    got = {
                        "summary": {**sp, "samples": 0, "rationale": reason},
                        "rows": [],
                        "series": [],
                    }
                summaries.append(got["summary"])
                rows.extend(got["rows"])
                series.extend(tuple(x) for x in got["series"])
        finally:
            if model is not None:
                model.close()
        seconds = time.monotonic() - t0
        self._write(
            ctx, cfg, summaries, rows, series, duration, model.name if model else None, reason
        )
        self.discard_partial(ctx)
        ctx.clear_checkpoint()
        songs = [s for s in summaries if s["kind"] == "song"]
        fights = [s for s in summaries if s["kind"] == "fight"]
        n_samples = sum(int(s.get("samples") or 0) for s in summaries)
        ctx.log(
            f"Pose: {n_samples} samples in {seconds:.0f} s"
            + (f" ({n_samples / max(seconds, 1e-6):.1f}/s)" if n_samples else "")
        )
        return {
            "files": [SUMMARY],
            "summary": SUMMARY,
            "poses": POSES if rows else None,
            "available": model is not None or not spans,
            "reason": reason,
            "metrics": {
                "songs": len(songs),
                "fights": len(fights),
                "samples": n_samples,
                "seconds": round(seconds, 1),
                "song_energy": [s.get("energy") for s in songs],
                "song_sync": [s.get("sync") for s in songs],
                "fight_intensity": [s.get("intensity") for s in fights],
            },
        }

    # ------------------------------------------------------------------------------------------
    def _spans(
        self, ctx: StageContext, cfg: PoseEnergyConfig, duration: float
    ) -> list[dict[str, Any]]:
        from sqlalchemy import select

        from amm.db.models import AudioEvent

        out: list[dict[str, Any]] = []
        if cfg.songs:
            for a, b in ctx.upstream["audio_segmentation"].get("song_regions") or []:
                out.append({"kind": "song", "start_s": float(a), "end_s": float(b)})
        if cfg.fights:
            cues: list[tuple[float, float]] = []
            with ctx.db() as s:
                ev = s.execute(
                    select(AudioEvent.start_s, AudioEvent.end_s).where(
                        AudioEvent.movie_id == ctx.movie.id, AudioEvent.label.in_(cfg.fight_events)
                    )
                ).all()
            n_audio = [(float(a), float(b)) for a, b in ev]
            cues.extend(n_audio)
            tags = ctx.upstream["visual_tags"]
            if tags.get("json"):
                doc = json.loads(ctx.path(tags["json"]).read_text())
                shots = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())
                for rec, sh in zip(doc.get("shots") or [], shots["shots"], strict=False):
                    if any(t in (rec.get("on") or {}) for t in cfg.fight_tags):
                        cues.append((float(sh["start_s"]), float(sh["end_s"])))
            songs = [(s["start_s"], s["end_s"]) for s in out]
            for a, b in pe.join_spans(
                cues, cfg.fight_join_s, cfg.fight_pad_s, cfg.fight_min_s, duration
            ):
                # a fight cue inside a song is choreography (or a fight song): left to the song
                if any(a >= sa and b <= sb for sa, sb in songs):
                    continue
                k = sum(1 for x, y in n_audio if x < b and y > a)
                out.append({"kind": "fight", "start_s": a, "end_s": b, "audio_events": k})
        return sorted(out, key=lambda s: s["start_s"])

    def _span(
        self,
        ctx: StageContext,
        cfg: PoseEnergyConfig,
        model: Any,
        sp: dict[str, Any],
        k: int,
        n: int,
    ) -> dict[str, Any]:
        from amm.services.media import MediaCancelled, RawFrames

        proxy = ctx.upstream["proxy"]
        src = ctx.path(proxy["proxy"])
        pw, ph = int(proxy.get("width") or 1280), int(proxy.get("height") or 720)
        w = min(640, pw)
        h = max(2, round(w * ph / pw / 2) * 2)
        a, b = float(sp["start_s"]), float(sp["end_s"])
        dt = 1.0 / cfg.fps
        prev: pe.Sample | None = None
        next_id = 0
        metrics: list[pe.SampleMetrics] = []
        rows: list[dict[str, Any]] = []
        j = 0
        reader = RawFrames(
            src,
            f"fps={cfg.fps:g},scale={w}:{h}:flags=area",
            w,
            h,
            batch=16,
            input_args=["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}"],
            should_stop=lambda: ctx.cancelled,
            on_pid=ctx.track_child,
        )
        try:
            for batch in reader:
                for rgb in batch:
                    t = a + j * dt
                    j += 1
                    people = [p for p in model(rgb) if p.box[3] - p.box[1] >= cfg.min_person_h]
                    people = sorted(people, key=lambda p: -p.score)[: cfg.max_people]
                    cur = pe.Sample(
                        t,
                        np.asarray([p.box for p in people]).reshape(-1, 4),
                        np.asarray([p.kps for p in people]).reshape(-1, 17, 3),
                    )
                    next_id = pe.match(prev, cur, cfg.match_iou, next_id)
                    metrics.append(pe.sample_metrics(prev, cur, cfg.min_kp_score))
                    for pid, p in zip(cur.ids, people, strict=True):
                        rows.append(
                            {
                                "t": round(t, 3),
                                "kind": sp["kind"],
                                "span": k,
                                "person": pid,
                                "score": round(p.score, 3),
                                "box": [round(float(x), 4) for x in p.box],
                                "kps": [round(float(x), 4) for x in p.kps.ravel()],
                            }
                        )
                    prev = cur
                f = (k + min(1.0, j * dt / max(b - a, 1e-6))) / max(n, 1)
                ctx.progress(0.02 + 0.93 * f, f"pose: {sp['kind']} {int(a)}-{int(b)} s")
        except MediaCancelled:
            ctx.check_cancelled()
            raise
        finally:
            ctx.track_child(None)
        summary = pe.span_summary(
            sp["kind"],
            a,
            b,
            metrics,
            cfg.energy_scale,
            cfg.sync_min_people,
            int(sp.get("audio_events") or 0),
        )
        ser = [
            (
                m.t,
                None if m.speed is None else 1 - math.exp(-m.speed / cfg.energy_scale),
                m.sync if m.people >= cfg.sync_min_people else None,
                m.people,
            )
            for m in metrics
        ]
        return {"summary": summary, "rows": rows, "series": ser}

    def _write(
        self,
        ctx: StageContext,
        cfg: PoseEnergyConfig,
        summaries: list[dict[str, Any]],
        rows: list[dict[str, Any]],
        series: list[tuple[float, float | None, float | None, int]],
        duration: float,
        model: str | None,
        reason: str | None,
    ) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        from amm.core.storage import atomic_output
        from amm.services.series import write_series

        ctx.path("pose").mkdir(parents=True, exist_ok=True)
        if rows:
            tbl = pa.table(
                {
                    "t": [r["t"] for r in rows],
                    "kind": [r["kind"] for r in rows],
                    "span": [r["span"] for r in rows],
                    "person": [r["person"] for r in rows],
                    "score": [r["score"] for r in rows],
                    "box": pa.array([r["box"] for r in rows], pa.list_(pa.float32())),
                    "kps": pa.array([r["kps"] for r in rows], pa.list_(pa.float32())),
                }
            )
            with atomic_output(ctx.path(POSES)) as tmp:
                pq.write_table(tbl, tmp, compression="zstd")
        doc = {
            "version": self.version,
            "model": model,
            "reason": reason,
            "fps": cfg.fps,
            "spans": summaries,
        }
        with ctx.atomic(SUMMARY) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        series = sorted(series)
        # NaN gaps between spans so the track does not draw a line across them
        t: list[float] = []
        cols: dict[str, list[float]] = {"energy": [], "sync": [], "people": []}
        last = -1e9
        for ts, e, sy, n in series:
            if ts - last > 2.0 / cfg.fps and t:
                t.append((last + ts) / 2)
                for c in cols.values():
                    c.append(float("nan"))
            t.append(ts)
            cols["energy"].append(float("nan") if e is None else e)
            cols["sync"].append(float("nan") if sy is None else sy)
            cols["people"].append(float(n))
            last = ts
        with ctx.db() as session:
            write_series(
                session,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_POSE,
                np.asarray(t),
                {k: np.asarray(v) for k, v in cols.items()},
                resolution_hz=cfg.fps,
                stage_version=self.version,
                extra_summary={"spans": len(summaries), "model": model},
            )
