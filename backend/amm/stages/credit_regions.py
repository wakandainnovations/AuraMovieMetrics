"""credit_regions: mark the opening credits, the title card and the end credits.

P08 runs credits OCR only inside these regions, and `scenes` keeps each one as its own scene.

Built from the per-sample frame stats of `shots` (4 per second). A sample *looks like credits* when
any of these holds:

* **text on dark**: text-line density ≥ `text_min` and dark fraction ≥ `dark_min` (cards, crawls
  on black),
* **overlay text**: density ≥ `overlay_text_min` with ≥ 2 text lines (names over picture),
* **rolling**: a steady upward shift ≥ `scroll_min_px_s` frame heights/s with little sideways
  drift, and some text in the window (a camera tilt has no text and rarely lasts long).

The per-sample cue is median-smoothed over `smooth_s`, and runs closer than `max_gap_s` are joined.
Then:

* **end_credits**: the last run in the tail window that ends within `end_slack_s` of the end and
  lasts at least `min_end_s` (scaled down for short clips);
* **opening_credits**: runs in the head window, chained across gaps up to `opening_max_gap_s`,
  that add up to at least `min_opening_s` of cues. If a credit-like run past the head window
  starts within `opening_max_gap_s` of the chain's end, the window cut the chain off, not the
  credits ending (dark story frames can look like text): confidence is scaled by
  `window_end_confidence` and `data.window_end` is set;
* **title_card**: in the head window, the short non-rolling text run with the biggest lettering
  (most text area per line). Next to opening credits it must also be a card: text on a dark
  ground for at least `title_dark_min` of its samples, a mean dark fraction of at least
  `title_dark_frac`, and at most `title_max_lines` lines (median). If no opening credits were
  found, a lone short text run counts too.

Edges snap to a shot boundary within `snap_s`. Confidence is the raw (unsmoothed) cue share inside
the region. Each region stores its evidence (cue shares, scroll speed, text density) in `data`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext

REGIONS_JSON = "regions/credits.json"
KINDS = ("opening_credits", "title_card", "end_credits")


class CreditRegionsConfig(StageConfig):
    head_window_s: float
    head_window_frac: float
    tail_window_s: float
    tail_window_frac: float
    text_min: float
    dark_min: float
    overlay_text_min: float
    scroll_min_px_s: float
    scroll_max_dx: float
    smooth_s: float
    max_gap_s: float
    opening_max_gap_s: float
    min_title_s: float
    max_title_s: float
    title_dark_min: float
    title_dark_frac: float
    title_max_lines: float
    min_opening_s: float
    min_end_s: float
    end_slack_s: float
    snap_s: float
    window_end_confidence: float


@dataclass
class RegionOut:
    kind: str
    start_s: float
    end_s: float
    confidence: float
    data: dict[str, Any] = field(default_factory=dict)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Inclusive index runs where mask is true."""
    if not mask.any():
        return []
    e = np.diff(mask.astype(np.int8), prepend=0, append=0)
    return list(zip(np.flatnonzero(e == 1).tolist(), (np.flatnonzero(e == -1) - 1).tolist(),
                    strict=True))  # fmt: skip


def _median_bool(mask: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or len(mask) == 0:
        return mask
    k = width | 1
    pad = k // 2
    x = np.pad(mask.astype(np.float32), pad, mode="edge")
    c = np.cumsum(np.insert(x, 0, 0.0))
    return np.asarray((c[k:] - c[:-k]) / k > 0.5)


def _rolling(x: np.ndarray, width: int, fn: str) -> np.ndarray:
    if width <= 1 or len(x) == 0:
        return x
    pad = width // 2
    xp = np.pad(x, pad, mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(xp, 2 * pad + 1)
    return np.asarray(np.median(win, axis=1) if fn == "median" else win.max(axis=1))


def _snap(t: float, bounds: np.ndarray, snap_s: float) -> float:
    if len(bounds) == 0:
        return t
    i = int(np.argmin(np.abs(bounds - t)))
    return float(bounds[i]) if abs(bounds[i] - t) <= snap_s else t


def credit_cues(
    s: dict[str, np.ndarray], sample_fps: float, cfg: CreditRegionsConfig
) -> dict[str, np.ndarray]:
    text, dark = s["text_density"], s["dark_frac"]
    lines = s["text_lines"]
    win = max(1, round(cfg.smooth_s * sample_fps))
    speed = s["scroll_dy"] * sample_fps  # frame heights per second, + = up
    steady = _rolling(speed, win, "median")
    drift = np.abs(s["scroll_dx"]) <= cfg.scroll_max_dx * np.maximum(np.abs(s["scroll_dy"]), 1e-9)
    texty = _rolling(text, win * 2, "max") >= cfg.text_min * 0.5
    text_dark = (text >= cfg.text_min) & (dark >= cfg.dark_min)
    overlay = (text >= cfg.overlay_text_min) & (lines >= 2)
    rolling = (steady >= cfg.scroll_min_px_s) & drift & texty
    raw = text_dark | overlay | rolling
    return {
        "text_dark": text_dark,
        "overlay": overlay,
        "rolling": rolling,
        "raw": raw,
        "smooth": _median_bool(raw, win),
        "speed": steady,
    }


def detect_regions(
    s: dict[str, np.ndarray],
    sample_fps: float,
    duration: float,
    shot_bounds: Sequence[float],
    cfg: CreditRegionsConfig,
) -> list[RegionOut]:
    t = s["t"]
    if len(t) == 0 or duration <= 0:
        return []
    cues = credit_cues(s, sample_fps, cfg)
    smooth = cues["smooth"]
    dt = 1.0 / sample_fps
    bounds = np.asarray(sorted(shot_bounds), dtype=np.float64)

    def evidence(a: float, b: float) -> dict[str, Any]:
        sel = (t >= a) & (t < b)
        n = max(1, int(sel.sum()))
        return {
            "samples": int(sel.sum()),
            "cue_share": round(float(cues["raw"][sel].sum()) / n, 3),
            "text_dark_share": round(float(cues["text_dark"][sel].sum()) / n, 3),
            "overlay_share": round(float(cues["overlay"][sel].sum()) / n, 3),
            "rolling_share": round(float(cues["rolling"][sel].sum()) / n, 3),
            "scroll_speed": round(float(np.median(cues["speed"][sel])) if sel.any() else 0.0, 4),
            "text_density": round(float(s["text_density"][sel].mean()) if sel.any() else 0.0, 5),
            "dark_frac": round(float(s["dark_frac"][sel].mean()) if sel.any() else 0.0, 3),
        }

    def joined(lo: float, hi: float, gap_s: float) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for a, b in _runs(smooth & (t >= lo) & (t < hi)):
            ta, tb = float(t[a]), float(t[b]) + dt
            if out and ta - out[-1][1] <= gap_s:
                out[-1] = (out[-1][0], tb)
            else:
                out.append((ta, tb))
        return out

    regions: list[RegionOut] = []

    # -- end credits --------------------------------------------------------------------------
    tail = min(cfg.tail_window_s, cfg.tail_window_frac * duration)
    min_end = min(cfg.min_end_s, 0.15 * duration)
    tail_runs = joined(duration - tail - cfg.max_gap_s, duration + dt, cfg.max_gap_s)
    for a, b in reversed(tail_runs):
        if b >= duration - cfg.end_slack_s and b - a >= min_end and a >= duration - tail:
            start = _snap(a, bounds, cfg.snap_s)
            end = duration if duration - b <= cfg.end_slack_s else b
            ev = evidence(start, end)
            regions.append(RegionOut("end_credits", round(start, 3), round(end, 3),
                                     round(0.4 + 0.6 * ev["cue_share"], 3), ev))  # fmt: skip
            break

    # -- opening credits + title card ---------------------------------------------------------
    head = min(cfg.head_window_s, cfg.head_window_frac * duration)
    head_runs = joined(0.0, head, cfg.max_gap_s)
    opening: tuple[float, float] | None = None
    chains: list[list[tuple[float, float]]] = []
    for r in head_runs:
        if chains and r[0] - chains[-1][-1][1] <= cfg.opening_max_gap_s:
            chains[-1].append(r)
        else:
            chains.append([r])
    for ch in chains:
        total = sum(b - a for a, b in ch)
        if total >= cfg.min_opening_s and len(ch) >= 2:
            opening = (ch[0][0], ch[-1][1])
            break
    if opening is not None:
        a, b = _snap(opening[0], bounds, cfg.snap_s), _snap(opening[1], bounds, cfg.snap_s)
        ev = evidence(a, b)
        conf = 0.4 + 0.6 * ev["cue_share"]
        reach = min(duration, opening[1] + cfg.opening_max_gap_s)
        if opening[1] < head <= reach and joined(head, reach + dt, cfg.max_gap_s):
            # text continues just past the window: the window, not the credits, ended the chain
            ev["window_end"] = round(head, 3)
            conf *= cfg.window_end_confidence
        regions.append(RegionOut("opening_credits", round(a, 3), round(b, 3), round(conf, 3), ev))

    best: tuple[float, float, float] | None = None  # (score, a, b)
    candidates = [(a, b) for a, b in head_runs if cfg.min_title_s <= b - a <= cfg.max_title_s]
    if opening is not None or len(candidates) >= 1:
        for a, b in candidates:
            ev = evidence(a, b)
            if ev["rolling_share"] > 0.3:
                continue
            # among several credit cards, only a card on a dark/plain ground reads as *the*
            # title: films that save the title for later (Sintel) otherwise get one at random
            sel = (t >= a) & (t < b)
            if opening is not None and (
                ev["text_dark_share"] < cfg.title_dark_min
                or ev["dark_frac"] < cfg.title_dark_frac
                or float(np.median(s["text_lines"][sel])) > cfg.title_max_lines
            ):
                continue  # textured dark story frames have many faint "lines", not a few big ones
            lines = max(1.0, float(s["text_lines"][sel].mean()))
            score = ev["text_density"] / lines  # big letters, few lines
            if best is None or score > best[0]:
                best = (score, a, b)
    if best is not None and (opening is not None or len(head_runs) <= 2):
        _, a0, b0 = best
        a, b = _snap(a0, bounds, cfg.snap_s), _snap(b0, bounds, cfg.snap_s)
        if b - a < cfg.min_title_s:  # both edges snapped to one cut: keep the unsnapped run
            a, b = a0, b0
        ev = evidence(a, b)
        conf = 0.4 + 0.6 * ev["cue_share"]
        if opening is not None:
            conf *= 0.8  # one card among several: less sure it is *the* title
        regions.append(RegionOut("title_card", round(a, 3), round(b, 3), round(conf, 3), ev))
    return sorted(regions, key=lambda r: r.start_s)


@register
class CreditRegionsStage(Stage):
    name = "credit_regions"
    version = "2"
    depends_on = ("shots",)
    resource = "cpu"
    config_model = CreditRegionsConfig
    label = "Credits regions"
    description = "Opening credits, title card and end credits (text, dark, scrolling)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        import pyarrow.parquet as pq
        from sqlalchemy import delete, insert

        from amm.db.models import Region

        cfg: CreditRegionsConfig = ctx.config
        up = ctx.upstream["shots"]
        table = pq.read_table(ctx.path(up["frame_stats"]))
        samples = {
            c: np.asarray(table.column(c).to_numpy(), dtype=np.float64) for c in table.column_names
        }
        doc = json.loads(ctx.path(up["shots_json"]).read_text())
        bounds = [float(sh["start_s"]) for sh in doc["shots"][1:]]
        duration = float(doc["shots"][-1]["end_s"]) if doc["shots"] else 0.0
        regions = detect_regions(samples, float(up["sample_fps"]), duration, bounds, cfg)

        ctx.path("regions").mkdir(parents=True, exist_ok=True)
        payload = [vars(r) for r in regions]
        with ctx.atomic(REGIONS_JSON) as tmp:
            tmp.write_text(json.dumps({"regions": payload}, indent=1))
        with ctx.db() as s:
            s.execute(
                delete(Region).where(
                    Region.movie_id == ctx.movie.id,
                    Region.source == "auto",
                    Region.kind.in_(KINDS),
                )
            )
            if regions:
                s.execute(
                    insert(Region),
                    [
                        {
                            "movie_id": ctx.movie.id,
                            "kind": r.kind,
                            "start_s": r.start_s,
                            "end_s": r.end_s,
                            "confidence": r.confidence,
                            "source": "auto",
                            "data": r.data,
                        }
                        for r in regions
                    ],
                )
        for r in regions:
            ctx.log(f"{r.kind}: {r.start_s:.1f}-{r.end_s:.1f} s (confidence {r.confidence:.2f})")
        if not regions:
            ctx.log("No credits regions found")
        return {
            "files": [REGIONS_JSON],
            "regions_json": REGIONS_JSON,
            "regions": payload,
            "metrics": {r.kind: round(r.end_s - r.start_s, 1) for r in regions},
        }
