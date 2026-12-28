"""faces: every face in the film at `fps` samples per second (default 4).

The proxy is decoded at `fps` in parts of `part_s` seconds (each part is saved, so an interrupted
run resumes at the next part). Per sample frame: SCRFD boxes + 5 landmarks + score; per face:
quality (height in pixels, blur of the aligned crop, approximate yaw/pitch/roll, a combined 0-1
score) and, for faces at least `embed_min_px` tall, a 512-d ArcFace embedding (batched).

Outputs:
* `faces/detections.parquet`: one row per face. `t`, `frame` (sample index, t = frame / fps),
  `shot` (P05 shot index), box `x0 y0 x1 y1` and landmarks `k0x … k4y` as fractions of the frame,
  `score`, `height_px`, `blur`, `yaw`, `pitch`, `roll`, `quality`, `emb` (row in the embedding
  matrix, -1 when not embedded). This is the bbox series the tracker and the overlay read.
* `faces/embeddings.npy`: float16 [n_embedded, 512], L2-normalised.
* Series `faces.detected` (faces per sample) for the timeline.
"""

from __future__ import annotations

import json
import shutil
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, Literal

import numpy as np
from pydantic import Field

from amm.ml.faces import (
    FaceEngine,
    FaceModelError,
    QualityParams,
    align,
    blur_score,
    face_quality,
    head_pose,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services.media import MediaCancelled, RawFrames

DETECTIONS = "faces/detections.parquet"
EMBEDDINGS = "faces/embeddings.npy"
PARTS_DIR = "faces/parts"
SERIES_KEY = "faces.detected"
MAX_PENDING = 4  # embedding batches that may queue up before detection waits

COLUMNS = (
    "t", "frame", "shot", "x0", "y0", "x1", "y1",
    "k0x", "k0y", "k1x", "k1y", "k2x", "k2y", "k3x", "k3y", "k4x", "k4y",
    "score", "height_px", "blur", "yaw", "pitch", "roll", "quality", "emb",
)  # fmt: skip


class QualityConfig(StageConfig):
    size_lo_px: float
    size_hi_px: float
    blur_lo: float
    blur_hi: float
    yaw_max_deg: float
    pitch_max_deg: float


class FacesConfig(StageConfig):
    speed_only: ClassVar[frozenset[str]] = frozenset({"detect_threads"})

    backend: Literal["insightface", "none"]
    device: Literal["auto", "cpu"]
    fps: float
    det_size: int
    det_thresh: float
    min_face_px: float
    embed_min_px: float
    max_height: int
    rec_batch: int
    detect_threads: int = Field(ge=1, le=8)
    part_s: float
    quality: QualityConfig


def shot_index(shots: list[dict[str, Any]], t: np.ndarray) -> np.ndarray:
    """The shot containing each time (-1 outside every shot)."""
    if not shots:
        return np.full(len(t), -1, np.int32)
    starts = np.asarray([float(s["start_s"]) for s in shots])
    ends = np.asarray([float(s["end_s"]) for s in shots])
    j = np.searchsorted(starts, t, side="right") - 1
    ok = (j >= 0) & (t < ends[np.clip(j, 0, len(ends) - 1)] + 1e-6)
    return np.where(ok, j, -1).astype(np.int32)


@register
class FacesStage(Stage):
    name = "faces"
    version = "1"
    depends_on = ("proxy", "shots")
    resource = "gpu-heavy"
    config_model = FacesConfig
    label = "Faces"
    description = "InsightFace buffalo_l: boxes, landmarks, quality, ArcFace embeddings"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: FacesConfig = ctx.config
        proxy = ctx.upstream["proxy"]
        src = ctx.path(proxy["proxy"])
        duration = float(proxy.get("duration_s") or ctx.movie.duration_s or 0.0)
        if duration <= 0:
            raise NonRetryableError("proxy has no duration")
        shots = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())["shots"]
        w, h = self._dims(cfg, proxy)
        n_parts = max(1, int(np.ceil(duration / cfg.part_s)))
        parts_dir = ctx.path(PARTS_DIR)

        state = ctx.checkpoint()
        done: set[int] = set(state.get("parts_done") or [])
        if not done and parts_dir.exists():
            shutil.rmtree(parts_dir)  # leftovers of a run with other settings
        parts_dir.mkdir(parents=True, exist_ok=True)
        if done:
            ctx.log(f"Resuming: {len(done)} of {n_parts} parts already done")

        engine = self._load(ctx, cfg)
        t0 = time.monotonic()
        frames_done = 0
        try:
            for p in range(n_parts):
                if p in done:
                    continue
                ctx.check_cancelled()
                start = p * cfg.part_s
                dur = min(cfg.part_s, duration - start)
                frames_done += self._part(ctx, cfg, engine, src, w, h, p, start, dur, duration)
                done.add(p)
                ctx.save_checkpoint({"parts_done": sorted(done)})
        finally:
            if engine is not None:
                engine.close()
        seconds = time.monotonic() - t0

        ctx.progress(0.96, "writing detections")
        table, emb = self._join(ctx, n_parts, cfg.fps)
        t = table["t"]
        table["shot"] = shot_index(shots, t)
        self._write(ctx, cfg, table, emb, duration)
        shutil.rmtree(parts_dir, ignore_errors=True)
        ctx.clear_checkpoint()

        n = len(t)
        n_frames = int(np.ceil(duration * cfg.fps))
        per_frame = np.bincount(table["frame"].astype(np.int64), minlength=n_frames)
        ctx.log(
            f"{n} faces in {n_frames} samples ({(per_frame > 0).mean():.0%} of frames have a "
            f"face), {emb.shape[0]} embedded; {frames_done / max(seconds, 1e-6):.1f} fps on "
            f"{engine.device if engine else 'none'}"
        )
        return {
            "files": [DETECTIONS, EMBEDDINGS],
            "detections": DETECTIONS,
            "embeddings": EMBEDDINGS,
            "fps": cfg.fps,
            "frame_size": [w, h],
            "backend": cfg.backend,
            "model": engine.name if engine else None,
            "metrics": {
                "faces": n,
                "embedded": int(emb.shape[0]),
                "samples": n_frames,
                "frames_with_faces": round(float((per_frame > 0).mean()), 4) if n_frames else 0,
                "max_faces_per_frame": int(per_frame.max()) if n_frames else 0,
                "fps_processed": round(frames_done / max(seconds, 1e-6), 1),
                "device": engine.device if engine else "none",
            },
        }

    def discard_partial(self, ctx: StageContext) -> None:
        shutil.rmtree(ctx.path(PARTS_DIR), ignore_errors=True)

    # -- steps --------------------------------------------------------------------------------
    @staticmethod
    def _dims(cfg: FacesConfig, proxy: dict[str, Any]) -> tuple[int, int]:
        pw, ph = int(proxy.get("width") or 1280), int(proxy.get("height") or 720)
        h = min(cfg.max_height, ph) // 2 * 2
        w = max(2, round(pw * h / ph / 2) * 2)
        return w, h

    def _load(self, ctx: StageContext, cfg: FacesConfig) -> FaceEngine | None:
        if cfg.backend == "none":
            ctx.log("Face backend 'none': no faces are detected", "warning")
            return None
        from amm.core.config import get_settings
        from amm.ml.faces import load_engine

        ctx.progress(0.01, "loading InsightFace buffalo_l")
        try:
            return load_engine(
                get_settings().amm_model_dir,
                device=cfg.device,
                det_size=(cfg.det_size, cfg.det_size),
                det_thresh=cfg.det_thresh,
            )
        except FaceModelError as exc:
            raise NonRetryableError(str(exc)) from exc

    def _part(
        self,
        ctx: StageContext,
        cfg: FacesConfig,
        engine: FaceEngine | None,
        src: Path,
        w: int,
        h: int,
        p: int,
        start: float,
        dur: float,
        duration: float,
    ) -> int:
        qp = QualityParams(**cfg.quality.model_dump())
        rows: list[list[float]] = []
        k0 = round(start * cfg.fps)
        k = k0
        embs: list[np.ndarray] = []
        if engine is not None and dur > 0:
            reader = RawFrames(
                src,
                f"fps={cfg.fps:g},scale={w}:{h}:flags=area",
                w,
                h,
                batch=8,
                input_args=["-ss", f"{start:.3f}", "-t", f"{dur:.3f}"],
                should_stop=lambda: ctx.cancelled,
                on_pid=ctx.track_child,
            )
            # Two detector calls at a time (55 → 88 fps on Apple Silicon), and embeddings beside
            # them. Results are collected in frame order, so the output does not depend on timing.
            rec_batch = ctx.batch(cfg.rec_batch)
            n_crops = 0
            crops: list[np.ndarray] = []
            pending: deque[Future[np.ndarray]] = deque()
            with (
                ThreadPoolExecutor(cfg.detect_threads) as detect,
                ThreadPoolExecutor(1) as embed,
            ):
                try:
                    for batch in reader:
                        ks = range(k, k + len(batch))
                        k += len(batch)
                        for found, faces in detect.map(
                            partial(self._frame, engine, cfg, qp), batch, ks
                        ):
                            for row, crop in zip(found, faces, strict=True):
                                if crop is not None:
                                    row[-1] = float(n_crops)  # row in the part's matrix
                                    n_crops += 1
                                    crops.append(crop)
                                rows.append(row)
                        while len(crops) >= rec_batch:
                            pending.append(
                                embed.submit(engine.embed_aligned, crops[:rec_batch], rec_batch)
                            )
                            crops = crops[rec_batch:]
                        while pending and (pending[0].done() or len(pending) > MAX_PENDING):
                            embs.append(pending.popleft().result())
                        ctx.progress(0.02 + 0.93 * min(1.0, k / cfg.fps / duration),
                                     f"detecting faces ({engine.device})")  # fmt: skip
                except MediaCancelled:
                    ctx.check_cancelled()
                    raise
                if crops:
                    pending.append(embed.submit(engine.embed_aligned, crops, rec_batch))
                embs += [f.result() for f in pending]
        emb = np.concatenate(embs) if embs else np.zeros((0, 512), np.float32)
        arr = np.asarray(rows, dtype=np.float64).reshape(-1, len(COLUMNS) - 1)
        with ctx.atomic(f"{PARTS_DIR}/part_{p:04d}.npz") as tmp, open(tmp, "wb") as fh:
            np.savez(fh, rows=arr, emb=emb.astype(np.float16))
        return k - k0

    @staticmethod
    def _frame(
        engine: FaceEngine,
        cfg: FacesConfig,
        qp: QualityParams,
        img: np.ndarray,
        k: int,
    ) -> tuple[list[list[float]], list[np.ndarray | None]]:
        """One frame's rows and, for each, the aligned crop to embed (None: too small)."""
        h, w = img.shape[:2]
        t = k / cfg.fps
        rows: list[list[float]] = []
        crops: list[np.ndarray | None] = []
        for f in engine.detect(img):
            x0, y0, x1, y1 = (float(v) for v in f.box)
            height = y1 - y0
            if height < cfg.min_face_px:
                continue
            yaw, pitch, roll = head_pose(f.kps)
            crop = align(img, f.kps)
            blur = blur_score(crop)
            q = face_quality(f.score, height, blur, yaw, pitch, qp)
            crops.append(crop if height >= cfg.embed_min_px else None)
            kps = (f.kps / np.array([w, h], np.float32)).ravel().tolist()
            rows.append([t, float(k), x0 / w, y0 / h, x1 / w, y1 / h, *kps, f.score,
                         height, blur, yaw, pitch, roll, q, -1.0])  # fmt: skip
        return rows, crops

    def _join(
        self, ctx: StageContext, n_parts: int, fps: float
    ) -> tuple[dict[str, np.ndarray], np.ndarray]:
        cols = [c for c in COLUMNS if c != "shot"]
        rows_all: list[np.ndarray] = []
        embs: list[np.ndarray] = []
        offset = 0
        for p in range(n_parts):
            with np.load(ctx.path(f"{PARTS_DIR}/part_{p:04d}.npz")) as z:
                rows, emb = z["rows"], z["emb"]
            if len(rows):
                e = rows[:, -1]
                rows[:, -1] = np.where(e >= 0, e + offset, -1)
                rows_all.append(rows)
            embs.append(emb)
            offset += emb.shape[0]
        arr = np.concatenate(rows_all) if rows_all else np.zeros((0, len(cols)))
        table = {c: arr[:, i] for i, c in enumerate(cols)}
        for c in ("frame", "emb"):
            table[c] = table[c].astype(np.int64)
        emb = np.concatenate(embs) if embs else np.zeros((0, 512), np.float16)
        return table, emb.astype(np.float16)

    def _write(
        self,
        ctx: StageContext,
        cfg: FacesConfig,
        table: dict[str, np.ndarray],
        emb: np.ndarray,
        duration: float,
    ) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        from amm.services.series import write_series

        f32 = {"x0", "y0", "x1", "y1", "score", "blur", "yaw", "pitch", "roll", "quality",
               "height_px"} | {c for c in COLUMNS if c.startswith("k")}  # fmt: skip
        cols: dict[str, Any] = {}
        for c in COLUMNS:
            v = table[c]
            if c in f32:
                cols[c] = pa.array(v.astype(np.float32))
            elif c in ("frame", "emb", "shot"):
                cols[c] = pa.array(v.astype(np.int32))
            else:
                cols[c] = pa.array(v.astype(np.float64))
        with ctx.atomic(DETECTIONS) as tmp:
            pq.write_table(pa.table(cols), tmp, compression="zstd")
        with ctx.atomic(EMBEDDINGS) as tmp, open(tmp, "wb") as fh:
            np.save(fh, emb)

        n_frames = int(np.ceil(duration * cfg.fps))
        if n_frames:
            counts = np.bincount(table["frame"], minlength=n_frames)[:n_frames]
            with ctx.db() as s:
                write_series(
                    s,
                    ctx.movie_dir,
                    ctx.movie.id,
                    SERIES_KEY,
                    np.arange(n_frames) / cfg.fps,
                    {"count": counts.astype(np.float64)},
                    resolution_hz=cfg.fps,
                    stage_version=self.version,
                )


def load_detections(path: Path) -> dict[str, np.ndarray]:
    import pyarrow.parquet as pq

    t = pq.read_table(path)
    return {c: t.column(c).to_numpy() for c in t.column_names}
