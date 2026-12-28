"""facial_emotion: HSEmotion on the P09 face crops: AffectNet-8 probabilities + valence/arousal
per face per sampled frame.

1. Select (amm/services/face_emotion): tracked faces that pass the quality gate (not tiny,
   blurred, in profile or doubtful), at most `track_hz` readings per track per second (the best
   face of each slot).
2. Decode the proxy at the faces stage's rate and size in `part_s` parts (resumable, like
   `faces`), crop each selected box, run enet_b2_8 (classes) + enet_b0_8_va_mtl (valence,
   arousal).

Output `emotion/face.parquet`: `t`, `frame`, `track`, `det` (row in faces/detections.parquet),
box centre `cx cy` and height `h` (frame fractions), `quality`, `p_<label>` x 8, `valence`,
`arousal` (-1..1, the model's).
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.ml.emotion import FACE_LABELS, EmotionModelUnavailable, FaceEmotionModel, face_box_crop
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import face_emotion as fe
from amm.services.media import MediaCancelled, RawFrames
from amm.stages.faces import load_detections


class GateConfig(StageConfig):
    min_height_px: float
    min_blur: float
    max_yaw_deg: float
    max_pitch_deg: float
    min_score: float


class FacialEmotionConfig(StageConfig):
    backend: Literal["hsemotion", "none"]
    device: Literal["cpu", "auto"]
    batch: int
    crop_scale: float
    track_hz: float
    part_s: float
    gate: GateConfig


@register
class FacialEmotionStage(Stage):
    name = "facial_emotion"
    version = "1"
    depends_on = ("proxy", "faces", "face_tracks")
    resource = "gpu-heavy"
    config_model = FacialEmotionConfig
    label = "Facial emotion"
    description = "HSEmotion on face crops: 8 classes + valence/arousal, quality-gated"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        import pyarrow.parquet as pq

        cfg: FacialEmotionConfig = ctx.config
        fo, tro = ctx.upstream["faces"], ctx.upstream["face_tracks"]
        fps = float(fo["fps"])
        w, h = (int(v) for v in fo.get("frame_size") or (1280, 720))
        det = load_detections(ctx.path(fo["detections"]))
        tt = pq.read_table(ctx.path(tro["tracks_parquet"]),
                           columns=["frame", "track", "x0", "y0", "x1"])  # fmt: skip
        track = fe.track_of_detections(det, {c: tt.column(c).to_numpy() for c in tt.column_names})
        sel, skipped = (np.zeros(0, np.int64), {}) if cfg.backend == "none" else fe.select(
            det, track, fe.Gate(**cfg.gate.model_dump()), cfg.track_hz)  # fmt: skip
        ctx.log(f"{len(sel)} of {len(det['t'])} faces to read; skipped: "
                + ", ".join(f"{k} {v}" for k, v in skipped.items() if v))  # fmt: skip

        duration = float(ctx.upstream["proxy"].get("duration_s") or ctx.movie.duration_s or 0)
        n_parts = max(1, int(np.ceil(duration / cfg.part_s)))
        parts_dir = ctx.path(fe.PARTS_DIR)
        state = ctx.checkpoint()
        done: set[int] = set(state.get("parts_done") or [])
        if not done and parts_dir.exists():
            shutil.rmtree(parts_dir)
        parts_dir.mkdir(parents=True, exist_ok=True)
        model = self._load(ctx, cfg) if len(sel) else None
        src = ctx.path(ctx.upstream["proxy"]["proxy"])
        part_of = np.floor(det["t"][sel] / cfg.part_s).astype(np.int64) if len(sel) else sel
        t0 = time.monotonic()
        n_read = 0
        try:
            for p in range(n_parts):
                if p in done and (parts_dir / f"{p:04d}.npz").is_file():
                    continue
                ctx.check_cancelled()
                rows = sel[part_of == p]
                n_read += self._part(ctx, cfg, model, src, w, h, fps, det, rows, p,
                                     parts_dir / f"{p:04d}.npz")  # fmt: skip
                done.add(p)
                ctx.save_checkpoint({"parts_done": sorted(done)})
                ctx.progress(0.03 + 0.92 * (p + 1) / n_parts,
                             f"read {len(done)}/{n_parts} parts")  # fmt: skip
        finally:
            if model is not None:
                model.close()
        secs = time.monotonic() - t0

        table = self._join(parts_dir, n_parts, det, track)
        import pyarrow as pa

        with ctx.atomic(fe.FACE_PARQUET) as tmp:
            pq.write_table(pa.table(table), tmp, compression="zstd")
        shutil.rmtree(parts_dir, ignore_errors=True)
        ctx.clear_checkpoint()
        n = len(table["t"])
        top = np.asarray(FACE_LABELS)[np.argmax(np.stack([table[c] for c in fe.face_columns(
            FACE_LABELS)], 1), 1)] if n else np.zeros(0, str)  # fmt: skip
        mix = {lab: round(float((top == lab).mean()), 3) for lab in FACE_LABELS} if n else {}
        ctx.log(f"{n} faces read in {secs:.0f} s ({n_read / max(secs, 1e-6):.0f} faces/s); "
                f"top class share {json.dumps(mix)}")  # fmt: skip
        return {
            "files": [fe.FACE_PARQUET],
            "face_parquet": fe.FACE_PARQUET,
            "labels": list(FACE_LABELS),
            "model": FaceEmotionModel.name if cfg.backend != "none" else None,
            "metrics": {
                "faces": len(det["t"]),
                "read": n,
                "skipped": skipped,
                "tracks": len(np.unique(table["track"])) if n else 0,
                "faces_per_s": round(n_read / max(secs, 1e-6), 1),
                "top_class_share": mix,
            },
        }

    def discard_partial(self, ctx: StageContext) -> None:
        shutil.rmtree(ctx.path(fe.PARTS_DIR), ignore_errors=True)

    # -- steps --------------------------------------------------------------------------------
    def _load(self, ctx: StageContext, cfg: FacialEmotionConfig) -> FaceEmotionModel:
        from amm.core.config import get_settings

        ctx.progress(0.01, "loading HSEmotion")
        try:
            return FaceEmotionModel(get_settings().amm_model_dir, cfg.device, ctx.batch(cfg.batch))
        except EmotionModelUnavailable as exc:
            raise NonRetryableError(str(exc)) from exc

    def _part(
        self,
        ctx: StageContext,
        cfg: FacialEmotionConfig,
        model: FaceEmotionModel | None,
        src: Path,
        w: int,
        h: int,
        fps: float,
        det: dict[str, np.ndarray],
        rows: np.ndarray,
        p: int,
        out: Path,
    ) -> int:
        probs = np.zeros((len(rows), len(FACE_LABELS)), np.float32)
        va = np.zeros((len(rows), 2), np.float32)
        if len(rows) and model is not None:
            by_frame: dict[int, list[int]] = {}
            for j, r in enumerate(rows):
                by_frame.setdefault(int(det["frame"][r]), []).append(j)
            start = p * cfg.part_s
            k0 = round(start * fps)
            last = max(by_frame)
            reader = RawFrames(
                src,
                f"fps={fps:g},scale={w}:{h}:flags=area",
                w,
                h,
                batch=8,
                input_args=["-ss", f"{start:.3f}", "-t", f"{(last - k0 + 2) / fps:.3f}"],
                should_stop=lambda: ctx.cancelled,
                on_pid=ctx.track_child,
            )
            crops: list[np.ndarray] = []
            idx: list[int] = []
            k = k0
            try:
                for batch in reader:
                    for img in batch:
                        for j in by_frame.get(k, ()):
                            r = rows[j]
                            box = (det["x0"][r] * w, det["y0"][r] * h, det["x1"][r] * w,
                                   det["y1"][r] * h)  # fmt: skip
                            crops.append(face_box_crop(img, box, cfg.crop_scale))
                            idx.append(j)
                        k += 1
                    if len(crops) >= 256:
                        self._infer(model, crops, idx, probs, va)
                        crops, idx = [], []
                    if k > last:
                        break
            except MediaCancelled:
                ctx.check_cancelled()
                raise
            if crops:
                self._infer(model, crops, idx, probs, va)
        tmp = out.with_suffix(".tmp.npz")
        with open(tmp, "wb") as fh:
            np.savez(fh, rows=rows, probs=probs, va=va)
        tmp.replace(out)
        return len(rows)

    @staticmethod
    def _infer(model: FaceEmotionModel, crops: list[np.ndarray], idx: list[int],
               probs: np.ndarray, va: np.ndarray) -> None:  # fmt: skip
        p, v = model.predict(crops)
        probs[idx] = p
        va[idx] = v

    @staticmethod
    def _join(parts_dir: Path, n_parts: int, det: dict[str, np.ndarray],
              track: np.ndarray) -> dict[str, Any]:  # fmt: skip
        rows, probs, va = [], [], []
        for p in range(n_parts):
            f = parts_dir / f"{p:04d}.npz"
            if not f.is_file():
                continue
            with np.load(f) as z:
                rows.append(z["rows"])
                probs.append(z["probs"])
                va.append(z["va"])
        if not rows or not sum(len(r) for r in rows):
            return fe.empty_table(FACE_LABELS)
        r = np.concatenate(rows)
        pr = np.concatenate(probs)
        v = np.concatenate(va)
        order = np.argsort(det["t"][r], kind="stable")
        r, pr, v = r[order], pr[order], v[order]
        cols: dict[str, Any] = {
            "t": det["t"][r].astype(np.float64),
            "frame": det["frame"][r].astype(np.int32),
            "track": track[r].astype(np.int32),
            "det": r.astype(np.int32),
            "cx": ((det["x0"][r] + det["x1"][r]) / 2).astype(np.float32),
            "cy": ((det["y0"][r] + det["y1"][r]) / 2).astype(np.float32),
            "h": (det["y1"][r] - det["y0"][r]).astype(np.float32),
            "quality": det["quality"][r].astype(np.float32),
        }
        for j, c in enumerate(fe.face_columns(FACE_LABELS)):
            cols[c] = pr[:, j].astype(np.float32)
        cols["valence"] = v[:, 0].astype(np.float32)
        cols["arousal"] = v[:, 1].astype(np.float32)
        return cols
