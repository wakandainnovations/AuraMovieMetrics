"""face_tracks: link the `faces` detections into tracks within shots (amm/services/face_tracking).

Outputs:
* `faces/tracks.parquet`: the bbox series per track, one row per tracked face: `t`, `frame`,
  `track`, box `x0 y0 x1 y1` (frame fractions), `score`, `quality`. The overlay endpoint reads it.
* `faces/tracks.npz`: `track_id`, `embedding` float32 [n, 512] (zeros when no face of the track was
  big enough to embed; `has_emb` says which), `quality`, `start_s`, `end_s`, `shot`, `n`.
* `faces/thumbs/<track>.webp`: the track's best face (one decode pass over the samples that hold a
  best face; ~1 min for a 2 h film).
* `face_tracks` rows (replaced): times, quality, embedding (real[]), the parquet path and a `data`
  blob (thumb, best face time/box, shot, detection count).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from amm.ml.faces import square_crop
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services.face_tracking import Track, TrackerParams, track_faces
from amm.services.media import MediaCancelled, RawFrames
from amm.stages.faces import load_detections

TRACKS_PARQUET = "faces/tracks.parquet"
TRACKS_NPZ = "faces/tracks.npz"
THUMBS_DIR = "faces/thumbs"


class TrackerConfig(StageConfig):
    high_score: float
    iou_min: float
    emb_min: float
    max_jump: float
    w_iou: float
    w_emb: float
    max_gap: int
    top_k: int
    ema: float


class ThumbConfig(StageConfig):
    size: int
    scale: float
    quality: int


class FaceTracksConfig(StageConfig):
    tracker: TrackerConfig
    thumbs: ThumbConfig


@register
class FaceTracksStage(Stage):
    name = "face_tracks"
    version = "2"  # 2: dark border on edge thumbnails
    depends_on = ("proxy", "shots", "faces")
    resource = "cpu"
    config_model = FaceTracksConfig
    label = "Face tracks"
    description = "Track faces within shots (IoU + embedding), best face thumbnails"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: FaceTracksConfig = ctx.config
        fo = ctx.upstream["faces"]
        fps = float(fo["fps"])
        det = load_detections(ctx.path(fo["detections"]))
        emb = np.load(ctx.path(fo["embeddings"]))
        shots = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())["shots"]

        t0 = time.monotonic()
        ctx.progress(0.05, "tracking")
        params = TrackerParams(**cfg.tracker.model_dump())
        track_of, tracks = track_faces(det, emb, fps, shots, params)
        track_s = time.monotonic() - t0
        ctx.progress(0.3, f"{len(tracks)} tracks; thumbnails")

        self._write_series(ctx, det, track_of)
        self._write_npz(ctx, tracks)
        thumbs = self._thumbs(ctx, cfg, fo, det, tracks, fps)
        self._store(ctx, det, tracks, thumbs)

        tracked = int((track_of >= 0).sum())
        lengths = np.asarray([t.end_s - t.start_s for t in tracks]) if tracks else np.zeros(0)
        ctx.log(
            f"{len(tracks)} tracks from {len(track_of)} faces ({tracked} tracked) in "
            f"{track_s:.1f} s; median track {np.median(lengths) if len(lengths) else 0:.1f} s; "
            f"{len(thumbs)} thumbnails"
        )
        return {
            "files": [TRACKS_PARQUET, TRACKS_NPZ],
            "tracks_parquet": TRACKS_PARQUET,
            "tracks_npz": TRACKS_NPZ,
            "thumbs_dir": THUMBS_DIR,
            "fps": fps,
            "metrics": {
                "tracks": len(tracks),
                "faces_tracked": tracked,
                "faces_untracked": int(len(track_of) - tracked),
                "median_track_s": round(float(np.median(lengths)), 2) if len(lengths) else 0,
                "tracks_with_embedding": sum(1 for t in tracks if t.embedding is not None),
                "thumbnails": len(thumbs),
            },
        }

    # -- outputs ------------------------------------------------------------------------------
    def _write_series(
        self, ctx: StageContext, det: dict[str, np.ndarray], track_of: np.ndarray
    ) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        sel = track_of >= 0
        order = np.argsort(det["t"][sel], kind="stable")
        cols = {
            "t": pa.array(det["t"][sel][order].astype(np.float64)),
            "frame": pa.array(det["frame"][sel][order].astype(np.int32)),
            "track": pa.array(track_of[sel][order].astype(np.int32)),
            **{c: pa.array(det[c][sel][order].astype(np.float32))
               for c in ("x0", "y0", "x1", "y1", "score", "quality")},
        }  # fmt: skip
        with ctx.atomic(TRACKS_PARQUET) as tmp:
            pq.write_table(pa.table(cols), tmp, compression="zstd")

    def _write_npz(self, ctx: StageContext, tracks: list[Track]) -> None:
        n = len(tracks)
        emb = np.zeros((n, 512), np.float32)
        has = np.zeros(n, bool)
        for i, t in enumerate(tracks):
            if t.embedding is not None:
                emb[i] = t.embedding
                has[i] = True
        with ctx.atomic(TRACKS_NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(
                fh,
                track_id=np.asarray([t.id for t in tracks], np.int32),
                embedding=emb,
                has_emb=has,
                quality=np.asarray([t.quality for t in tracks], np.float32),
                start_s=np.asarray([t.start_s for t in tracks], np.float64),
                end_s=np.asarray([t.end_s for t in tracks], np.float64),
                shot=np.asarray([t.shot for t in tracks], np.int32),
                n=np.asarray([t.n for t in tracks], np.int32),
            )

    def _thumbs(
        self,
        ctx: StageContext,
        cfg: FaceTracksConfig,
        fo: dict[str, Any],
        det: dict[str, np.ndarray],
        tracks: list[Track],
        fps: float,
    ) -> dict[int, str]:
        """One decode pass at `fps`, cropping each track's best face when its frame comes by."""
        import cv2

        out_dir = ctx.path(THUMBS_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("*.webp"):
            old.unlink()
        if not tracks:
            return {}
        want: dict[int, list[Track]] = {}
        for t in tracks:
            want.setdefault(int(det["frame"][t.best_row]), []).append(t)
        last = max(want)
        w, h = (int(v) for v in fo.get("frame_size") or (1280, 720))
        src = ctx.path(ctx.upstream["proxy"]["proxy"])
        reader = RawFrames(
            src,
            f"fps={fps:g},scale={w}:{h}:flags=area",
            w,
            h,
            batch=8,
            input_args=["-t", f"{(last + 2) / fps:.3f}"],
            should_stop=lambda: ctx.cancelled,
            on_pid=ctx.track_child,
        )
        thumbs: dict[int, str] = {}
        k = 0
        try:
            for batch in reader:
                for img in batch:
                    for t in want.get(k, ()):
                        r = t.best_row
                        box = np.array([det["x0"][r] * w, det["y0"][r] * h,
                                        det["x1"][r] * w, det["y1"][r] * h])  # fmt: skip
                        crop = square_crop(img, box, cfg.thumbs.scale, cfg.thumbs.size)
                        rel = f"{THUMBS_DIR}/{t.id}.webp"
                        bgr = cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)
                        opts = [cv2.IMWRITE_WEBP_QUALITY, cfg.thumbs.quality]
                        ok, buf = cv2.imencode(".webp", bgr, opts)
                        if ok:
                            ctx.path(rel).write_bytes(buf.tobytes())
                            thumbs[t.id] = rel
                    k += 1
                    if k > last:
                        break
                ctx.progress(0.3 + 0.55 * min(1.0, k / max(last, 1)), "thumbnails")
                if k > last:
                    break
        except MediaCancelled:
            ctx.check_cancelled()
            raise
        return thumbs

    def _store(
        self,
        ctx: StageContext,
        det: dict[str, np.ndarray],
        tracks: list[Track],
        thumbs: dict[int, str],
    ) -> None:
        from sqlalchemy import delete, insert, update

        from amm.db.models import Character, FaceTrack

        rows = []
        for t in tracks:
            r = t.best_row
            rows.append(
                {
                    "movie_id": ctx.movie.id,
                    "track_id": t.id,
                    "start_s": t.start_s,
                    "end_s": t.end_s,
                    "embedding": t.embedding.tolist() if t.embedding is not None else None,
                    "bbox_series_path": TRACKS_PARQUET,
                    "quality": t.quality,
                    "shot_idx": t.shot,
                    "n_dets": t.n,
                    "data": {
                        "thumb": thumbs.get(t.id),
                        "best_t": round(float(det["t"][r]), 3),
                        "best_box": [round(float(det[c][r]), 4) for c in ("x0", "y0", "x1", "y1")],
                        "quality_max": round(t.quality_max, 4),
                        "n_embedded": t.n_embedded,
                        "mean_height_px": round(float(np.mean(det["height_px"][t.rows])), 1),
                    },
                }
            )
        with ctx.db() as s:
            # characters point at tracks' clusters; both are rebuilt downstream
            s.execute(update(FaceTrack).where(FaceTrack.movie_id == ctx.movie.id)
                      .values(character_id=None))  # fmt: skip
            s.execute(delete(Character).where(Character.movie_id == ctx.movie.id))
            s.execute(delete(FaceTrack).where(FaceTrack.movie_id == ctx.movie.id))
            for i in range(0, len(rows), 500):
                s.execute(insert(FaceTrack), rows[i : i + 500])


def load_tracks_npz(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}
