"""Shot boundaries from detector output (pure functions; the `shots` stage does the I/O).

Conventions:

* Frames are indexed on the constant-rate decode of the proxy (`t = n / fps`).
* A TransNetV2 *transition run* is a maximal run of frames whose single-frame probability is
  > threshold, `[a, b]`. The reference post-processing ends the old shot at frame `a` and starts
  the new one at `b + 1`. The single-frame head marks about one frame per transition, so the
  transition's *extent* comes from the many-hot head (trained to cover every transition frame)
  plus any adjacent black hold. Shots here are contiguous (no gaps, so the timeline and "jump to
  next shot" never fall between shots):
  * an extent shorter than `gradual_min_frames` is a **cut** at frame `b + 1` (on real films the
    many-hot extent of a hard cut is 1 frame);
  * a longer extent is gradual. It is a **fade** when it holds frames darker than `fade_luma`, and
    the boundary is the middle of the longest dark stretch. Otherwise it is a **dissolve**, with
    the boundary in the middle of the extent.
* Shots shorter than `min_shot_s` (flash frames, detector noise) are merged into the neighbour
  across their weaker boundary.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class Boundary:
    frame: int  # first frame of the new shot
    kind: str  # cut | dissolve | fade
    span: tuple[int, int]  # transition frames [a, b] (a == b for a cut)
    confidence: float  # detector probability (max over the run), 0-1


@dataclass(frozen=True)
class ShotSpan:
    idx: int
    start_f: int
    end_f: int  # exclusive
    start_s: float
    end_s: float
    transition_in: str  # start | cut | dissolve | fade
    transition_s: float  # length of the incoming transition, seconds (0 for cuts)
    confidence: float  # of the incoming boundary (1.0 for the first shot)


def transition_runs(prob: np.ndarray, threshold: float) -> list[tuple[int, int]]:
    """Maximal runs [a, b] (inclusive) of frames with prob > threshold."""
    above = np.asarray(prob) > threshold
    if not above.any():
        return []
    edges = np.diff(above.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1) - 1
    return list(zip(starts.tolist(), ends.tolist(), strict=True))


def _longest_run(mask: np.ndarray) -> tuple[int, int] | None:
    runs = transition_runs(mask.astype(np.float32), 0.5)
    return max(runs, key=lambda r: (r[1] - r[0], -r[0])) if runs else None


def boundaries_from_predictions(
    prob: np.ndarray,
    luma: np.ndarray | None,
    *,
    threshold: float,
    gradual_min_frames: int,
    fade_luma: float,
    many: np.ndarray | None = None,
    many_threshold: float = 0.5,
    black_luma: float = 0.03,
    max_black_frames: int = 0,
    many_detect_peak: float | None = None,
    many_detect_min_frames: int = 8,
) -> list[Boundary]:
    """Boundaries from TransNetV2's two heads.

    The single-frame head (`prob`) decides *where* there is a transition. Its extent comes from
    the contiguous run of the many-hot head (`many` > `many_threshold`) around it. A gradual extent
    also takes up to `max_black_frames` of adjacent near-black frames (`luma` < `black_luma`, the
    hold of a fade through black). Transitions whose extents touch merge into one.

    The single-frame head misses some slow dissolves and fades, which the many-hot head still
    marks. With `many_detect_peak` set, a many-hot run of at least `many_detect_min_frames` that
    peaks at or above it, and holds no single-head detection, is a gradual transition too. Its
    confidence is the many-hot peak."""
    n = len(prob)
    seeds: list[tuple[int, int, float]] = [
        (a, b, float(np.max(prob[a : b + 1]))) for a, b in transition_runs(prob, threshold)
    ]
    if many is not None and many_detect_peak is not None:
        above = np.asarray(prob) > threshold
        for a, b in transition_runs(many, many_threshold):
            peak = float(np.max(many[a : b + 1]))
            if (
                b - a + 1 >= many_detect_min_frames
                and peak >= many_detect_peak
                and not above[a : b + 1].any()
            ):
                seeds.append((a, b, peak))
        seeds.sort()
    spans: list[list[Any]] = []  # [lo, hi, run_a, run_b, conf]
    for a, b, conf in seeds:
        lo, hi = a, b
        if many is not None:
            while lo > 0 and many[lo - 1] > many_threshold:
                lo -= 1
            while hi < n - 1 and many[hi + 1] > many_threshold:
                hi += 1
        # only a transition that is already gradual absorbs black: a hard cut next to a dark
        # shot (a title card, a night scene) must stay a cut on its frame
        if luma is not None and max_black_frames > 0 and hi - lo + 1 >= gradual_min_frames:
            k = 0
            while lo > 0 and k < max_black_frames and luma[lo - 1] < black_luma:
                lo, k = lo - 1, k + 1
            k = 0
            while hi < n - 1 and k < max_black_frames and luma[hi + 1] < black_luma:
                hi, k = hi + 1, k + 1
        if spans and lo <= spans[-1][1] + 1:
            last = spans[-1]
            last[1], last[3], last[4] = max(last[1], hi), b, max(last[4], conf)
        else:
            spans.append([lo, hi, a, b, conf])

    out: list[Boundary] = []
    for lo, hi, a, b, conf in spans:
        if lo == 0 and hi >= n - 1:
            continue  # the whole clip is "transition": no usable boundary
        if hi - lo + 1 < gradual_min_frames:
            frame, kind, span = b + 1, "cut", (a, b)
        else:
            dark = _longest_run(luma[lo : hi + 1] < fade_luma) if luma is not None else None
            if dark is not None:
                frame, kind = lo + (dark[0] + dark[1] + 1) // 2, "fade"
            else:
                frame, kind = (lo + hi + 1) // 2, "dissolve"
            span = (lo, hi)
        if 0 < frame < n:
            out.append(Boundary(frame, kind, span, round(conf, 4)))
    return out


def boundaries_from_cuts(cut_frames: Sequence[int], n_frames: int) -> list[Boundary]:
    """Cut frames (first frame of each new shot) from a detector without probabilities."""
    frames = sorted({int(f) for f in cut_frames if 0 < int(f) < n_frames})
    return [Boundary(f, "cut", (f - 1, f - 1), 1.0) for f in frames]


def shots_from_boundaries(
    boundaries: Sequence[Boundary], n_frames: int, fps: float, min_shot_s: float
) -> list[ShotSpan]:
    """Contiguous shots covering [0, n_frames). Too-short shots merge across their weaker edge."""
    if n_frames <= 0:
        return []
    bs = sorted({b.frame: b for b in boundaries if 0 < b.frame < n_frames}.values(),
                key=lambda b: b.frame)  # fmt: skip
    min_f = max(1, round(min_shot_s * fps))
    changed = True
    while changed and bs:
        changed = False
        edges = [0, *(b.frame for b in bs), n_frames]
        lengths = [edges[i + 1] - edges[i] for i in range(len(edges) - 1)]
        short = [i for i, ln in enumerate(lengths) if ln < min_f]
        if not short:
            break
        # merge the shortest first; drop its weaker neighbouring boundary
        i = min(short, key=lambda k: (lengths[k], k))
        left = bs[i - 1] if i - 1 >= 0 else None  # boundary at the shot's start
        right = bs[i] if i < len(bs) else None  # boundary at the shot's end
        if left is None and right is None:
            break
        if left is None:
            drop = right
        elif right is None:
            drop = left
        else:
            drop = left if left.confidence < right.confidence else right
        bs = [b for b in bs if b is not drop]
        changed = True

    out: list[ShotSpan] = []
    edges = [0, *(b.frame for b in bs), n_frames]
    for i in range(len(edges) - 1):
        b = bs[i - 1] if i > 0 else None
        trans_frames = 0 if b is None or b.kind == "cut" else b.span[1] - b.span[0] + 1
        out.append(
            ShotSpan(
                idx=i,
                start_f=edges[i],
                end_f=edges[i + 1],
                start_s=round(edges[i] / fps, 4),
                end_s=round(edges[i + 1] / fps, 4),
                transition_in="start" if b is None else b.kind,
                transition_s=round(trans_frames / fps, 4),
                confidence=1.0 if b is None else round(b.confidence, 4),
            )
        )
    return out
