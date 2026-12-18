"""Which faces get an emotion reading (P11 `facial_emotion`): the quality gate and the per-track
sampling rate. Pure functions over the P09 detection table."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

FACE_PARQUET = "emotion/face.parquet"
PARTS_DIR = "emotion/face_parts"


@dataclass(frozen=True)
class Gate:
    min_height_px: float  # tiny faces: expressions are not readable
    min_blur: float  # Laplacian variance of the aligned crop (P09 `blur`)
    max_yaw_deg: float  # profile faces: HSEmotion is trained on near-frontal faces
    max_pitch_deg: float
    min_score: float  # detector confidence


REASONS = ("small", "blurred", "profile", "doubtful", "untracked", "rate")


def gate_reasons(det: dict[str, np.ndarray], g: Gate) -> np.ndarray:
    """Per detection: the index into REASONS of the first gate it fails, -1 when it passes
    (tracking and the per-track rate are applied later)."""
    n = len(det["t"])
    out = np.full(n, -1, np.int8)
    checks = [
        (0, det["height_px"] < g.min_height_px),
        (1, det["blur"] < g.min_blur),
        (2, (np.abs(det["yaw"]) > g.max_yaw_deg) | (np.abs(det["pitch"]) > g.max_pitch_deg)),
        (3, det["score"] < g.min_score),
    ]
    for code, bad in checks:
        out[(out < 0) & bad] = code
    return out


def track_of_detections(det: dict[str, np.ndarray], tracks: dict[str, np.ndarray]) -> np.ndarray:
    """The P09 track of each detection (-1 when the tracker left it out). `faces/tracks.parquet`
    holds the tracked detections with their exact float32 boxes, so (frame, x0, y0, x1) is a key."""
    key = {(int(f), float(a), float(b), float(c)): int(tr)
           for f, a, b, c, tr in zip(tracks["frame"], tracks["x0"], tracks["y0"], tracks["x1"],
                                     tracks["track"], strict=True)}  # fmt: skip
    return np.asarray([key.get((int(f), float(a), float(b), float(c)), -1)
                       for f, a, b, c in zip(det["frame"], det["x0"].astype(np.float32),
                                             det["y0"].astype(np.float32),
                                             det["x1"].astype(np.float32), strict=True)],
                      np.int64)  # fmt: skip


def select(det: dict[str, np.ndarray], track: np.ndarray, g: Gate, track_hz: float
           ) -> tuple[np.ndarray, dict[str, int]]:  # fmt: skip
    """Indices of the detections to read, and how many were skipped for each reason. Within a
    track, a face is read at most every 1 / track_hz seconds (the best-quality face of each
    slot)."""
    reasons = gate_reasons(det, g)
    reasons[(reasons < 0) & (track < 0)] = REASONS.index("untracked")
    ok = np.flatnonzero(reasons < 0)
    keep: list[int] = []
    if len(ok):
        slot = np.floor(det["t"][ok] * track_hz).astype(np.int64) if track_hz > 0 \
            else np.arange(len(ok))  # fmt: skip
        q = det["quality"][ok]
        order = np.lexsort((-q, slot, track[ok]))  # per (track, slot): best quality first
        last: tuple[int, int] | None = None
        for i in order:
            k = (int(track[ok][i]), int(slot[i]))
            if k != last:
                keep.append(int(ok[i]))
                last = k
    sel = np.asarray(sorted(keep), np.int64)
    rate = np.setdiff1d(ok, sel)
    reasons[rate] = REASONS.index("rate")
    counts = {r: int((reasons == i).sum()) for i, r in enumerate(REASONS)}
    return sel, counts


def load_face_readings(path: Path) -> dict[str, np.ndarray]:
    import pyarrow.parquet as pq

    t = pq.read_table(path)
    return {c: t.column(c).to_numpy() for c in t.column_names}


def face_columns(labels: tuple[str, ...]) -> list[str]:
    return [f"p_{lab}" for lab in labels]


def empty_table(labels: tuple[str, ...]) -> dict[str, Any]:
    cols: dict[str, Any] = {c: np.zeros(0) for c in ("t", "cx", "cy", "h", "quality",
                                                      "valence", "arousal")}  # fmt: skip
    cols.update({c: np.zeros(0, np.int64) for c in ("frame", "track", "det")})
    cols.update({c: np.zeros(0) for c in face_columns(labels)})
    return cols
