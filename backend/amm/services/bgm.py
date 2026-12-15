"""Background-score cues, recurring themes and BGM drops (the `bgm_cues` stage's core).

1. **Cues.** Stretches the audio classes call `music` or `speech_over_music` (not `singing`: songs
   are P15's), joined across gaps ≤ `merge_gap_s`, at least `min_cue_s` long.
2. **Windows.** Each cue is cut into `window_s` windows (hop `hop_s`) of the music stem, embedded
   (CLAP, or chroma+MFCC offline). A cue is split where consecutive windows differ by more than
   `split_distance` (the score changes character without a gap), and cues longer than
   `max_cue_s` at their largest change. A cue's embedding is the normalised mean of its windows.
3. **Themes.** Agglomerative clustering (average linkage, cosine distance ≤ `theme_distance`)
   groups cues into motifs; theme ids are numbered by first appearance. A theme with ≥ 2 cues is
   *recurring*. Hero / villain roles are assigned later (P11/P13) when linked to characters.
4. **Drops.** "Sudden energy rise after a low": in the music-energy series, a point where the
   minimum over the previous `low_window_s` is ≤ `low_max` and the mean over the next
   `rise_window_s` is ≥ that low + `min_rise`. Peaks of the rise, ≥ `min_gap_s` apart, placed at the
   steepest climb. Each drop is attached to the cue it falls in.
5. **Mood** (CLAP only): softmax over the similarity to taxonomy `bgm_moods` prompts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CueConfig(_M):
    classes: list[str] = ["music", "speech_over_music"]
    merge_gap_s: float = 3.0
    min_cue_s: float = 6.0
    max_cue_s: float = 150.0
    window_s: float = 10.0
    hop_s: float = 5.0
    split_distance: float = 0.45


class ThemeConfig(_M):
    theme_distance: float = 0.25
    mood_temperature: float = 0.05


class DropConfig(_M):
    low_window_s: float = 4.0
    rise_window_s: float = 2.0
    low_max: float = 0.35
    min_rise: float = 0.3
    min_gap_s: float = 10.0
    smooth_s: float = 0.5


@dataclass
class Cue:
    start_s: float
    end_s: float
    windows: list[tuple[float, float]] = field(default_factory=list)
    emb: np.ndarray | None = None
    theme_id: int | None = None
    theme_size: int = 1
    confidence: float | None = None
    energy: float | None = None
    mood: dict[str, float] = field(default_factory=dict)
    drops: list[dict[str, float]] = field(default_factory=list)
    split_reason: str | None = None

    @property
    def duration(self) -> float:
        return self.end_s - self.start_s


def music_spans(segments: Sequence[dict[str, Any]], cfg: CueConfig) -> list[tuple[float, float]]:
    spans: list[list[float]] = []
    for s in segments:
        if s["label"] not in cfg.classes:
            continue
        a, b = float(s["start_s"]), float(s["end_s"])
        if spans and a - spans[-1][1] <= cfg.merge_gap_s:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    return [(a, b) for a, b in spans if b - a >= cfg.min_cue_s]


def windows_for(a: float, b: float, cfg: CueConfig) -> list[tuple[float, float]]:
    """Windows covering [a, b): `window_s` long every `hop_s`; short cues get one window."""
    if b - a <= cfg.window_s:
        return [(a, b)]
    starts = np.arange(a, b - cfg.window_s + 1e-6, cfg.hop_s)
    out = [(float(s), float(s + cfg.window_s)) for s in starts]
    if out[-1][1] < b - 1e-6:
        out.append((b - cfg.window_s, b))
    return out


def _norm(v: np.ndarray) -> np.ndarray:
    return np.asarray(v / max(float(np.linalg.norm(v)), 1e-12), np.float32)


def split_cue(cue: Cue, emb: np.ndarray, cfg: CueConfig) -> list[Cue]:
    """Split at large window-to-window changes (and long cues at the largest), keeping pieces
    ≥ min_cue_s. `emb` rows align with `cue.windows`."""
    if len(cue.windows) < 2:
        cue.emb = _norm(emb.mean(0)) if len(emb) else None
        return [cue]
    d = 1 - np.sum(emb[1:] * emb[:-1], axis=1)  # change between window k and k+1
    order = np.argsort(-d)
    for k in order:
        too_long = cue.duration > cfg.max_cue_s
        if d[k] < cfg.split_distance and not too_long:
            break
        # split at the start of window k+1's non-overlapping part: midpoint of the two centres
        t = (sum(cue.windows[k]) + sum(cue.windows[k + 1])) / 4
        if t - cue.start_s < cfg.min_cue_s or cue.end_s - t < cfg.min_cue_s:
            continue
        left = Cue(cue.start_s, t, [w for w in cue.windows[: k + 1]])
        right = Cue(t, cue.end_s, [w for w in cue.windows[k + 1 :]])
        why = (
            f"music changes (window distance {d[k]:.2f})"
            if d[k] >= cfg.split_distance
            else f"longer than {cfg.max_cue_s:.0f} s"
        )
        right.split_reason = why
        return split_cue(left, emb[: k + 1], cfg) + split_cue(right, emb[k + 1 :], cfg)
    cue.emb = _norm(emb.mean(0))
    return [cue]


def assign_themes(cues: list[Cue], cfg: ThemeConfig) -> None:
    with_emb = [c for c in cues if c.emb is not None]
    if not with_emb:
        return
    x = np.stack([c.emb for c in with_emb if c.emb is not None])
    if len(with_emb) == 1:
        labels = np.zeros(1, np.int64)
    else:
        from sklearn.cluster import AgglomerativeClustering

        labels = AgglomerativeClustering(
            n_clusters=None,
            metric="cosine",
            linkage="average",
            distance_threshold=cfg.theme_distance,
        ).fit_predict(x)
    # renumber by first appearance (cues are in time order)
    remap: dict[int, int] = {}
    for lab in labels:
        remap.setdefault(int(lab), len(remap) + 1)
    sizes = np.bincount(labels)
    for c, lab, v in zip(with_emb, labels, x, strict=True):
        c.theme_id = remap[int(lab)]
        c.theme_size = int(sizes[lab])
        centroid = _norm(x[labels == lab].mean(0))
        c.confidence = round(float(np.dot(v, centroid)), 3) if c.theme_size > 1 else None


def mood(
    emb: np.ndarray, text: np.ndarray, ids: Sequence[str], temperature: float, top: int = 3
) -> dict[str, float]:
    z = (text @ emb) / temperature
    p = np.exp(z - z.max())
    p /= p.sum()
    order = np.argsort(-p)[:top]
    return {ids[i]: round(float(p[i]), 3) for i in order}


def find_drops(t: np.ndarray, energy: np.ndarray, cfg: DropConfig) -> list[dict[str, float]]:
    """BGM drops in an energy series sampled at constant rate (see module doc)."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d

    if len(t) < 3:
        return []
    dt = float(np.median(np.diff(t)))
    e = uniform_filter1d(
        np.asarray(energy, np.float64), max(1, round(cfg.smooth_s / dt)), mode="nearest"
    )
    lw, rw = max(1, round(cfg.low_window_s / dt)), max(1, round(cfg.rise_window_s / dt))
    n = len(e)
    # low[i] = min(e[i-lw : i]); high[i] = mean(e[i : i+rw])
    low = np.full(n, np.inf)
    mins = minimum_filter1d(
        e, size=lw, origin=(lw - 1) // 2, mode="nearest"
    )  # min of e[i-lw+1 .. i]
    low[1:] = mins[:-1]
    c = np.concatenate([[0.0], np.cumsum(e)])
    hi_idx = np.minimum(np.arange(n) + rw, n)
    high = (c[hi_idx] - c[np.arange(n)]) / np.maximum(hi_idx - np.arange(n), 1)
    rise = high - low
    ok = (low <= cfg.low_max) & (rise >= cfg.min_rise) & np.isfinite(rise)
    cand = np.flatnonzero(ok)
    gap = max(1, round(cfg.min_gap_s / dt))
    chosen: list[int] = []
    for i in cand[np.argsort(-rise[cand])]:
        if all(abs(int(i) - j) >= gap for j in chosen):
            chosen.append(int(i))
    out = []
    for i in sorted(chosen):
        seg = e[max(0, i - lw // 2) : min(n, i + rw)]
        j = (
            max(0, i - lw // 2) + int(np.argmax(np.diff(seg, prepend=seg[0])))
            if len(seg) > 1
            else i
        )
        out.append(
            {
                "t": round(float(t[j]), 2),
                "low": round(float(low[i]), 3),
                "high": round(float(high[i]), 3),
                "rise": round(float(rise[i]), 3),
            }
        )
    return out
