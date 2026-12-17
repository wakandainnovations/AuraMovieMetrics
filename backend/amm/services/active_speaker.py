"""Active-speaker planning and scoring helpers (the `active_speaker` stage decodes and runs the
models; everything here is pure and unit tested).

* **Segments**: a face track's span ∩ the dialogue (utterances padded by `pad_s`), at least
  `min_segment_s`, at most `max_segment_s` (longer ones are split). Only these are scored: a face
  can only be the speaker while someone speaks.
* **Windows**: segments of all tracks grouped into decode windows (one ffmpeg seek each), joined
  across gaps ≤ `join_gap_s` and closed after `max_window_s`.
* **Boxes at 25 fps**: the 4 fps track boxes linearly interpolated at frame times (sample `k`
  covers `[t_k, t_k + 1/fps)`, so it is placed at its midpoint).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.ml.active_speaker import VIDEO_FPS

ASD_PARQUET = "speaker/asd.parquet"
ASD_JSON = "speaker/asd.json"
PARTS_DIR = "speaker/parts"


@dataclass(frozen=True)
class SegmentParams:
    pad_s: float = 0.3
    min_segment_s: float = 0.2
    max_segment_s: float = 30.0
    join_gap_s: float = 1.0
    max_window_s: float = 60.0


@dataclass
class Segment:
    track: int
    start: float
    end: float

    @property
    def dur(self) -> float:
        return self.end - self.start


@dataclass
class Window:
    start: float
    end: float
    segments: list[Segment] = field(default_factory=list)


def merge_spans(spans: list[tuple[float, float]], gap: float = 0.0) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def speech_spans(utterances: list[dict[str, Any]], pad_s: float) -> list[tuple[float, float]]:
    return merge_spans(
        [(max(0.0, float(u["start_s"]) - pad_s), float(u["end_s"]) + pad_s)
         for u in utterances if u.get("kind", "dialogue") == "dialogue"]
    )  # fmt: skip


def plan_segments(
    tracks: dict[int, tuple[float, float]],
    speech: list[tuple[float, float]],
    p: SegmentParams,
) -> list[Segment]:
    import bisect

    starts = [a for a, _ in speech]
    out: list[Segment] = []
    for tid, (ta, tb) in sorted(tracks.items()):
        k = max(0, bisect.bisect_right(starts, ta) - 1)
        while k < len(speech) and speech[k][0] < tb:
            a, b = max(ta, speech[k][0]), min(tb, speech[k][1])
            k += 1
            if b - a < p.min_segment_s:
                continue
            n = max(1, int(np.ceil((b - a) / p.max_segment_s)))
            step = (b - a) / n
            for i in range(n):
                out.append(Segment(tid, a + i * step, a + (i + 1) * step if i < n - 1 else b))
    return out


def plan_windows(segments: list[Segment], p: SegmentParams) -> list[Window]:
    out: list[Window] = []
    for s in sorted(segments, key=lambda s: (s.start, s.track)):
        w = out[-1] if out else None
        if w and s.start <= w.end + p.join_gap_s and s.start - w.start < p.max_window_s:
            w.segments.append(s)
            w.end = max(w.end, s.end)
        else:
            out.append(Window(s.start, s.end, [s]))
    return out


def presence(spans: list[tuple[float, float]], t: np.ndarray) -> np.ndarray:
    """1.0 where `t` falls inside one of the (sorted, merged) spans, else 0.0."""
    if not spans:
        return np.zeros(len(t), np.float32)
    a = np.asarray([x for x, _ in spans])
    b = np.asarray([y for _, y in spans])
    k = np.searchsorted(a, t, side="right") - 1
    inside = (k >= 0) & (t < b[np.clip(k, 0, None)])
    return inside.astype(np.float32)


def frame_times(start: float, end: float) -> np.ndarray:
    """25 fps frame times in [start, end)."""
    k0 = int(np.ceil(start * VIDEO_FPS - 1e-6))
    k1 = int(np.ceil(end * VIDEO_FPS - 1e-6))
    return np.arange(k0, max(k0, k1)) / VIDEO_FPS


def interp_boxes(sample_t: np.ndarray, boxes: np.ndarray, t: np.ndarray, fps: float) -> np.ndarray:
    """[n, 4] boxes (any units) at times `t` from samples at `sample_t` (sample starts)."""
    mid = sample_t + 0.5 / fps
    return np.stack([np.interp(t, mid, boxes[:, j]) for j in range(4)], axis=1)


def load_track_boxes(parquet: Any) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """track → (sample times, [n, 4] fractional boxes), sorted by time."""
    import pyarrow.parquet as pq

    tb = pq.read_table(parquet, columns=["t", "track", "x0", "y0", "x1", "y1"])
    t = tb.column("t").to_numpy()
    tr = tb.column("track").to_numpy()
    box = np.stack([tb.column(c).to_numpy() for c in ("x0", "y0", "x1", "y1")], 1)
    order = np.lexsort((t, tr))
    t, tr, box = t[order], tr[order], box[order]
    out: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    if not len(tr):
        return out
    cuts = np.flatnonzero(np.diff(tr)) + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(tr)], strict=True):
        out[int(tr[a])] = (t[a:b], box[a:b])
    return out


def small_tracks(
    boxes: dict[int, tuple[np.ndarray, np.ndarray]], frame_h: int, min_px: float
) -> set[int]:
    """Tracks whose median face height is under `min_px` (lips are a few pixels: noise)."""
    return {tid for tid, (_, b) in boxes.items()
            if float(np.median(b[:, 3] - b[:, 1])) * frame_h < min_px}  # fmt: skip


# --------------------------------------------------------------------------------------------
# reading the scores back
# --------------------------------------------------------------------------------------------
@dataclass
class TrackScores:
    t: np.ndarray  # frame times
    p: np.ndarray  # P(speaking)


def load_scores(path: Any) -> dict[int, TrackScores]:
    import pyarrow.parquet as pq

    tb = pq.read_table(path, columns=["track", "t", "p"])
    tr = tb.column("track").to_numpy()
    t = tb.column("t").to_numpy()
    p = tb.column("p").to_numpy().astype(np.float32)
    order = np.lexsort((t, tr))
    tr, t, p = tr[order], t[order], p[order]
    out: dict[int, TrackScores] = {}
    if not len(tr):
        return out
    cuts = np.flatnonzero(np.diff(tr)) + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(tr)], strict=True):
        out[int(tr[a])] = TrackScores(t[a:b], p[a:b])
    return out


def window_mean(ts: TrackScores, a: float, b: float) -> tuple[float, int]:
    """Mean P(speaking) of the track's frames in [a, b) and how many frames that is."""
    i, j = np.searchsorted(ts.t, [a, b])
    if j <= i:
        return 0.0, 0
    return float(np.nanmean(ts.p[i:j])), int(j - i)


def speaking_at(scores: dict[int, TrackScores], times: np.ndarray, half_s: float) -> dict[int, Any]:
    """track → P(speaking) around each of `times` (± half_s), NaN where not scored."""
    out: dict[int, Any] = defaultdict(list)
    for tid, ts in scores.items():
        lo = np.searchsorted(ts.t, times - half_s)
        hi = np.searchsorted(ts.t, times + half_s)
        csum = np.r_[0.0, np.cumsum(np.nan_to_num(ts.p))]
        n = hi - lo
        with np.errstate(invalid="ignore", divide="ignore"):
            out[tid] = np.where(n > 0, (csum[hi] - csum[lo]) / np.maximum(n, 1), np.nan)
    return dict(out)
