"""active_speaker: P(speaking) per face track per frame (25 fps), where faces overlap dialogue.

1. Plan (amm/services/active_speaker): each face track ∩ the dialogue utterances (padded) gives
   segments; segments are grouped into decode windows.
2. Each window is decoded once from the proxy at 25 fps in grayscale; every segment's face is
   cropped from its interpolated, median-smoothed track box (Light-ASD's recipe).
3. Scoring: **Light-ASD** (audio-visual, the dialogue stem's MFCCs) or, when its weights cannot
   load (or `backend: heuristic`), **mouth motion** x speech presence.

Resumable in `part_s` parts of film time (`speaker/parts/`). Outputs:
* `speaker/asd.parquet`: `track`, `t` (frame time), `p` (P(speaking)), one row per scored frame.
* `speaker/asd.json`: method, per-track summary (frames scored, mean / max p, seconds speaking).
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.ml import audio_io
from amm.ml.active_speaker import (
    VIDEO_FPS,
    ASDUnavailable,
    LightASDPair,
    face_crop,
    mfcc,
    mouth_motion_scores,
    smooth_boxes,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import active_speaker as asd
from amm.services.media import MediaCancelled, RawFrames


class SegmentsConfig(StageConfig):
    pad_s: float
    min_segment_s: float
    max_segment_s: float
    join_gap_s: float
    max_window_s: float


class ActiveSpeakerConfig(StageConfig):
    backend: Literal["auto", "light_asd", "heuristic"]
    device: Literal["auto", "mps", "cpu"]
    durations: list[int]
    crop_scale: float
    smooth_kernel: int
    speaking_p: float
    min_face_px: float
    part_s: float
    segments: SegmentsConfig


@register
class ActiveSpeakerStage(Stage):
    name = "active_speaker"
    version = "1"
    depends_on = ("proxy", "faces", "face_tracks", "audio_segmentation", "diarization")
    resource = "gpu-heavy"
    config_model = ActiveSpeakerConfig
    label = "Active speaker"
    description = "Who is talking on screen: Light-ASD on face tracks during dialogue"

    _speech: list[tuple[float, float]]

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.face_identity import load_utterances

        cfg: ActiveSpeakerConfig = ctx.config
        fo, tro = ctx.upstream["faces"], ctx.upstream["face_tracks"]
        fps = float(fo["fps"])
        w, h = (int(v) for v in fo.get("frame_size") or (1280, 720))
        z = np.load(ctx.path(tro["tracks_npz"]))
        spans = {int(t): (float(a), float(b))
                 for t, a, b in zip(z["track_id"], z["start_s"], z["end_s"],
                                    strict=True)}  # fmt: skip
        with ctx.db() as s:
            utts = load_utterances(s, ctx.movie.id)
        sp = asd.SegmentParams(**cfg.segments.model_dump())
        speech = asd.speech_spans(utts, sp.pad_s)
        self._speech = asd.speech_spans(utts, 0.0)  # unpadded: the heuristic's speech presence
        segments = asd.plan_segments(spans, speech, sp)
        boxes = asd.load_track_boxes(ctx.path(tro["tracks_parquet"]))
        small = asd.small_tracks(boxes, h, cfg.min_face_px)
        segments = [x for x in segments if x.track not in small]
        windows = asd.plan_windows(segments, sp)
        seg_s = sum(x.dur for x in segments)
        ctx.log(f"{len(segments)} face segments during dialogue ({seg_s / 60:.1f} face-minutes, "
                f"{len(windows)} decode windows) from {len(spans)} tracks; {len(small)} tracks "
                f"with faces under {cfg.min_face_px:g} px skipped")  # fmt: skip

        model, method = self._load(ctx, cfg)
        parts: dict[int, list[asd.Window]] = {}
        for win in windows:
            parts.setdefault(int(win.start // cfg.part_s), []).append(win)
        parts_dir = ctx.path(asd.PARTS_DIR)
        parts_dir.mkdir(parents=True, exist_ok=True)
        state = ctx.checkpoint()
        done = set(state.get("parts_done", [])) if state.get("method") == method else set()
        src = ctx.path(ctx.upstream["proxy"]["proxy"])
        stem = ctx.path(ctx.upstream["audio_segmentation"]["stems"]["dialogue"])
        t0 = time.monotonic()
        frames_done = 0
        try:
            for i, (p, wins) in enumerate(sorted(parts.items())):
                if p in done and (parts_dir / f"{p:04d}.parquet").is_file():
                    continue
                ctx.check_cancelled()
                rows: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
                for win in wins:
                    rows.extend(self._window(ctx, cfg, model, src, stem, w, h, fps, boxes, win))
                frames_done += sum(len(r[1]) for r in rows)
                self._write_part(parts_dir / f"{p:04d}.parquet", rows)
                done.add(p)
                ctx.save_checkpoint({"parts_done": sorted(done), "method": method})
                ctx.progress(0.03 + 0.92 * (i + 1) / len(parts),
                             f"scored {len(done)}/{len(parts)} parts ({method})")  # fmt: skip
        finally:
            if model is not None:
                model.close()
        secs = time.monotonic() - t0

        table = self._join(parts_dir, sorted(parts))
        summary = self._summary(table, cfg.speaking_p)
        import pyarrow.parquet as pq

        with ctx.atomic(asd.ASD_PARQUET) as tmp:
            pq.write_table(table, tmp, compression="zstd")
        doc = {"method": method, "fps": VIDEO_FPS, "speaking_p": cfg.speaking_p,
               "segments": len(segments), "segment_s": round(seg_s, 1),
               "tracks": summary}  # fmt: skip
        with ctx.atomic(asd.ASD_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        shutil.rmtree(parts_dir, ignore_errors=True)
        ctx.clear_checkpoint()
        speaking = sum(v["speaking_s"] for v in summary.values())
        ctx.log(f"{table.num_rows} frames scored with {method} in {secs:.0f} s "
                f"({frames_done / max(secs, 1e-6):.0f} face-frames/s); {len(summary)} tracks, "
                f"{speaking / 60:.1f} min of speaking faces")  # fmt: skip
        return {
            "files": [asd.ASD_PARQUET, asd.ASD_JSON],
            "asd_parquet": asd.ASD_PARQUET,
            "asd_json": asd.ASD_JSON,
            "method": method,
            "metrics": {
                "method": method,
                "segments": len(segments),
                "small_tracks_skipped": len(small),
                "face_minutes": round(seg_s / 60, 2),
                "frames": table.num_rows,
                "tracks_scored": len(summary),
                "speaking_minutes": round(speaking / 60, 2),
                "frames_per_s": round(frames_done / max(secs, 1e-6), 1),
            },
        }

    def discard_partial(self, ctx: StageContext) -> None:
        shutil.rmtree(ctx.path(asd.PARTS_DIR), ignore_errors=True)

    # -- steps --------------------------------------------------------------------------------
    def _load(self, ctx: StageContext, cfg: ActiveSpeakerConfig) -> tuple[LightASDPair | None, str]:
        if cfg.backend == "heuristic":
            return None, "mouth_motion"
        from amm.core.config import get_settings
        from amm.ml.device import resolve_device

        ctx.progress(0.01, "loading Light-ASD")
        try:
            dev = resolve_device(cfg.device)
            return LightASDPair(get_settings().amm_model_dir, dev, cfg.durations), "light_asd"
        except ASDUnavailable as exc:
            if cfg.backend == "light_asd":
                raise NonRetryableError(str(exc)) from exc
            ctx.log(f"Light-ASD unavailable ({exc}); using the mouth-motion heuristic", "warning")
            return None, "mouth_motion"

    def _window(
        self,
        ctx: StageContext,
        cfg: ActiveSpeakerConfig,
        model: LightASDPair | None,
        src: Path,
        stem: Path,
        w: int,
        h: int,
        fps: float,
        boxes: dict[int, tuple[np.ndarray, np.ndarray]],
        win: asd.Window,
    ) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        wt = asd.frame_times(win.start, win.end)
        if not len(wt):
            return []
        k0 = round(wt[0] * VIDEO_FPS)
        # per segment: frame numbers, smoothed pixel boxes, crop buffer
        plan = []
        at: dict[int, list[tuple[int, int]]] = {}
        for seg in win.segments:
            ft = asd.frame_times(seg.start, seg.end)
            if not len(ft) or seg.track not in boxes:
                continue
            st, sb = boxes[seg.track]
            px = asd.interp_boxes(st, sb, ft, fps) * np.asarray([w, h, w, h], np.float64)
            sm = smooth_boxes(px, cfg.smooth_kernel)
            plan.append((seg, ft, sm, np.zeros((len(ft), 112, 112), np.uint8)))
            for j, t in enumerate(ft):
                at.setdefault(round(t * VIDEO_FPS), []).append((len(plan) - 1, j))
        if not plan:
            return []
        reader = RawFrames(
            src,
            f"fps={VIDEO_FPS},scale={w}:{h}:flags=area",
            w,
            h,
            batch=16,
            input_args=["-ss", f"{wt[0]:.3f}", "-t", f"{wt[-1] - wt[0] + 2 / VIDEO_FPS:.3f}"],
            should_stop=lambda: ctx.cancelled,
            on_pid=ctx.track_child,
            gray=True,
        )
        k = k0
        try:
            for batch in reader:
                for frame in batch:
                    for pi, j in at.get(k, ()):
                        cx, cy, s = plan[pi][2][j]
                        plan[pi][3][j] = face_crop(frame, cx, cy, max(s, 2.0), cfg.crop_scale)
                    k += 1
        except MediaCancelled:
            ctx.check_cancelled()
            raise
        got = k - k0  # frames actually decoded (the last frames of a film may be missing)

        info = audio_io.info(stem)
        kept: list[tuple[int, np.ndarray, np.ndarray]] = []
        items: list[tuple[np.ndarray, np.ndarray]] = []
        for seg, ft, _, crops in plan:
            n = int(np.clip(round(ft[-1] * VIDEO_FPS) - k0 + 1, 0, None))
            if got < n:  # truncate to what was decoded
                keep = max(0, len(ft) - (n - got))
                ft, crops = ft[:keep], crops[:keep]
            if not len(ft):
                continue
            kept.append((seg.track, ft, crops))
            if model is not None:
                audio = audio_io.read(stem, round(ft[0] * info.sample_rate),
                                      round((len(ft) / VIDEO_FPS + 0.05) * info.sample_rate),
                                      mono=True, sr_out=16000)  # fmt: skip
                items.append((crops, mfcc(audio)))
        scores = model.score_many(items) if model is not None else None
        out = []
        for i, (track, ft, crops) in enumerate(kept):
            if scores is not None:
                p = scores[i]
                if np.isnan(p).all():
                    continue
                p = np.where(np.isnan(p), np.nanmean(p), p)
            else:  # mouth motion x speech presence
                p = mouth_motion_scores(crops) * (0.1 + 0.9 * asd.presence(self._speech, ft))
            out.append((np.full(len(ft), track, np.int32), ft, p.astype(np.float32)))
        return out

    @staticmethod
    def _write_part(path: Path, rows: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        tr = np.concatenate([r[0] for r in rows]) if rows else np.zeros(0, np.int32)
        t = np.concatenate([r[1] for r in rows]) if rows else np.zeros(0)
        p = np.concatenate([r[2] for r in rows]) if rows else np.zeros(0, np.float32)
        tmp = path.with_suffix(".tmp")
        pq.write_table(pa.table({"track": tr, "t": t, "p": p}), tmp)
        tmp.replace(path)

    @staticmethod
    def _join(parts_dir: Path, parts: list[int]) -> Any:
        import pyarrow as pa
        import pyarrow.parquet as pq

        tabs = [pq.read_table(parts_dir / f"{p:04d}.parquet") for p in parts]
        if not tabs:
            return pa.table({"track": pa.array([], pa.int32()), "t": pa.array([], pa.float64()),
                             "p": pa.array([], pa.float32())})  # fmt: skip
        tb = pa.concat_tables(tabs)
        # overlapping windows may score a frame twice: keep the mean
        import pyarrow.compute as pc

        g = tb.group_by(["track", "t"]).aggregate([("p", "mean")])
        g = g.rename_columns(["track", "t", "p"])
        g = g.set_column(2, "p", pc.cast(g.column("p"), pa.float32()))
        idx = pc.sort_indices(g, sort_keys=[("track", "ascending"), ("t", "ascending")])
        return g.take(idx)

    @staticmethod
    def _summary(table: Any, speaking_p: float) -> dict[str, dict[str, Any]]:
        tr = table.column("track").to_numpy()
        p = table.column("p").to_numpy()
        out: dict[str, dict[str, Any]] = {}
        for tid in np.unique(tr):
            q = p[tr == tid]
            out[str(int(tid))] = {"frames": len(q), "mean_p": round(float(q.mean()), 3),
                                  "max_p": round(float(q.max()), 3),
                                  "speaking_s": round(float((q >= speaking_p).sum())
                                                      / VIDEO_FPS, 2)}  # fmt: skip
        return out
