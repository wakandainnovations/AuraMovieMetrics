"""shots: shot boundaries, three keyframes per shot, per-shot stats, per-sample frame stats.

A. **Boundaries.** The proxy is decoded at 48x27 and constant frame rate (`fps=` filter, so frame
   `n` is at `n / fps`) into TransNetV2 (`amm.ml.transnet`, MPS when the crash probe passes, else
   CPU). Dissolves and fades are told apart by the darkest frame of the transition
   (`amm.services.shot_boundaries`). If TransNetV2 cannot load (or `detector: adaptive`, the fast
   profile), PySceneDetect's AdaptiveDetector is used, which reports cuts only. The result is
   checkpointed, so a resumed run skips inference.
B. **Samples.** One more decode at `sample_fps` (4/s) and `analysis_width` gives per-sample luma,
   saturation, sharpness, dark fraction, text-line density and vertical scroll
   (`amm.ml.frames`). Text that stays put across the film (a channel logo or watermark, a
   burned-in subtitle band) is found first from `persistent_text.samples` frames spread over the
   film and left out of the text density; the mask is stored in `shots.json`. From each shot's
   samples come its stats and keyframes: *start* (just past the incoming transition), *mid*
   (nearest the middle) and *sharpest* (highest Laplacian variance, away from transitions). A
   keyframe is saved as a JPEG (≤ 640 px) and a small WebP (224 px, for the UI). Shots too short
   to hold a sample get one frame by seeking.
C. **Store.** `shots` rows (replaced for the movie), `shots/shots.json`, the per-sample stats in
   `shots/frame_stats.parquet` (read by `credit_regions`), and the `visual.basic` series
   (brightness, saturation) for the timeline.
"""

from __future__ import annotations

import json
import math
import shutil
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np

from amm.ml.frames import (
    FrameFeatures,
    ScrollTracker,
    TextParams,
    analyse,
    persistent_text,
    resize_w,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services.media import MediaCancelled, RawFrames
from amm.services.shot_boundaries import (
    Boundary,
    ShotSpan,
    boundaries_from_cuts,
    boundaries_from_predictions,
    shots_from_boundaries,
)

SHOTS_JSON = "shots/shots.json"
FRAME_STATS = "shots/frame_stats.parquet"
DETECTION = "shots/detection.npz"
KEYFRAMES = "keyframes"
SERIES_KEY = "visual.basic"
KINDS = ("start", "mid", "sharpest")


class AdaptiveConfig(StageConfig):
    threshold: float
    min_scene_len: int
    window_width: int
    downscale: int


class KeyframeConfig(StageConfig):
    start_offset_s: float
    start_offset_frac: float
    jpeg_width: int
    jpeg_quality: int
    webp_width: int
    webp_quality: int


class TextConfig(StageConfig):
    work_width: int
    min_h_frac: float
    max_h_frac: float
    min_aspect: float
    min_fill: float
    mask_overlap_max: float


class PersistentTextConfig(StageConfig):
    samples: int
    min_share: float


class ScrollConfig(StageConfig):
    work_width: int
    min_response: float


class ShotsConfig(StageConfig):
    detector: Literal["auto", "transnetv2", "adaptive"]
    device: Literal["auto", "mps", "cpu"]
    threshold: float
    batch: int
    min_shot_s: float
    gradual_min_frames: int
    fade_luma: float
    many_threshold: float
    black_luma: float
    max_black_hold_s: float
    many_detect_peak: float | None
    many_detect_min_frames: int
    adaptive: AdaptiveConfig
    sample_fps: float
    analysis_width: int
    keyframes: KeyframeConfig
    dark_luma: float
    text: TextConfig
    persistent_text: PersistentTextConfig
    scroll: ScrollConfig


@dataclass
class Detection:
    detector: str
    device: str
    n_frames: int
    boundaries: list[Boundary]
    seconds: float


@dataclass
class _Pick:
    t: float
    img: np.ndarray
    score: float


@dataclass
class _ShotAcc:
    span: ShotSpan
    feats: list[FrameFeatures] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    start: _Pick | None = None
    mid: _Pick | None = None
    sharp: _Pick | None = None
    last: _Pick | None = None


@register
class ShotsStage(Stage):
    name = "shots"
    version = "2"
    depends_on = ("proxy",)
    resource = "gpu-heavy"
    config_model = ShotsConfig
    label = "Shots"
    description = "TransNetV2 shot boundaries, 3 keyframes per shot, per-shot stats"

    # ----------------------------------------------------------------------------------------
    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: ShotsConfig = ctx.config
        proxy = ctx.upstream["proxy"]
        src = ctx.path(proxy["proxy"])
        fps = float(proxy.get("fps") or 25.0)
        duration = float(proxy.get("duration_s") or ctx.movie.duration_s or 0.0)
        if duration <= 0:
            raise NonRetryableError("proxy has no duration")
        ctx.path("shots").mkdir(parents=True, exist_ok=True)

        det = self._load_detection(ctx)
        if det is None:
            det = self._detect(ctx, cfg, src, fps, duration)
            self._save_detection(ctx, det)
        else:
            ctx.log(f"Resuming: reusing {det.detector} boundaries from the interrupted run")
        spans = shots_from_boundaries(det.boundaries, det.n_frames, fps, cfg.min_shot_s)
        kinds: dict[str, int] = {}
        for s in spans[1:]:
            kinds[s.transition_in] = kinds.get(s.transition_in, 0) + 1
        ctx.log(
            f"{len(spans)} shots from {det.detector} on {det.device} "
            f"({', '.join(f'{v} {k}s' for k, v in sorted(kinds.items())) or 'no boundaries'}); "
            f"{det.n_frames / max(det.seconds, 1e-6):.0f} frames/s"
        )
        ctx.check_cancelled()

        t0 = time.monotonic()
        mask = self._persistent_text(ctx, cfg, src, proxy, duration)
        accs, samples = self._sample_pass(ctx, cfg, src, spans, proxy, duration, mask)
        sample_s = time.monotonic() - t0
        ctx.progress(0.95, "saving shots")
        shots = self._finish_shots(ctx, cfg, src, accs, proxy, mask)
        self._write(ctx, cfg, det, fps, shots, samples, mask)
        ctx.clear_checkpoint()

        durations = [s["end_s"] - s["start_s"] for s in shots]
        n_kf = sum(len(s["keyframes"]) for s in shots)
        return {
            "files": [SHOTS_JSON, FRAME_STATS],
            "shots_json": SHOTS_JSON,
            "frame_stats": FRAME_STATS,
            "keyframes_dir": KEYFRAMES,
            "count": len(shots),
            "detector": det.detector,
            "device": det.device,
            "fps": fps,
            "n_frames": det.n_frames,
            "sample_fps": cfg.sample_fps,
            "keyframes": n_kf,
            "transitions": kinds,
            "metrics": {
                "shots": len(shots),
                "mean_shot_s": round(float(np.mean(durations)), 2) if durations else None,
                "median_shot_s": round(float(np.median(durations)), 2) if durations else None,
                "detect_s": round(det.seconds, 1),
                "detect_fps": round(det.n_frames / max(det.seconds, 1e-6)),
                "sample_s": round(sample_s, 1),
                "samples": len(samples["t"]),
                "detector": det.detector,
                "device": det.device,
            },
        }

    def outputs_ok(self, ctx: StageContext, outputs: dict[str, Any]) -> bool:
        if not super().outputs_ok(ctx, outputs):
            return False
        from sqlalchemy import func, select

        from amm.db.models import Shot

        with ctx.db() as s:
            n = s.scalar(
                select(func.count()).select_from(Shot).where(Shot.movie_id == ctx.movie.id)
            )
        return n == outputs.get("count")

    # -- A. detection ------------------------------------------------------------------------
    def _load_detection(self, ctx: StageContext) -> Detection | None:
        ck = ctx.checkpoint().get("detection")
        if not ck:
            return None
        return Detection(
            detector=ck["detector"],
            device=ck["device"],
            n_frames=int(ck["n_frames"]),
            boundaries=[
                Boundary(int(b[0]), str(b[1]), (int(b[2]), int(b[3])), float(b[4]))
                for b in ck["boundaries"]
            ],
            seconds=float(ck["seconds"]),
        )

    def _save_detection(self, ctx: StageContext, det: Detection) -> None:
        ctx.save_checkpoint(
            {
                "detection": {
                    "detector": det.detector,
                    "device": det.device,
                    "n_frames": det.n_frames,
                    "seconds": det.seconds,
                    "boundaries": [
                        [b.frame, b.kind, b.span[0], b.span[1], b.confidence]
                        for b in det.boundaries
                    ],
                }
            }
        )

    def _detect(
        self, ctx: StageContext, cfg: ShotsConfig, src: Path, fps: float, duration: float
    ) -> Detection:
        if cfg.detector in ("auto", "transnetv2"):
            try:
                return self._detect_transnet(ctx, cfg, src, fps, duration)
            except (ImportError, OSError, RuntimeError) as exc:
                if cfg.detector == "transnetv2":
                    raise
                ctx.log(f"TransNetV2 unavailable ({exc}); using PySceneDetect", "warning")
        return self._detect_adaptive(ctx, cfg, src, fps, duration)

    def _detect_transnet(
        self, ctx: StageContext, cfg: ShotsConfig, src: Path, fps: float, duration: float
    ) -> Detection:
        from amm.ml.device import resolve_device
        from amm.ml.transnet import INPUT_HW, ShotBoundaryModel

        device = resolve_device(cfg.device)
        ctx.progress(0.01, f"loading TransNetV2 ({device})")
        model = ShotBoundaryModel(device=device)
        h, w = INPUT_HW
        expected = max(1, round(duration * fps))
        lumas: list[np.ndarray] = []
        reader = RawFrames(
            src,
            f"fps={fps:g},scale={w}:{h}:flags=area",
            w,
            h,
            batch=500,
            should_stop=lambda: ctx.cancelled,
            on_pid=ctx.track_child,
        )

        def chunks() -> Any:
            for b in reader:
                lumas.append(b.mean(axis=(1, 2, 3), dtype=np.float32) / 255.0)
                yield b

        def on_frames(n: int) -> None:
            ctx.progress(0.02 + 0.53 * min(1.0, n / expected), "detecting shot boundaries")

        t0 = time.monotonic()
        try:
            single, many = model.predict_stream(
                chunks(), batch=ctx.batch(cfg.batch), on_frames=on_frames
            )
        except MediaCancelled:
            ctx.check_cancelled()
            raise
        finally:
            model.close()
        seconds = time.monotonic() - t0
        luma = np.concatenate(lumas) if lumas else np.zeros(0, np.float32)
        np.savez_compressed(ctx.path(DETECTION), single=single, many=many, luma=luma, fps=fps)
        bounds = boundaries_from_predictions(
            single,
            luma,
            threshold=cfg.threshold,
            gradual_min_frames=cfg.gradual_min_frames,
            fade_luma=cfg.fade_luma,
            many=many,
            many_threshold=cfg.many_threshold,
            black_luma=cfg.black_luma,
            max_black_frames=round(cfg.max_black_hold_s * fps),
            many_detect_peak=cfg.many_detect_peak,
            many_detect_min_frames=cfg.many_detect_min_frames,
        )
        return Detection("transnetv2", device, len(single), bounds, seconds)

    def _detect_adaptive(
        self, ctx: StageContext, cfg: ShotsConfig, src: Path, fps: float, duration: float
    ) -> Detection:
        from scenedetect import AdaptiveDetector, SceneManager, open_video

        a = cfg.adaptive
        video = open_video(str(src), backend="opencv")
        sm = SceneManager()
        sm.auto_downscale = False
        sm.downscale = a.downscale
        sm.add_detector(
            AdaptiveDetector(
                adaptive_threshold=a.threshold,
                min_scene_len=a.min_scene_len,
                window_width=a.window_width,
            )
        )
        t0 = time.monotonic()
        step = 60.0
        pos = 0.0
        while pos < duration:
            ctx.check_cancelled()
            pos = min(duration + 1.0, pos + step)
            sm.detect_scenes(video, end_time=pos, show_progress=False)
            ctx.progress(0.02 + 0.53 * min(1.0, pos / duration), "detecting cuts (PySceneDetect)")
        n_frames = max(1, round(duration * fps))
        cuts = [round(start.seconds * fps) for start, _end in sm.get_scene_list()[1:]]
        return Detection(
            "pyscenedetect-adaptive",
            "cpu",
            n_frames,
            boundaries_from_cuts(cuts, n_frames),
            time.monotonic() - t0,
        )

    # -- B. samples --------------------------------------------------------------------------
    def _dims(self, cfg: ShotsConfig, proxy: dict[str, Any]) -> tuple[int, int]:
        pw, ph = int(proxy.get("width") or 640), int(proxy.get("height") or 360)
        w = min(cfg.analysis_width, pw) // 2 * 2
        h = max(2, round(ph * w / pw / 2) * 2)
        return w, h

    def _persistent_text(
        self,
        ctx: StageContext,
        cfg: ShotsConfig,
        src: Path,
        proxy: dict[str, Any],
        duration: float,
    ) -> np.ndarray:
        """Grid cells where text sits in a large share of frames spread over the film (5-95 %
        of the runtime, so opening and end credits barely count)."""
        w, h = self._dims(cfg, proxy)
        pc = cfg.persistent_text
        frames: list[np.ndarray] = []
        cap = cv2.VideoCapture(str(src))
        try:
            for t in np.linspace(0.05 * duration, 0.95 * duration, max(0, pc.samples)):
                ctx.check_cancelled()
                cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000.0)
                ok, bgr = cap.read()
                if ok and bgr is not None:
                    small = cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA)
                    frames.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        finally:
            cap.release()
        mask = persistent_text(frames, TextParams(**cfg.text.model_dump()), pc.min_share)
        if mask.any():
            ys, xs = np.nonzero(mask)
            gh, gw = mask.shape
            ctx.log(
                f"Persistent text (logo / watermark / subtitle band) on {int(mask.sum())} grid "
                f"cells, x {xs.min() / gw:.2f}-{(xs.max() + 1) / gw:.2f}, "
                f"y {ys.min() / gh:.2f}-{(ys.max() + 1) / gh:.2f}: left out of text density"
            )
        return mask

    def _sample_pass(
        self,
        ctx: StageContext,
        cfg: ShotsConfig,
        src: Path,
        spans: list[ShotSpan],
        proxy: dict[str, Any],
        duration: float,
        mask: np.ndarray,
    ) -> tuple[list[_ShotAcc], dict[str, np.ndarray]]:
        w, h = self._dims(cfg, proxy)
        tp = TextParams(**cfg.text.model_dump())
        scroll = ScrollTracker(cfg.scroll.work_width, cfg.scroll.min_response)
        accs = [_ShotAcc(s) for s in spans]
        cols: dict[str, list[float]] = {
            k: [] for k in ("t", *(f.name for f in fields(FrameFeatures)))
        }
        reader = RawFrames(
            src,
            f"fps={cfg.sample_fps:g},scale={w}:{h}:flags=area",
            w,
            h,
            batch=16,
            should_stop=lambda: ctx.cancelled,
            on_pid=ctx.track_child,
        )
        j = 0
        k = 0
        try:
            for batch in reader:
                for img in batch:
                    t = k / cfg.sample_fps
                    k += 1
                    while j < len(accs) - 1 and t >= accs[j].span.end_s:
                        j += 1
                    if j < len(accs) and accs[j].span.start_s <= t and not accs[j].feats:
                        scroll.reset()  # no scroll across a cut
                    f = analyse(img, cfg.dark_luma, tp, scroll, mask)
                    for key, val in (("t", t), *asdict(f).items()):
                        cols[key].append(float(val))
                    self._offer(accs[j], t, img, f, cfg)
                ctx.progress(0.55 + 0.4 * min(1.0, k / cfg.sample_fps / duration),
                             "keyframes and frame stats")  # fmt: skip
        except MediaCancelled:
            ctx.check_cancelled()
            raise
        samples = {key: np.asarray(v, dtype=np.float64) for key, v in cols.items()}
        return accs, samples

    @staticmethod
    def _offer(
        acc: _ShotAcc, t: float, img: np.ndarray, f: FrameFeatures, cfg: ShotsConfig
    ) -> None:
        sp = acc.span
        acc.feats.append(f)
        acc.times.append(t)
        dur = sp.end_s - sp.start_s
        kc = cfg.keyframes
        start_target = sp.start_s + min(kc.start_offset_s, kc.start_offset_frac * dur)
        mid_target = (sp.start_s + sp.end_s) / 2
        if acc.start is None and t >= start_target:
            acc.start = _Pick(t, img, 0.0)
        d = abs(t - mid_target)
        if acc.mid is None or d < acc.mid.score:
            acc.mid = _Pick(t, img, d)
        # sharpest: skip the blended half of the incoming transition
        if t >= sp.start_s + sp.transition_s / 2 and (
            acc.sharp is None or f.sharpness > acc.sharp.score
        ):
            acc.sharp = _Pick(t, img, f.sharpness)
        acc.last = _Pick(t, img, 0.0)

    # -- C. keyframes + stats ----------------------------------------------------------------
    def _finish_shots(
        self,
        ctx: StageContext,
        cfg: ShotsConfig,
        src: Path,
        accs: list[_ShotAcc],
        proxy: dict[str, Any],
        mask: np.ndarray,
    ) -> list[dict[str, Any]]:
        partial = ctx.path(f".{KEYFRAMES}.partial")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        w, h = self._dims(cfg, proxy)
        tp = TextParams(**cfg.text.model_dump())
        missing = [a for a in accs if not a.feats]
        if missing:
            self._seek_fill(ctx, cfg, src, missing, w, h, tp, mask)

        shots: list[dict[str, Any]] = []
        for acc in accs:
            sp = acc.span
            picks = {
                "start": acc.start or acc.last or acc.mid,
                "mid": acc.mid,
                "sharpest": acc.sharp or acc.mid,
            }
            written: dict[float, dict[str, str]] = {}
            keyframes = []
            for kind in KINDS:
                p = picks[kind]
                if p is None:
                    continue
                if p.t not in written:
                    written[p.t] = self._write_keyframe(partial, sp.idx, p, cfg.keyframes)
                keyframes.append({"kind": kind, "t": round(p.t, 3), **written[p.t]})
            shots.append(
                {
                    "idx": sp.idx,
                    "start_s": sp.start_s,
                    "end_s": sp.end_s,
                    "start_f": sp.start_f,
                    "end_f": sp.end_f,
                    "transition_in": sp.transition_in,
                    "transition_s": sp.transition_s,
                    "confidence": sp.confidence,
                    "keyframes": keyframes,
                    "stats": _shot_stats(acc),
                }
            )
            # free the images as we go
            acc.start = acc.mid = acc.sharp = acc.last = None
        final = ctx.path(KEYFRAMES)
        shutil.rmtree(final, ignore_errors=True)
        partial.rename(final)
        return shots

    def _seek_fill(
        self,
        ctx: StageContext,
        cfg: ShotsConfig,
        src: Path,
        accs: list[_ShotAcc],
        w: int,
        h: int,
        tp: TextParams,
        mask: np.ndarray,
    ) -> None:
        """Shots shorter than the sample interval: grab their middle frame by seeking."""
        cap = cv2.VideoCapture(str(src))
        try:
            for acc in accs:
                ctx.check_cancelled()
                t = (acc.span.start_s + acc.span.end_s) / 2
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ok, bgr = cap.read()
                if not ok or bgr is None:
                    continue
                img = cv2.cvtColor(cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA),
                                   cv2.COLOR_BGR2RGB)  # fmt: skip
                f = analyse(img, cfg.dark_luma, tp, None, mask)
                acc.feats.append(f)
                acc.times.append(t)
                acc.mid = acc.start = acc.sharp = _Pick(t, img, f.sharpness)
        finally:
            cap.release()

    @staticmethod
    def _write_keyframe(d: Path, idx: int, p: _Pick, kc: KeyframeConfig) -> dict[str, str]:
        stem = f"{idx:05d}_{round(p.t * 1000):09d}"
        bgr = cv2.cvtColor(p.img, cv2.COLOR_RGB2BGR)
        jpg = resize_w(bgr, kc.jpeg_width)
        webp = resize_w(bgr, kc.webp_width)
        cv2.imwrite(str(d / f"{stem}.jpg"), jpg, [cv2.IMWRITE_JPEG_QUALITY, kc.jpeg_quality])
        cv2.imwrite(str(d / f"{stem}.webp"), webp, [cv2.IMWRITE_WEBP_QUALITY, kc.webp_quality])
        return {"jpg": f"{KEYFRAMES}/{stem}.jpg", "webp": f"{KEYFRAMES}/{stem}.webp"}

    def _write(
        self,
        ctx: StageContext,
        cfg: ShotsConfig,
        det: Detection,
        fps: float,
        shots: list[dict[str, Any]],
        samples: dict[str, np.ndarray],
        mask: np.ndarray,
    ) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq
        from sqlalchemy import delete, insert

        from amm.core.storage import atomic_output
        from amm.db.models import Shot
        from amm.services.series import write_series

        doc = {
            "version": self.version,
            "detector": det.detector,
            "device": det.device,
            "fps": fps,
            "n_frames": det.n_frames,
            "sample_fps": cfg.sample_fps,
            "persistent_text": {
                "grid": [int(mask.shape[1]), int(mask.shape[0])],
                "min_share": cfg.persistent_text.min_share,
                "cells": [[int(x), int(y)] for y, x in zip(*np.nonzero(mask), strict=True)],
            },
            "shots": shots,
        }
        with ctx.atomic(SHOTS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        with atomic_output(ctx.path(FRAME_STATS)) as tmp:
            pq.write_table(pa.table(samples), tmp, compression="zstd")

        rows = [
            {
                "movie_id": ctx.movie.id,
                "idx": s["idx"],
                "start_s": s["start_s"],
                "end_s": s["end_s"],
                "keyframes": [k["t"] for k in s["keyframes"]],
                "brightness": s["stats"].get("luma"),
                "saturation": s["stats"].get("saturation"),
                "sharpness": s["stats"].get("sharpness"),
                "transition_in": s["transition_in"],
                "transition_s": s["transition_s"],
                "boundary_confidence": s["confidence"],
                "keyframe_files": s["keyframes"],
                "stats": s["stats"],
            }
            for s in shots
        ]
        with ctx.db() as s:
            s.execute(delete(Shot).where(Shot.movie_id == ctx.movie.id))
            for i in range(0, len(rows), 1000):
                s.execute(insert(Shot), rows[i : i + 1000])
            if len(samples["t"]):
                write_series(
                    s,
                    ctx.movie_dir,
                    ctx.movie.id,
                    SERIES_KEY,
                    samples["t"],
                    {"brightness": samples["luma"], "saturation": samples["saturation"]},
                    resolution_hz=cfg.sample_fps,
                    stage_version=self.version,
                )


def _shot_stats(acc: _ShotAcc) -> dict[str, Any]:
    sp = acc.span
    out: dict[str, Any] = {
        "duration_s": round(sp.end_s - sp.start_s, 4),
        "frames": sp.end_f - sp.start_f,
        "samples": len(acc.feats),
    }
    if not acc.feats:
        return out

    def mean(attr: str) -> float:
        return float(np.mean([getattr(f, attr) for f in acc.feats]))

    out.update(
        {
            "luma": round(mean("luma"), 4),
            "luma_std": round(mean("luma_std"), 4),
            "saturation": round(mean("saturation"), 4),
            "sharpness": round(mean("sharpness"), 1),
            "sharpness_max": round(max(f.sharpness for f in acc.feats), 1),
            "dark_frac": round(mean("dark_frac"), 4),
            "text_density": round(mean("text_density"), 5),
            "text_density_max": round(max(f.text_density for f in acc.feats), 5),
            "scroll_dy": round(mean("scroll_dy"), 5),
        }
    )
    if not math.isfinite(out["sharpness"]):
        out["sharpness"] = None
    return out
