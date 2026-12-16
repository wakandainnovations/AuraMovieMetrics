"""Face tracks within shots: a ByteTrack-style tracker with IoU + ArcFace similarity.

Samples are walked shot by shot (a cut ends every track). For each sample frame:

1. **High-score faces** (`score ≥ high_score`) are matched to the live tracks by the Hungarian
   algorithm on an affinity `w_iou · IoU + w_emb · cos(track, face)`. A pair is allowed when the
   boxes overlap (`IoU ≥ iou_min`), or when the faces look alike (`cos ≥ emb_min`) and the centre
   moved less than `max_jump` face widths. That second gate is what lets a fast-moving face (4
   samples a second is coarse) keep its track.
2. **Low-score faces** go to the tracks still unmatched, on IoU only (ByteTrack's second pass:
   motion-blurred or half-turned faces continue a track but never start one).
3. Unmatched high-score faces start new tracks. A track not seen for more than `max_gap` samples
   ends.

A track's embedding is the quality-weighted mean of its `top_k` best embedded faces (L2
normalised); its best face (highest quality) gives the thumbnail. Pure numpy/scipy: no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class TrackerParams:
    high_score: float = 0.6
    iou_min: float = 0.2
    emb_min: float = 0.45
    max_jump: float = 1.5  # face widths
    w_iou: float = 0.5
    w_emb: float = 0.5
    max_gap: int = 2  # samples
    top_k: int = 5
    ema: float = 0.7  # running track embedding: ema · old + (1 - ema) · new (for matching)


@dataclass
class _Live:
    tid: int
    box: np.ndarray
    emb: np.ndarray | None
    last_frame: int
    rows: list[int] = field(default_factory=list)


@dataclass
class Track:
    id: int
    shot: int
    rows: np.ndarray  # detection row indices, in time order
    start_s: float
    end_s: float
    n: int
    best_row: int
    quality: float  # mean of the top-k qualities
    quality_max: float
    embedding: np.ndarray | None  # 512, L2-normalised
    n_embedded: int

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "shot": self.shot,
            "start_s": round(self.start_s, 3),
            "end_s": round(self.end_s, 3),
            "n": self.n,
            "best_row": self.best_row,
            "quality": round(self.quality, 4),
            "quality_max": round(self.quality_max, 4),
            "n_embedded": self.n_embedded,
        }


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """IoU between boxes [n, 4] and [m, 4] (x0, y0, x1, y1)."""
    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0])
    y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2])
    y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    area_a = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    area_b = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    union = area_a[:, None] + area_b[None, :] - inter
    out: np.ndarray = np.where(union > 0, inter / np.maximum(union, 1e-12), 0.0)
    return out


def _assign(score: np.ndarray, valid: np.ndarray) -> list[tuple[int, int]]:
    from scipy.optimize import linear_sum_assignment

    if not score.size or not valid.any():
        return []
    cost = np.where(valid, 1.0 - score, 1e6)
    r, c = linear_sum_assignment(cost)
    return [(int(i), int(j)) for i, j in zip(r, c, strict=True) if valid[i, j]]


def track_faces(
    det: dict[str, np.ndarray],
    emb: np.ndarray,
    fps: float,
    shots: list[dict[str, Any]],
    p: TrackerParams,
) -> tuple[np.ndarray, list[Track]]:
    """Track ids per detection row (-1: not tracked) and the tracks, ordered by start time.

    `det` holds the columns of `faces/detections.parquet`; `emb` its embedding matrix. Boxes are in
    frame fractions; `aspect` (w/h) does not matter for IoU, but face widths for the jump gate are
    measured in the same units, so the gate is aspect-independent too."""
    n = len(det["t"])
    track_of = np.full(n, -1, np.int64)
    if n == 0:
        return track_of, []
    boxes = np.stack([det["x0"], det["y0"], det["x1"], det["y1"]], axis=1).astype(np.float64)
    e_row = det["emb"].astype(np.int64)
    embf = emb.astype(np.float32)
    order = np.lexsort((det["frame"], det["shot"]))
    frames = det["frame"].astype(np.int64)
    shot_col = det["shot"].astype(np.int64)

    live: list[_Live] = []
    finished: list[_Live] = []
    next_id = 0
    cur_shot: int | None = None

    def close_all() -> None:
        finished.extend(live)
        live.clear()

    i = 0
    while i < n:
        j = i
        f = frames[order[i]]
        s = shot_col[order[i]]
        while j < n and frames[order[j]] == f and shot_col[order[j]] == s:
            j += 1
        rows = order[i:j]
        i = j
        if s < 0:
            continue  # outside every shot (should not happen): never tracked
        if s != cur_shot:
            close_all()
            cur_shot = int(s)
        # drop tracks that have been gone too long
        keep: list[_Live] = []
        for tr in live:
            (keep if f - tr.last_frame <= p.max_gap + 1 else finished).append(tr)
        live[:] = keep

        b = boxes[rows]
        demb = [embf[e_row[r]] if e_row[r] >= 0 else None for r in rows]
        high = np.asarray([det["score"][r] >= p.high_score for r in rows])
        matched_t: set[int] = set()
        matched_d: set[int] = set()

        step = _Frame(int(f), rows, b, demb, matched_t, matched_d)
        _associate(live, step, [d for d in range(len(rows)) if high[d]], True, p)
        _associate(live, step, [d for d in range(len(rows)) if not high[d] and d not in matched_d],
                   False, p)  # fmt: skip
        for d in range(len(rows)):
            if d in matched_d or not high[d]:
                continue
            live.append(_Live(next_id, b[d], demb[d], int(f), [int(rows[d])]))
            next_id += 1
    close_all()

    tracks = [_finish(tr, det, embf, e_row, fps, shots, p) for tr in finished]
    tracks.sort(key=lambda t: (t.start_s, t.id))
    # renumber in time order so ids are stable and readable
    out: list[Track] = []
    for new_id, t in enumerate(tracks):
        t.id = new_id
        track_of[t.rows] = new_id
        out.append(t)
    return track_of, out


@dataclass
class _Frame:
    """One sample frame's detections while they are being associated."""

    f: int
    rows: np.ndarray
    boxes: np.ndarray
    embs: list[np.ndarray | None]
    matched_t: set[int]
    matched_d: set[int]


def _associate(live: list[_Live], fr: _Frame, d_idx: list[int], use_emb: bool,
               p: TrackerParams) -> None:  # fmt: skip
    """Hungarian matching of the frame's faces `d_idx` to the live tracks not yet matched."""
    t_idx = [k for k in range(len(live)) if k not in fr.matched_t]
    if not d_idx or not t_idx:
        return
    b = fr.boxes
    tb = np.stack([live[k].box for k in t_idx])
    iou = iou_matrix(tb, b[d_idx])
    sim = np.zeros_like(iou)
    jump_ok = np.zeros_like(iou, dtype=bool)
    if use_emb:
        for a, k in enumerate(t_idx):
            te = live[k].emb
            tw = max(live[k].box[2] - live[k].box[0], 1e-6)
            tc = (live[k].box[:2] + live[k].box[2:]) / 2
            for c, d in enumerate(d_idx):
                de = fr.embs[d]
                if te is not None and de is not None:
                    sim[a, c] = float(te @ de)
                dc = (b[d, :2] + b[d, 2:]) / 2
                jump_ok[a, c] = float(np.linalg.norm(dc - tc)) <= p.max_jump * tw
    valid = (iou >= p.iou_min) | ((sim >= p.emb_min) & jump_ok)
    score = p.w_iou * iou + p.w_emb * np.clip(sim, 0, 1)
    for a, c in _assign(score, valid):
        k, d = t_idx[a], d_idx[c]
        tr = live[k]
        tr.box = b[d]
        tr.last_frame = fr.f
        tr.rows.append(int(fr.rows[d]))
        de = fr.embs[d]
        if de is not None:
            tr.emb = de if tr.emb is None else _norm(p.ema * tr.emb + (1 - p.ema) * de)
        fr.matched_t.add(k)
        fr.matched_d.add(d)


def _norm(v: np.ndarray) -> np.ndarray:
    return np.asarray(v / max(float(np.linalg.norm(v)), 1e-12), dtype=np.float32)


def _finish(
    tr: _Live,
    det: dict[str, np.ndarray],
    embf: np.ndarray,
    e_row: np.ndarray,
    fps: float,
    shots: list[dict[str, Any]],
    p: TrackerParams,
) -> Track:
    rows = np.asarray(sorted(tr.rows, key=lambda r: det["t"][r]), dtype=np.int64)
    q = det["quality"][rows].astype(np.float64)
    shot = int(det["shot"][rows[0]])
    start = float(det["t"][rows[0]])
    end = float(det["t"][rows[-1]]) + 1.0 / fps
    if 0 <= shot < len(shots):
        end = min(end, float(shots[shot]["end_s"]))
    top = np.argsort(-q)[: p.top_k]
    emb_rows = [r for r in rows[np.argsort(-q)] if e_row[r] >= 0][: p.top_k]
    vec = None
    if emb_rows:
        w = np.asarray([max(det["quality"][r], 1e-3) for r in emb_rows])
        vec = _norm((embf[e_row[emb_rows]] * w[:, None]).sum(axis=0))
    return Track(
        id=tr.tid,
        shot=shot,
        rows=rows,
        start_s=start,
        end_s=max(end, start + 1e-3),
        n=len(rows),
        best_row=int(rows[int(np.argmax(q))]),
        quality=float(q[top].mean()),
        quality_max=float(q.max()),
        embedding=vec,
        n_embedded=int((e_row[rows] >= 0).sum()),
    )


def cooccurring_pairs(track_of: np.ndarray, frames: np.ndarray) -> set[tuple[int, int]]:
    """Pairs of tracks seen in the same sample frame (a must-not-link: one person cannot be two
    faces at once). Pairs are (low id, high id)."""
    pairs: set[tuple[int, int]] = set()
    sel = track_of >= 0
    if not sel.any():
        return pairs
    tf = np.stack([frames[sel], track_of[sel]], axis=1)
    tf = tf[np.lexsort((tf[:, 1], tf[:, 0]))]
    i = 0
    while i < len(tf):
        j = i
        while j < len(tf) and tf[j, 0] == tf[i, 0]:
            j += 1
        ids = sorted(set(tf[i:j, 1].tolist()))
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                pairs.add((ids[a], ids[b]))
        i = j
    return pairs
