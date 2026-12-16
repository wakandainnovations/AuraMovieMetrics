"""Voice activity detection on 16 kHz mono audio.

- `silero`: Silero VAD v6 (the ONNX model bundled with faster-whisper, no download), run over
  blocks of `block_s` with `overlap_s` of context so a 2 h film never sits in memory at once.
- `energy`: a weight-free frame-energy detector relative to the file's own loud level (tests).

Both return merged `(start_s, end_s)` regions.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

import numpy as np

from amm.ml import audio_io

SR = 16000
Region = tuple[float, float]


def merge(regions: Iterable[Region], gap_s: float = 0.0) -> list[Region]:
    out: list[list[float]] = []
    for a, b in sorted(regions):
        if out and a <= out[-1][1] + gap_s:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def intersect(a: list[Region], b: list[Region]) -> list[Region]:
    out: list[Region] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if hi > lo:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def subtract(a: list[Region], b: list[Region]) -> list[Region]:
    out: list[Region] = []
    for lo, hi in a:
        cur = lo
        for c, d in b:
            if d <= cur or c >= hi:
                continue
            if c > cur:
                out.append((cur, c))
            cur = max(cur, d)
        if cur < hi:
            out.append((cur, hi))
    return out


def overlap_s(lo: float, hi: float, regions: list[Region]) -> float:
    """Seconds of [lo, hi) covered by sorted, disjoint regions (binary search)."""
    import bisect

    starts = [r[0] for r in regions]
    k = max(0, bisect.bisect_right(starts, lo) - 1)
    total = 0.0
    while k < len(regions) and regions[k][0] < hi:
        total += max(0.0, min(hi, regions[k][1]) - max(lo, regions[k][0]))
        k += 1
    return total


def detect(
    path: Path,
    backend: Literal["silero", "energy"],
    *,
    threshold: float,
    min_speech_s: float,
    min_silence_s: float,
    pad_s: float,
    block_s: float = 600.0,
    overlap_s: float = 2.0,
    energy_floor_db: float = 35.0,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[float], None] = lambda f: None,
) -> list[Region]:
    inf = audio_io.info(path)
    total = inf.frames / inf.sample_rate
    if backend == "energy":
        return _energy(path, total, energy_floor_db, min_speech_s, min_silence_s, pad_s)
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    opts = VadOptions(
        threshold=threshold,
        min_speech_duration_ms=int(min_speech_s * 1000),
        min_silence_duration_ms=int(min_silence_s * 1000),
        speech_pad_ms=int(pad_s * 1000),
    )
    found: list[Region] = []
    t = 0.0
    while t < total:
        if should_stop():
            break
        lo = max(0.0, t - overlap_s)
        hi = min(total, t + block_s)
        x = audio_io.read(
            path,
            round(lo * inf.sample_rate),
            round((hi - lo) * inf.sample_rate),
            mono=True,
            sr_out=SR,
        )
        for c in get_speech_timestamps(x, opts, sampling_rate=SR):
            found.append((lo + c["start"] / SR, lo + c["end"] / SR))
        t = hi
        on_progress(min(1.0, t / max(total, 1e-6)))
    return merge(found)


def _energy(
    path: Path, total: float, floor_db: float, min_speech_s: float, min_silence_s: float, pad: float
) -> list[Region]:
    hz = 50.0
    db = audio_io.block_db_file(path, hz)
    if not len(db):
        return []
    ref = float(np.percentile(db, 95))
    active = db > ref - floor_db
    regions: list[Region] = []
    i = 0
    while i < len(active):
        if active[i]:
            j = i
            while j < len(active) and active[j]:
                j += 1
            regions.append((max(0.0, i / hz - pad), min(total, j / hz + pad)))
            i = j
        else:
            i += 1
    merged = merge(regions, min_silence_s)
    return [(a, b) for a, b in merged if b - a >= min_speech_s]
