"""Curated movie events from AudioSet probabilities (pure numpy; see taxonomy/audio.yaml).

A category's score at each step = max over its AudioSet classes, per source (mix / music stem),
then the max over the sources it lists. Events come from hysteresis on that score (open at
`threshold`, stay open while ≥ `release`), joined across gaps ≤ `merge_gap_s`, and kept when
they last ≥ `min_duration_s`. Each event stores its evidence: peak and mean score, which source
peaked, and the strongest AudioSet classes at the peak.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.ml.audioset import audioset_labels, label_index
from amm.taxonomy.loader import AudioEventCategory, AudioTaxonomy


@dataclass
class Event:
    category: str
    start_s: float
    end_s: float
    peak: float
    mean: float
    peak_s: float
    source: str
    top: list[tuple[str, float]] = field(default_factory=list)
    per_source: dict[str, float] = field(default_factory=dict)  # peak score on each source


def pool_max(probs: np.ndarray, hz: float, out_hz: float) -> np.ndarray:
    """Max-pool rows from `hz` to `out_hz` (out_hz ≤ hz)."""
    if not len(probs):
        return probs
    k = max(1, round(hz / out_hz))
    n = int(np.ceil(len(probs) / k))
    pad = np.full((n * k, probs.shape[1]), -np.inf, np.float32)
    pad[: len(probs)] = probs
    return np.asarray(pad.reshape(n, k, -1).max(axis=1), np.float32)


def category_scores(
    cat: AudioEventCategory, sources: Mapping[str, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(score [T], index of the source that gave it [T], source names)."""
    idx = label_index()
    cols = [idx[a] for a in cat.audioset]
    names: list[str] = [s for s in cat.sources if s in sources]
    if not names:
        n = len(next(iter(sources.values()))) if sources else 0
        return np.zeros(n, np.float32), np.zeros(n, np.int64), []
    n = min(len(sources[s]) for s in names)
    per = np.stack([sources[s][:n, cols].max(axis=1) for s in names])
    return per.max(axis=0), per.argmax(axis=0), names


def hysteresis(score: np.ndarray, threshold: float, release: float) -> list[tuple[int, int]]:
    """[(i0, i1)) runs that reach `threshold` and extend while score ≥ `release`."""
    out: list[tuple[int, int]] = []
    above = score >= release
    i, n = 0, len(score)
    while i < n:
        if score[i] >= threshold:
            a = i
            while a > 0 and above[a - 1] and (not out or a - 1 >= out[-1][1]):
                a -= 1
            b = i
            while b < n and above[b]:
                b += 1
            out.append((a, b))
            i = b
        else:
            i += 1
    return out


def merge_runs(runs: list[tuple[int, int]], gap: int) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= gap:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def detect(
    tax: AudioTaxonomy,
    sources: Mapping[str, np.ndarray],
    hz: float,
    merge_gap_s: float,
    top_k: int = 3,
) -> tuple[list[Event], dict[str, np.ndarray]]:
    """Events for every category, and the per-category score series."""
    labels = audioset_labels()
    events: list[Event] = []
    series: dict[str, np.ndarray] = {}
    for cat in tax.events:
        score, src_idx, names = category_scores(cat, sources)
        series[cat.id] = score
        if not names:
            continue
        runs = merge_runs(hysteresis(score, cat.threshold, cat.release), round(merge_gap_s * hz))
        for a, b in runs:
            if (b - a) / hz < cat.min_duration_s:
                continue
            p = a + int(np.argmax(score[a:b]))
            src = names[int(src_idx[p])]
            row = sources[src][p]
            cand = [(labels[i], float(row[i])) for i in (label_index()[x] for x in cat.audioset)]
            cand.sort(key=lambda x: -x[1])
            cols = [label_index()[x] for x in cat.audioset]
            per = {s: round(float(sources[s][a:b, cols].max()), 3) for s in names}
            events.append(
                Event(
                    cat.id,
                    a / hz,
                    b / hz,
                    float(score[p]),
                    float(score[a:b].mean()),
                    (p + 0.5) / hz,
                    src,
                    [(k, round(v, 3)) for k, v in cand[:top_k]],
                    per,
                )
            )
    events.sort(key=lambda e: (e.start_s, e.category))
    return events, series


def event_source(e: Event, cat: AudioEventCategory) -> str:
    """mix / music, or both when every listed source reached the threshold."""
    hits = [s for s, v in e.per_source.items() if v >= cat.threshold]
    return "both" if len(hits) > 1 else e.source


def event_data(e: Event, cat: AudioEventCategory) -> dict[str, Any]:
    return {
        "category": cat.id,
        "display": cat.label,
        "group": cat.group,
        "icon": cat.icon,
        "peak": round(e.peak, 3),
        "mean": round(e.mean, 3),
        "peak_s": round(e.peak_s, 2),
        "source": event_source(e, cat),
        "per_source": e.per_source,
        "audioset_top": [{"label": k, "p": v} for k, v in e.top],
        "rationale": (
            f"{cat.label}: peak {e.peak:.2f} at {e.peak_s:.1f} s on the {e.source} "
            f"({', '.join(f'{k} {v:.2f}' for k, v in e.top)}); threshold {cat.threshold}"
        ),
    }
