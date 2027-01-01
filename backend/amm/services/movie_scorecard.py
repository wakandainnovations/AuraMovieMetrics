"""The movie-level scorecard (P17, PLAN.md §5.6): pure functions over a film's per-second audience
steps, scenes, songs, characters, lines and story calls. Every metric has the shape

    {"value", "unit", "band", "inputs": {...}, "rationale", "moments": [{t, scene, label}]}

so the report can explain it and every number links to a moment in the film (`t` in seconds,
`scene` the 0-based scene idx). Thresholds and weights: `taxonomy/scorecard.yaml`.

* **Arc.** Engagement (0-100) and *fortune*, the audience's induced valence (each second's
  induced family mix x the family valence priors). Fortune is smoothed, resampled and fitted
  (Pearson r) to the six Reagan et al. shapes; peaks are prominent maxima of the smoothed
  engagement.
* **Structure.** Acts (the LLM synthesis, else quarters of the story), first-act grip, sagging
  middle, second-half drop, interval hook, climax payoff.
* **People, moments, songs, craft, certification risk, memorable moments.**
* **Rating** 0-10: a weighted mean of 0-100 components minus penalties, with the verdict, what
  worked / what didn't, and segment rubric cards.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.taxonomy.scorecard import ScorecardTaxonomy

SCORECARD_VERSION = "10"
Metric = dict[str, Any]
REACTIONS = ("laugh", "whistle", "applause", "gasp", "tears", "cringe")


# --------------------------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------------------------
@dataclass
class SceneIn:
    idx: int
    start: float
    end: float
    types: dict[str, float]
    region: str | None = None
    scores: dict[str, Any] = field(default_factory=dict)
    engagement: dict[str, Any] = field(default_factory=dict)
    audience: dict[str, Any] = field(default_factory=dict)
    llm: dict[str, Any] = field(default_factory=dict)
    summary: str | None = None

    @property
    def dur(self) -> float:
        return max(0.0, self.end - self.start)

    def has(self, kinds: Any, conf: float) -> bool:
        return any(self.types.get(k, 0.0) >= conf for k in kinds)


@dataclass
class CharIn:
    id: int
    name: str
    role: str | None
    screen_s: float
    dialogue_s: float | None = None
    lead_rank: int | None = None
    first_s: float | None = None
    spans: list[tuple[float, float]] = field(default_factory=list)
    emotions: Counter[tuple[str, str]] = field(default_factory=Counter)
    intensity: float | None = None


@dataclass
class SongIn:
    idx: int
    start: float
    end: float
    title: str | None
    presentation: str | None
    overall: float | None
    virality: float | None
    speed_breaker: float | None


@dataclass
class LineIn:
    t: float
    text: str
    kinds: dict[str, float]
    language: str | None = None


@dataclass
class FilmIn:
    duration: float
    steps: dict[str, np.ndarray]  # t, engagement, risk, i_<family>, r_<reaction>
    scenes: list[SceneIn]
    valence: dict[str, float]  # family → valence prior
    type_labels: dict[str, str]
    markers: list[dict[str, Any]] = field(default_factory=list)
    characters: list[CharIn] = field(default_factory=list)
    songs: list[SongIn] = field(default_factory=list)
    lines: list[LineIn] = field(default_factory=list)
    events: list[tuple[float, str, float]] = field(default_factory=list)
    story: dict[str, Any] = field(default_factory=dict)  # movies.story (roles, key segments…)
    interval_s: float | None = None
    skip_regions: tuple[str, ...] = ("end_credits",)
    presence_bins: int = 160


# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------
def _r(x: float | None, nd: int = 1) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), nd)


def _clip(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(min(hi, max(lo, x)))


def tc(t: float) -> str:
    t = max(0, round(t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def smooth(y: np.ndarray, win: int) -> np.ndarray:
    """Centred moving average that ignores NaN, with shrinking windows at the ends."""
    win = min(int(win), len(y))  # "same" convolution returns max(len, win) samples
    if win <= 1 or len(y) == 0:
        return y.astype(float)
    ok = np.isfinite(y)
    v = np.where(ok, y, 0.0)
    k = np.ones(int(win))
    num = np.convolve(v, k, "same")
    den = np.convolve(ok.astype(float), k, "same")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / np.maximum(den, 1e-9), np.nan)


def resample(t: np.ndarray, y: np.ndarray, a: float, b: float, n: int) -> np.ndarray:
    ok = np.isfinite(y)
    if ok.sum() < 2:
        return np.full(n, np.nan)
    out: np.ndarray = np.interp(np.linspace(a, b, n), t[ok], y[ok])
    return out


def _z(y: np.ndarray) -> np.ndarray:
    sd = float(np.nanstd(y))
    return (y - float(np.nanmean(y))) / sd if sd > 1e-9 else np.zeros_like(y)


def _moment(t: float, label: str, scene: int | None) -> dict[str, Any]:
    return {"t": round(float(t), 2), "scene": scene, "label": label}


def _metric(
    value: Any,
    rationale: str,
    inputs: dict[str, Any] | None = None,
    moments: list[dict[str, Any]] | None = None,
    unit: str | None = None,
    band: str | None = None,
    **extra: Any,
) -> Metric:
    out = {
        "value": value,
        "unit": unit,
        "band": band,
        "inputs": inputs or {},
        "rationale": rationale,
        "moments": moments or [],
    }
    out.update(extra)
    return out


class Film:
    """Derived views of the inputs that most metrics share."""

    def __init__(self, f: FilmIn, tx: ScorecardTaxonomy) -> None:
        self.f, self.tx = f, tx
        self.story_scenes = [s for s in f.scenes if s.region not in f.skip_regions]
        if self.story_scenes:
            self.a = min(s.start for s in self.story_scenes)
            self.b = max(s.end for s in self.story_scenes)
        else:
            self.a, self.b = 0.0, f.duration
        self.span = max(1.0, self.b - self.a)
        t = f.steps.get("t", np.zeros(0))
        m = (t >= self.a) & (t < self.b)
        self.t = t[m]
        self.eng = np.asarray(f.steps.get("engagement", np.full(len(t), np.nan)))[m].astype(float)
        self.steps = {k: np.asarray(v)[m] for k, v in f.steps.items()}
        self.dt = float(np.median(np.diff(self.t))) if len(self.t) > 1 else 1.0
        self.median = float(np.nanmedian(self.eng)) if np.isfinite(self.eng).any() else 50.0
        self.mean = float(np.nanmean(self.eng)) if np.isfinite(self.eng).any() else None

    def win(self, seconds: float) -> int:
        return max(1, round(seconds / self.dt))

    def scene_at(self, t: float) -> int | None:
        for s in self.f.scenes:
            if s.start <= t < s.end:
                return s.idx
        return None

    def mask(self, a: float, b: float) -> np.ndarray:
        return (self.t >= a) & (self.t < b)

    def mean_in(self, a: float, b: float) -> float | None:
        m = self.mask(a, b)
        v = self.eng[m]
        return float(np.nanmean(v)) if m.any() and np.isfinite(v).any() else None

    def peak_in(self, a: float, b: float) -> tuple[float, float] | None:
        m = self.mask(a, b)
        if not m.any() or not np.isfinite(self.eng[m]).any():
            return None
        i = int(np.nanargmax(np.where(m, self.eng, -np.inf)))
        return float(self.t[i]), float(self.eng[i])

    def type_label(self, s: SceneIn) -> str:
        if not s.types:
            fam = s.audience.get("family")
            return f"{str(fam).capitalize()} scene" if fam else f"Scene {s.idx + 1}"
        k = max(s.types, key=lambda x: s.types[x])
        return self.f.type_labels.get(k, k.replace("_", " ").capitalize())

    def markers_in(self, a: float, b: float, kinds: tuple[str, ...] = REACTIONS) -> list[Any]:
        return [m for m in self.f.markers if a <= m["t"] < b and m["kind"] in kinds]

    def reaction_peak(self, a: float, b: float, kinds: tuple[str, ...]) -> tuple[float, str, float]:
        best = (0.0, "", a)
        m = self.mask(a, b)
        for k in kinds:
            col = self.steps.get(f"r_{k}")
            if col is None or not m.any():
                continue
            v = np.where(m, col, -1.0)
            i = int(np.argmax(v))
            if float(v[i]) > best[0]:
                best = (float(v[i]), k, float(self.t[i]))
        return best[0], best[1], best[2]


def _key_segments(f: FilmIn, kind: str) -> list[dict[str, Any]]:
    return [k for k in f.story.get("key_segments") or [] if k.get("kind") == kind]


# --------------------------------------------------------------------------------------------
# arc
# --------------------------------------------------------------------------------------------
def fortune_curve(fm: Film) -> np.ndarray:
    num = np.zeros(len(fm.t))
    den = np.zeros(len(fm.t))
    for fam, val in fm.f.valence.items():
        col = fm.steps.get(f"i_{fam}")
        if col is None:
            continue
        c = np.nan_to_num(np.asarray(col, float))
        num += c * val
        den += c
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0.02, num / np.maximum(den, 1e-9), np.nan)


def shape_template(points: list[tuple[float, float]], n: int) -> np.ndarray:
    xs, ys = zip(*points, strict=True)
    out: np.ndarray = np.interp(np.linspace(0, 1, n), xs, ys)
    return out


def classify_shape(curve: np.ndarray, tx: ScorecardTaxonomy) -> dict[str, Any]:
    """Pearson r of the (resampled, smoothed) fortune curve against each of the six shapes."""
    n = len(curve)
    fits: dict[str, float] = {}
    if np.isfinite(curve).sum() >= n // 2 and float(np.nanstd(curve)) > 1e-6:
        c = np.where(np.isfinite(curve), curve, np.nanmean(curve))
        for sh in tx.arc.shapes:
            tpl = shape_template(sh.points, n)
            fits[sh.id] = round(float(np.corrcoef(c, tpl)[0, 1]), 3)
    if not fits:
        return {
            "id": None,
            "label": "Unclear",
            "fit": None,
            "fits": {},
            "clear": False,
            "rationale": "not enough induced-emotion signal to trace an arc",
        }
    best = max(fits, key=lambda k: fits[k])
    sh = next(s for s in tx.arc.shapes if s.id == best)
    clear = fits[best] >= tx.arc.min_fit
    ranked = sorted(fits.items(), key=lambda kv: -kv[1])
    runner = next(s for s in tx.arc.shapes if s.id == ranked[1][0])
    return {
        "id": best,
        "label": sh.label,
        "gloss": sh.gloss,
        "fit": fits[best],
        "fits": fits,
        "clear": clear,
        "template": [round(float(x), 3) for x in _z(shape_template(sh.points, n))],
        "rationale": (
            f"the audience's fortune curve follows {sh.label.lower()} ({sh.gloss}), r = "
            f"{fits[best]:.2f}; next {runner.label.lower()} r = {ranked[1][1]:.2f}"
            + ("" if clear else f"; below the {tx.arc.min_fit:.2f} fit needed to call it")
        ),
    }


def find_peaks(fm: Film) -> list[dict[str, Any]]:
    from scipy.signal import find_peaks as sp_find_peaks

    cfg = fm.tx.peaks
    if len(fm.eng) < 5 or not np.isfinite(fm.eng).any():
        return []
    sm = smooth(fm.eng, fm.win(cfg.smooth_s))
    sm = np.where(np.isfinite(sm), sm, np.nanmin(sm))
    idx, props = sp_find_peaks(
        sm, prominence=cfg.min_prominence, distance=fm.win(cfg.min_distance_s)
    )
    order = np.argsort(-props["prominences"])[: cfg.max_peaks]
    out = []
    for j in sorted(order, key=lambda j: idx[j]):
        i = int(idx[j])
        t = float(fm.t[i])
        sc_i = fm.scene_at(t)
        sc = next((s for s in fm.f.scenes if s.idx == sc_i), None)
        # the raw maximum near the smoothed peak is the moment to jump to
        lo, hi = max(0, i - fm.win(cfg.smooth_s)), min(len(fm.eng), i + fm.win(cfg.smooth_s))
        k = lo + int(np.nanargmax(fm.eng[lo:hi]))
        # reactions in the peak's scene (or near it when it has none)
        mk = fm.markers_in(sc.start, sc.end) if sc else []
        mk = mk or fm.markers_in(t - cfg.smooth_s, t + cfg.smooth_s)
        top = max(mk, key=lambda m: m["p"]) if mk else None
        label = fm.type_label(sc) if sc else "Peak"
        why = f"engagement {fm.eng[k]:.0f}, {props['prominences'][j]:.0f} above its surroundings"
        if top:
            why += f"; {top['kind']} {top['p']:.2f}"
        out.append(
            {
                "t": round(float(fm.t[k]), 2),
                "value": round(float(fm.eng[k]), 1),
                "smoothed": round(float(sm[i]), 1),
                "prominence": round(float(props["prominences"][j]), 1),
                "scene": sc_i,
                "label": label,
                "reaction": top["kind"] if top else None,
                "summary": (sc.llm.get("summary") or sc.summary) if sc else None,
                "why": why,
            }
        )
    return out


def arc_block(fm: Film) -> dict[str, Any]:
    tx = fm.tx
    win = fm.win(tx.arc.smooth_frac * fm.span)
    fortune = smooth(fortune_curve(fm), win)
    eng_s = smooth(fm.eng, fm.win(tx.peaks.smooth_s))
    n = tx.arc.points
    shape = classify_shape(resample(fm.t, fortune, fm.a, fm.b, n), tx)
    d = tx.arc.display_points
    grid = np.linspace(fm.a, fm.b, d)
    fort_d = resample(fm.t, fortune, fm.a, fm.b, d)
    return {
        "t": [round(float(x), 1) for x in grid],
        "engagement": [_r(x) for x in resample(fm.t, fm.eng, fm.a, fm.b, d)],
        "engagement_smooth": [_r(x) for x in resample(fm.t, eng_s, fm.a, fm.b, d)],
        "fortune": [_r(x, 3) for x in fort_d],
        "fortune_z": [_r(x, 3) for x in _z(fort_d)] if np.isfinite(fort_d).any() else [],
        "shape": shape,
        "peaks": find_peaks(fm),
        "median": round(fm.median, 1),
        "mean": _r(fm.mean),
        "p90": _r(float(np.nanpercentile(fm.eng, 90))) if np.isfinite(fm.eng).any() else None,
        "story_span": [round(fm.a, 2), round(fm.b, 2)],
        "smooth_s": round(win * fm.dt, 1),
    }


# --------------------------------------------------------------------------------------------
# structure
# --------------------------------------------------------------------------------------------
ACT_LABELS = {"act_1": "Act I", "act_2a": "Act II (a)", "act_2b": "Act II (b)", "act_3": "Act III"}


def acts_block(fm: Film) -> list[dict[str, Any]]:
    """Acts from the LLM synthesis (its scene numbers are 1-based, as the LLM saw them), else the
    four quarters of the story."""
    syn = (fm.f.story.get("synthesis") or {}).get("acts") or []
    by_idx = {s.idx: s for s in fm.f.scenes}
    order = [s.idx for s in fm.f.scenes]
    out: list[dict[str, Any]] = []
    for a in syn:
        i0, i1 = int(a["start_scene"]) - 1, int(a["end_scene"]) - 1
        if i0 not in by_idx or i1 not in by_idx or i1 < i0:
            continue
        s0, s1 = by_idx[i0].start, by_idx[i1].end
        out.append(
            {
                "id": a["act"],
                "label": ACT_LABELS.get(a["act"], a["act"]),
                "start_s": s0,
                "end_s": s1,
                "scenes": [i0, i1],
                "summary": a.get("summary"),
                "source": "llm",
            }
        )
    if not out:
        q = [fm.a + fm.span * x for x in (0, 0.25, 0.5, 0.75, 1.0)]
        for k, aid in enumerate(ACT_LABELS):
            sc = [i for i in order if q[k] <= by_idx[i].start < q[k + 1]]
            out.append(
                {
                    "id": aid,
                    "label": ACT_LABELS[aid],
                    "start_s": q[k],
                    "end_s": q[k + 1],
                    "scenes": [sc[0], sc[-1]] if sc else None,
                    "summary": None,
                    "source": "quarters",
                }
            )
    for a in out:
        a["engagement_mean"] = _r(fm.mean_in(a["start_s"], a["end_s"]))
        pk = fm.peak_in(a["start_s"], a["end_s"])
        a["peak"] = (
            {"t": pk[0], "value": round(pk[1], 1), "scene": fm.scene_at(pk[0])} if pk else None
        )
    return out


def first_act_grip(fm: Film) -> Metric:
    cfg = fm.tx.first_act
    a, b = fm.a, min(fm.b, fm.a + cfg.window_s)
    v = fm.mean_in(a, b)
    if v is None:
        return _metric(None, "no engagement curve", unit="engagement")
    band = "grip" if v >= cfg.good else "slow start" if v < cfg.weak else "steady"
    pk, m = fm.peak_in(a, b), fm.mask(a, b)
    i = int(np.nanargmin(np.where(m, fm.eng, np.inf)))
    moments = [_moment(fm.t[i], f"lowest point {fm.eng[i]:.0f}", fm.scene_at(fm.t[i]))]
    if pk:
        moments.insert(0, _moment(pk[0], f"high point {pk[1]:.0f}", fm.scene_at(pk[0])))
    return _metric(
        round(v, 1),
        f"mean engagement {v:.0f} over the first {cfg.window_s / 60:.0f} min of story "
        f"(film median {fm.median:.0f}): {band}",
        {
            "window_s": [round(a, 1), round(b, 1)],
            "film_median": round(fm.median, 1),
            "good": cfg.good,
            "weak": cfg.weak,
        },
        moments,
        unit="engagement",
        band=band,
        score=_clip(v),
    )


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(mask)))
    return out


def sagging_middle(fm: Film, acts: list[dict[str, Any]]) -> Metric:
    cfg = fm.tx.sagging_middle
    a1 = next((x for x in acts if x["id"] == "act_1"), None)
    a3 = next((x for x in acts if x["id"] == "act_3"), None)
    if a1 and a3 and a1["source"] == "llm":
        lo, hi, basis = a1["end_s"], a3["start_s"], "between Act I and Act III"
    else:
        lo, hi = fm.a + cfg.span[0] * fm.span, fm.a + cfg.span[1] * fm.span
        basis = f"{cfg.span[0]:.0%}-{cfg.span[1]:.0%} of the story"
    sm = smooth(fm.eng, fm.win(cfg.smooth_s))
    thr = fm.median - cfg.below_median
    m = fm.mask(lo, hi) & (np.nan_to_num(sm, nan=fm.median) < thr)
    runs = [(fm.t[i], fm.t[j - 1] + fm.dt) for i, j in _runs(m)]
    sags = [(x, y) for x, y in runs if y - x > cfg.min_s]
    longest = max((y - x for x, y in sags), default=0.0)
    moments = [
        _moment(x, f"sag {tc(x)}-{tc(y)} ({(y - x) / 60:.1f} min)", fm.scene_at(x)) for x, y in sags
    ]
    flag = bool(sags)
    return _metric(
        round(longest / 60, 1),
        (
            f"{len(sags)} stretch{'es' if len(sags) != 1 else ''} {basis} under {thr:.0f} "
            f"(film median - {cfg.below_median:.0f}) for > {cfg.min_s / 60:.0f} min; longest "
            f"{longest / 60:.1f} min"
            if flag
            else f"no stretch {basis} stays under {thr:.0f} for {cfg.min_s / 60:.0f} min"
        ),
        {
            "window_s": [round(lo, 1), round(hi, 1)],
            "threshold": round(thr, 1),
            "min_s": cfg.min_s,
            "full_s": cfg.full_s,
            "penalty_share": round(cfg.share(longest), 3),
            "longest_lull_min": round(max((y - x for x, y in runs), default=0.0) / 60, 1),
            "sags": [[round(x, 1), round(y, 1)] for x, y in sags],
        },
        moments,
        unit="min",
        band="sagging" if flag else "holds",
        flag=flag,
    )


def break_at(
    interval_s: float | None, segments: Sequence[Mapping[str, Any]], a: float, b: float
) -> tuple[float, str]:
    """Where a story from `a` to `b` is split into halves, and why there."""
    if interval_s and a < interval_s < b:
        return float(interval_s), "interval"
    seg = [k for k in segments if k["kind"] == "interval_block"]
    if seg:
        return float(seg[0]["end_s"]), "interval"
    return a + (b - a) / 2, "midpoint"


def split_point(fm: Film) -> tuple[float, str]:
    return break_at(fm.f.interval_s, _key_segments(fm.f, "interval_block"), fm.a, fm.b)


def second_half_drop(fm: Film) -> Metric:
    cfg = fm.tx.second_half
    x, basis = split_point(fm)
    if x - fm.a < cfg.min_half_s or fm.b - x < cfg.min_half_s:
        return _metric(None, "the story is too short to compare halves", unit="points")
    before, after = fm.mean_in(fm.a, x), fm.mean_in(x, fm.b)
    if before is None or after is None:
        return _metric(None, "no engagement curve", unit="points")
    d = before - after
    flag = d >= cfg.drop_at
    sm = smooth(fm.eng, fm.win(120.0))
    m = fm.mask(x, fm.b)
    i = int(np.nanargmin(np.where(m, sm, np.inf)))
    return _metric(
        round(d, 1),
        f"mean {before:.0f} before the {basis} at {tc(x)}, {after:.0f} after: "
        + (f"drops {d:.0f}" if flag else ("rises" if d < 0 else "holds")),
        {
            "split_s": round(x, 1),
            "basis": basis,
            "before": round(before, 1),
            "after": round(after, 1),
            "drop_at": cfg.drop_at,
        },
        [
            _moment(x, basis, fm.scene_at(x)),
            _moment(
                fm.t[i], f"weakest stretch of the second half ({sm[i]:.0f})", fm.scene_at(fm.t[i])
            ),
        ],
        unit="points",
        band="drops" if flag else "holds",
        flag=flag,
    )


def halves(fm: Film, drop: Metric) -> dict[str, Metric]:
    """How well each half works: its story and emotion as judged, and how it holds the audience."""
    lo, hi = fm.tx.rating.engagement_scale
    judged = (fm.f.story.get("judgement") or {}).get("aspects") or {}
    out: dict[str, Metric] = {}
    for key, side, name in (("first_half", "before", "before"), ("second_half", "after", "after")):
        v = (drop.get("inputs") or {}).get(side)
        if v is None:
            out[key] = _metric(None, drop["rationale"], unit="score")
            continue
        basis = drop["inputs"]["basis"]
        rows = (judged.get(key) or {}).get("criteria") or []
        parts: dict[str, float | None] = {c["id"]: 10 * float(c["score"]) for c in rows}
        parts["engagement"] = _clip(100 * (v - lo) / (hi - lo))
        why = [f"{c['id'].capitalize()} {c['score']:g}/10: {c['why']}" for c in rows]
        why.append(f"Mean engagement {v:.0f} {name} the {basis} (film median {fm.median:.0f}).")
        out[key] = _metric(
            _r(_weighted(parts, fm.tx.second_half.weights)),
            " ".join(why),
            {
                "engagement": v,
                "scale": [lo, hi],
                "parts": {k: _r(x) for k, x in parts.items()},
                "weights": dict(fm.tx.second_half.weights),
            },
            unit="score",
        )
    return out


def drag_share_of(fm: Film) -> float:
    drag = (s.dur for s in fm.story_scenes if (s.scores.get("drag") or {}).get("flag"))
    return sum(drag) / fm.span


def pacing_metric(fm: Film, craft: dict[str, Any], sag: Metric) -> Metric:
    cfg, full = fm.tx.pacing, fm.tx.rating.drag_share_full
    fit = (craft["parts"].get("pacing") or {}).get("value")
    if fit is None:
        return _metric(None, "no scene scores", unit="score")
    share = drag_share_of(fm)
    lull = float(sag["inputs"]["longest_lull_min"])
    lo, hi = cfg.lull_min
    parts = {
        "fit": float(fit),
        "drag": 100 * (1 - min(1.0, share / full)),
        "lull": 100 * (1 - _clip((lull - lo) / (hi - lo), 0, 1)),
    }
    return _metric(
        round(sum(cfg.weights[k] * v for k, v in parts.items()) / sum(cfg.weights.values()), 1),
        f"scene lengths and cutting fit their type {fit:.0f}/100; {share:.0%} of the film drags; "
        f"longest lull in the middle {lull:.1f} min",
        {"parts": {k: _r(v) for k, v in parts.items()}, "weights": dict(cfg.weights)},
        sag["moments"],
        unit="score",
    )


def _rubric_in(
    fm: Film, a: float, b: float, rid: str
) -> tuple[float | None, dict[str, Any] | None]:
    """Duration-weighted rubric score of scenes in [a, b) that carry rubric `rid`; the longest
    such scene's rubric (criteria) comes along."""
    num = den = 0.0
    best: tuple[float, dict[str, Any]] | None = None
    for s in fm.f.scenes:
        if s.end <= a or s.start >= b:
            continue
        for r in s.scores.get("rubrics") or []:
            if r.get("id") == rid and r.get("value") is not None:
                num += float(r["value"]) * s.dur
                den += s.dur
                if best is None or s.dur > best[0]:
                    best = (s.dur, {**r, "scene": s.idx})
    return (num / den if den else None), (best[1] if best else None)


def _weighted(parts: Mapping[str, float | None], weights: Mapping[Any, float]) -> float | None:
    got = {k: v for k, v in parts.items() if v is not None and k in weights}
    if not got:
        return None
    w = sum(weights[k] for k in got)
    return sum(weights[k] * v for k, v in got.items()) / w


def interval_hook(fm: Film) -> Metric:
    cfg = fm.tx.interval
    x, basis = split_point(fm)
    if basis != "interval":
        return _metric(None, "no interval break found", unit="score", band="n/a")
    # the block that ends at the break (a block elsewhere is not its run-up)
    began = [
        float(k["start_s"])
        for k in _key_segments(fm.f, "interval_block")
        if float(k["start_s"]) < x <= float(k["end_s"]) + cfg.window_s
    ]
    a = max(fm.a, x - cfg.max_window_s, min([x - cfg.window_s, *began]))
    run = fm.mean_in(a, x)
    lift = None if run is None else run - fm.median
    pk = fm.peak_in(a, x)
    rub, rub_row = _rubric_in(fm, a, x, "interval_block")
    p, kind, pt = fm.reaction_peak(a, x, ("whistle", "gasp", "applause", "tears"))
    parts = {
        "lift": None if lift is None else _clip(50 + 50 * lift / cfg.lift_full),
        "peak": _clip(pk[1]) if pk else None,
        "rubric": rub,
        "reaction": 100 * p if kind else None,
    }
    v = _weighted(parts, cfg.weights)
    moments = [_moment(x, "interval", fm.scene_at(x))]
    if kind:
        moments.insert(0, _moment(pt, f"{kind} {p:.2f}", fm.scene_at(pt)))
    if pk:
        moments.insert(0, _moment(pk[0], f"interval peak {pk[1]:.0f}", fm.scene_at(pk[0])))
    return _metric(
        _r(v),
        f"interval block {tc(a)}-{tc(x)}: mean {run or 0:.0f} vs film median {fm.median:.0f}"
        + (f", peak {pk[1]:.0f}" if pk else "")
        + (f"; interval-block rubric {rub:.0f}" if rub is not None else "")
        + (f"; strongest reaction {kind} {p:.2f}" if kind else ""),
        {
            "interval_s": round(x, 1),
            "span_s": [round(a, 1), round(x, 1)],
            "runup_mean": _r(run),
            "lift": _r(lift),
            "parts": {k: _r(v2) for k, v2 in parts.items()},
            "weights": cfg.weights,
            "rubric_scene": rub_row["scene"] if rub_row else None,
        },
        moments,
        unit="score",
        score=v,
    )


def climax_span(fm: Film) -> tuple[float, float, str]:
    seg = _key_segments(fm.f, "climax")
    if seg:
        return float(seg[0]["start_s"]), float(seg[0]["end_s"]), "climax segment"
    typed = [s for s in fm.story_scenes if s.types.get("climax", 0) >= 0.4]
    if typed:
        return min(s.start for s in typed), max(s.end for s in typed), "climax-typed scenes"
    return fm.b - fm.tx.climax.fallback_share * fm.span, fm.b, "final stretch"


def judged_criteria(fm: Film, ids: Sequence[str]) -> list[dict[str, Any]]:
    """The film judgement's rows for these `aspect.criterion` ids; empty when it has not run."""
    aspects = (fm.f.story.get("judgement") or {}).get("aspects") or {}
    return [
        c
        for x in ids
        for c in (aspects.get(x.split(".")[0]) or {}).get("criteria") or []
        if c["id"] == x.split(".")[1]
    ]


def climax_payoff(fm: Film) -> Metric:
    """How strongly the climax plays, and whether it lands: the ending as judged."""
    cfg = fm.tx.climax
    a, b, basis = climax_span(fm)
    mean, pk = fm.mean_in(a, b), fm.peak_in(a, b)
    if mean is None or pk is None:
        return _metric(None, "no engagement curve", unit="score")
    lift = mean - fm.median
    rub, rub_row = _rubric_in(fm, a, b, "climax")
    p, kind, pt = fm.reaction_peak(a, b, ("whistle", "applause", "tears", "gasp"))
    parts = {
        "lift": _clip(50 + 50 * lift / cfg.lift_full),
        "peak": _clip(pk[1]),
        "rubric": rub,
        "reaction": 100 * p if kind else None,
    }
    played = _weighted(parts, cfg.weights)
    rows = judged_criteria(fm, cfg.judged)
    lands = 10 * float(np.mean([c["score"] for c in rows])) if rows else None
    share = cfg.judged_share
    v = _weighted({"played": played, "lands": lands}, {"played": 1 - share, "lands": share})
    moments = [
        _moment(a, "climax begins", fm.scene_at(a)),
        _moment(pk[0], f"climax peak {pk[1]:.0f}", fm.scene_at(pk[0])),
    ]
    if kind:
        moments.append(_moment(pt, f"{kind} {p:.2f}", fm.scene_at(pt)))
    return _metric(
        _r(v),
        f"{basis} {tc(a)}-{tc(b)}: mean {mean:.0f} ({lift:+.0f} vs median), peak {pk[1]:.0f}"
        + (f", rubric {rub:.0f}" if rub is not None else "")
        + (f", {kind} {p:.2f}" if kind else "")
        + "".join(f". {c['label']} {c['score']:g}/10: {c['why'].rstrip('.')}" for c in rows),
        {
            "span_s": [round(a, 1), round(b, 1)],
            "played": _r(played),
            "lands": _r(lands),
            "judged_share": share,
            "basis": basis,
            "mean": round(mean, 1),
            "lift": round(lift, 1),
            "parts": {k: _r(v2) for k, v2 in parts.items()},
            "weights": cfg.weights,
            "rubric_scene": rub_row["scene"] if rub_row else None,
        },
        moments,
        unit="score",
        score=v,
    )


# --------------------------------------------------------------------------------------------
# people
# --------------------------------------------------------------------------------------------
def _by_role(f: FilmIn, role: str) -> CharIn | None:
    c = [x for x in f.characters if x.role == role]
    return max(c, key=lambda x: x.screen_s) if c else None


def people_block(fm: Film) -> dict[str, Metric]:
    f, cfg = fm.f, fm.tx.balance
    hero = _by_role(f, "hero") or next(
        iter(sorted((c for c in f.characters if c.lead_rank), key=lambda c: c.lead_rank or 99)),
        None,
    )
    villain, heroine = _by_role(f, "villain"), _by_role(f, "heroine")
    out: dict[str, Metric] = {}

    def first(c: CharIn, what: str) -> list[dict[str, Any]]:
        return (
            [_moment(c.first_s, f"{c.name}: {what}", fm.scene_at(c.first_s))]
            if c.first_s is not None
            else []
        )

    if hero:
        share = hero.screen_s / fm.span
        out["lead_screen_share"] = _metric(
            round(100 * share, 1),
            f"{hero.name} is on screen {hero.screen_s / 60:.0f} min, {share:.0%} of the story",
            {"character": hero.name, "screen_s": round(hero.screen_s, 1), "role": hero.role},
            first(hero, "first appearance")
            + [
                _moment(k["start_s"], f"hero intro ({hero.name})", k.get("start_scene"))
                for k in _key_segments(f, "hero_intro")
            ],
            unit="%",
        )
    if hero and villain and hero.screen_s > 0:
        ratio = villain.screen_s / hero.screen_s
        lo, hi = cfg.villain_ratio_ideal
        score = (
            100.0 if lo <= ratio <= hi else (100 * ratio / lo if ratio < lo else 100 * hi / ratio)
        )
        band = (
            "balanced" if lo <= ratio <= hi else ("weak villain" if ratio < lo else "villain-heavy")
        )
        theme = next((t for t in f.story.get("themes") or [] if t.get("role") == "villain"), None)
        out["hero_villain_balance"] = _metric(
            round(ratio, 2),
            f"{villain.name} has {ratio:.2f}x {hero.name}'s screen time "
            f"({villain.screen_s / 60:.0f} vs {hero.screen_s / 60:.0f} min): {band}"
            + ("; the villain has a theme of their own" if theme else ""),
            {
                "hero": hero.name,
                "villain": villain.name,
                "hero_s": round(hero.screen_s, 1),
                "villain_s": round(villain.screen_s, 1),
                "ideal": [lo, hi],
                "villain_theme": bool(theme),
            },
            first(villain, "first appearance")
            + [
                _moment(k["start_s"], f"villain intro ({villain.name})", k.get("start_scene"))
                for k in _key_segments(f, "villain_intro")
            ],
            unit="ratio",
            band=band,
            score=round(score, 1),
        )
    if heroine:
        share = heroine.screen_s / fm.span
        thin = share < cfg.heroine_share_low
        out["heroine_screen_share"] = _metric(
            round(100 * share, 1),
            f"{heroine.name} is on screen {heroine.screen_s / 60:.0f} min ({share:.0%})"
            + (": a thin part" if thin else ""),
            {
                "character": heroine.name,
                "screen_s": round(heroine.screen_s, 1),
                "dialogue_s": _r(heroine.dialogue_s),
            },
            first(heroine, "first appearance"),
            unit="%",
            band="thin" if thin else "present",
        )
    return out


def character_profiles(fm: Film, bins: int = 160) -> list[dict[str, Any]]:
    """Per character: emotional range (distinct face nuances with ≥ min share) and a presence
    strip (share of each of `bins` equal slices of the film with the character on screen)."""
    out = []
    edges = np.linspace(0, fm.f.duration, bins + 1)
    width = fm.f.duration / bins if bins else 1.0
    for c in sorted(fm.f.characters, key=lambda c: -c.screen_s)[:16]:
        tot = sum(c.emotions.values())
        nuances = [
            {"family": fam, "nuance": nu, "share": round(n / tot, 3)}
            for (fam, nu), n in c.emotions.most_common()
            if tot and n / tot >= 0.03
        ]
        fams: Counter[str] = Counter()
        for (fam, _), n in c.emotions.items():
            fams[fam] += n
        ent = 0.0
        if tot:
            p = np.array([n / tot for n in fams.values()])
            ent = float(-(p * np.log(p)).sum() / math.log(max(2, len(fm.f.valence))))
        pres = np.zeros(bins)
        for a, b in c.spans:
            i0, i1 = int(a // width), min(bins - 1, int(b // width))
            for i in range(max(0, i0), i1 + 1):
                pres[i] += max(0.0, min(b, edges[i + 1]) - max(a, edges[i]))
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "role": c.role,
                "emotional_range": {
                    "nuances": len(nuances),
                    "families": len([f for f, n in fams.items() if tot and n / tot >= 0.03]),
                    "entropy": round(ent, 3),
                    "top": nuances[:6],
                    "readings": tot,
                    "intensity": _r(c.intensity),
                    "rationale": (
                        f"{len(nuances)} distinct nuances in {tot} face readings"
                        if tot
                        else "no face emotion readings"
                    ),
                },
                "presence": [round(float(min(1.0, x / width)), 2) for x in pres],
            }
        )
    return out


# --------------------------------------------------------------------------------------------
# moments, songs, craft, stats
# --------------------------------------------------------------------------------------------
def moments_block(fm: Film) -> dict[str, Metric]:
    cfg = fm.tx.moments
    whistles = [
        m
        for m in fm.f.markers
        if m["kind"] in ("whistle", "applause") and m["p"] >= cfg.whistle_min_p
    ]
    elev = [s for s in fm.story_scenes if s.has(cfg.elevation_types, cfg.elevation_min_confidence)]
    return {
        "whistle_moments": _metric(
            len(whistles),
            f"{len(whistles)} whistle / applause moments at p ≥ {cfg.whistle_min_p}",
            {"min_p": cfg.whistle_min_p},
            [_moment(m["t"], f"{m['kind']} {m['p']:.2f}", m.get("scene")) for m in whistles],
            unit="count",
        ),
        "elevation_moments": _metric(
            len(elev),
            f"{len(elev)} hero intro / elevation scenes "
            f"(confidence ≥ {cfg.elevation_min_confidence})",
            {"types": cfg.elevation_types},
            [_moment(s.start, fm.type_label(s), s.idx) for s in elev],
            unit="count",
        ),
    }


def songs_block(fm: Film) -> dict[str, Any]:
    cfg = fm.tx.songs
    rows: list[dict[str, Any]] = []
    for s in sorted(fm.f.songs, key=lambda s: s.start):
        pos = (s.start - fm.a) / fm.span
        band = next(
            (b[2] for b in cfg.placement_bands if b[0] <= pos < b[1]), cfg.placement_bands[-1][2]
        )
        rows.append(
            {
                "idx": s.idx,
                "title": s.title,
                "start_s": s.start,
                "end_s": s.end,
                "position": round(pos, 3),
                "band": band,
                "presentation": s.presentation,
                "overall": _r(s.overall),
                "virality": _r(s.virality),
                "speed_breaker": _r(s.speed_breaker, 2),
                "is_speed_breaker": (s.speed_breaker or 0) >= cfg.speed_breaker_at,
                "scene": fm.scene_at(s.start),
            }
        )
    # by length: a half-minute snippet counts for less than a full song
    sc = [(r["overall"], r["end_s"] - r["start_s"]) for r in rows if r["overall"] is not None]
    long = sum(d for _, d in sc)
    mean = sum(v * d for v, d in sc) / long if long > 0 else None
    sb = [r for r in rows if r["is_speed_breaker"]]
    return {
        "count": len(rows),
        "map": rows,
        "minutes": round(sum(r["end_s"] - r["start_s"] for r in rows) / 60, 1),
        "mean_overall": _r(mean),
        "speed_breakers": len(sb),
        "rationale": (
            f"{len(rows)} song{'s' if len(rows) != 1 else ''}"
            + (f", mean score {mean:.0f}" if mean is not None else "")
            + (f"; {len(sb)} speed-breaker{'s' if len(sb) != 1 else ''}" if sb else "")
            if rows
            else "no songs"
        ),
        "moments": [
            _moment(
                r["start_s"],
                f"song {r['idx'] + 1}" + (f" “{r['title']}”" if r["title"] else ""),
                r["scene"],
            )
            for r in rows
        ],
    }


def craft_block(fm: Film) -> dict[str, Any]:
    acc: dict[str, list[tuple[float, float, int]]] = {}
    for s in fm.story_scenes:
        for k, v in (s.scores.get("craft") or {}).items():
            if isinstance(v, dict) and v.get("value") is not None:
                acc.setdefault(k, []).append((float(v["value"]), s.dur, s.idx))
    out: dict[str, Any] = {}
    for k, rows in acc.items():
        w = sum(d for _, d, _ in rows) or 1.0
        best = max(rows, key=lambda r: r[0])
        worst = min(rows, key=lambda r: r[0])
        sc = {s.idx: s for s in fm.f.scenes}
        out[k] = _metric(
            round(sum(v * d for v, d, _ in rows) / w, 1),
            f"duration-weighted mean over {len(rows)} scenes; best S{best[2] + 1} ({best[0]:.0f}), "
            f"weakest S{worst[2] + 1} ({worst[0]:.0f})",
            {"scenes": len(rows)},
            [
                _moment(sc[best[2]].start, f"best {k} ({best[0]:.0f})", best[2]),
                _moment(sc[worst[2]].start, f"weakest {k} ({worst[0]:.0f})", worst[2]),
            ],
            unit="score",
        )
    vals = [m["value"] for m in out.values()]
    overall = round(float(np.mean(vals)), 1) if vals else None
    return {
        "overall": overall,
        "parts": out,
        "rationale": f"mean of {len(vals)} craft averages" if vals else "no craft scores",
    }


def stats_block(fm: Film) -> dict[str, Any]:
    conf = fm.tx.certification.confidence_min
    fights = [s for s in fm.story_scenes if s.has(("fight", "chase"), conf)]
    comedy = [s for s in fm.story_scenes if s.has(("comedy_track",), conf)]
    words = sum(len(ln.text.split()) for ln in fm.f.lines if fm.a <= ln.t < fm.b)
    langs = Counter(ln.language for ln in fm.f.lines if ln.language)
    tot = sum(langs.values()) or 1
    return {
        "runtime_s": round(fm.f.duration, 1),
        "story_s": round(fm.span, 1),
        "scenes": len(fm.story_scenes),
        "songs": len(fm.f.songs),
        "fights": _metric(
            len(fights),
            f"{len(fights)} fight / chase scenes",
            {},
            [_moment(s.start, fm.type_label(s), s.idx) for s in fights],
            unit="count",
        ),
        "comedy_minutes": _metric(
            round(sum(s.dur for s in comedy) / 60, 1),
            f"{len(comedy)} comedy-track scenes",
            {},
            [_moment(s.start, "comedy", s.idx) for s in comedy],
            unit="min",
        ),
        "dialogue_density": _metric(
            round(words / (fm.span / 60), 1),
            f"{words} words over {fm.span / 60:.0f} min of story",
            {"words": words, "lines": len(fm.f.lines)},
            unit="words/min",
        ),
        "languages": {k: round(v / tot, 3) for k, v in langs.most_common(6)},
    }


def variety_index(fm: Film) -> Metric:
    cfg = fm.tx.variety
    shares = {}
    for fam in fm.f.valence:
        col = fm.steps.get(f"i_{fam}")
        if col is not None:
            shares[fam] = float(np.nansum(col))
    tot = sum(shares.values())
    if tot <= 0:
        return _metric(None, "no induced emotion", unit="index")
    p = {k: v / tot for k, v in shares.items() if v / tot >= cfg.min_share}
    ps = np.array(list(p.values()))
    ps = ps / ps.sum()
    ent = float(-(ps * np.log(ps)).sum() / math.log(len(fm.f.valence))) if len(ps) > 1 else 0.0
    dom = [s.audience.get("family") for s in fm.story_scenes if s.audience.get("family")]
    sw = sum(1 for a, b in itertools.pairwise(dom) if a != b)
    rate = sw / (fm.span / 3600)
    v = 100 * (0.7 * ent + 0.3 * min(1.0, rate / cfg.switches_per_hour_full))
    top = sorted(p.items(), key=lambda kv: -kv[1])
    # each family's strongest scene, for the links
    moments = []
    for fam, _ in top[:4]:
        cands = [s for s in fm.story_scenes if s.audience.get("family") == fam]
        if cands:
            s = max(cands, key=lambda s: s.dur)
            moments.append(_moment(s.start, f"{fam} ({fm.type_label(s)})", s.idx))
    return _metric(
        round(v, 1),
        f"{len(p)} audience emotions each ≥ {cfg.min_share:.0%} of story time "
        f"(entropy {ent:.2f}); the dominant emotion changes {rate:.0f}x per hour",
        {
            "families": {k: round(x, 3) for k, x in top},
            "entropy": round(ent, 3),
            "switches_per_hour": round(rate, 1),
        },
        moments,
        unit="index",
    )


# --------------------------------------------------------------------------------------------
# certification risk, memorable moments
# --------------------------------------------------------------------------------------------
def certification(fm: Film) -> Metric:
    cfg = fm.tx.certification
    conf, mins = cfg.confidence_min, fm.span / 600  # per 10 minutes
    dims: dict[str, dict[str, Any]] = {}

    def tonal(s: SceneIn, tone: str) -> bool:
        return tone in (s.llm.get("tonality") or [])

    vio = [
        s
        for s in fm.story_scenes
        if s.has(("fight", "chase"), conf) or tonal(s, cfg.violence.tonality)
    ]
    vio_share = sum(s.dur for s in vio) / fm.span
    evs = [
        e
        for e in fm.f.events
        if e[1] in cfg.violence.events and e[2] >= 0.5 and fm.a <= e[0] < fm.b
    ]
    ev_rate = len(evs) / max(mins, 1e-9)
    v_score = 100 * (
        0.6 * min(1, vio_share / cfg.violence.fight_share_full)
        + 0.4 * min(1, ev_rate / cfg.violence.event_rate_full)
    )
    dims["violence"] = {
        "value": round(v_score, 1),
        "rationale": f"{vio_share:.0%} of the story is fights or violent scenes; "
        f"{ev_rate:.1f} impact sounds per 10 min",
        "moments": [
            _moment(s.start, fm.type_label(s), s.idx) for s in sorted(vio, key=lambda s: -s.dur)[:4]
        ],
    }
    pat = re.compile(r"\b(" + "|".join(map(re.escape, cfg.language.words)) + r")\b", re.I)
    hits = [ln for ln in fm.f.lines if pat.search(ln.text)]
    l_rate = len(hits) / max(mins, 1e-9)
    dims["language"] = {
        "value": round(100 * min(1, l_rate / cfg.language.rate_full), 1),
        "rationale": f"{len(hits)} lines with strong words ({l_rate:.1f} per 10 min, "
        "English translation)",
        "moments": [_moment(ln.t, "strong language", fm.scene_at(ln.t)) for ln in hits[:4]],
    }

    def typed(types: dict[str, float]) -> tuple[float, list[SceneIn]]:
        sec = sum(
            max((w for k, w in types.items() if s.types.get(k, 0) >= conf), default=0) * s.dur
            for s in fm.story_scenes
        )
        return sec, [s for s in fm.story_scenes if s.has(types, conf)]

    sen, sen_sc = typed(cfg.sensuality.types)
    dims["sensuality"] = {
        "value": round(100 * min(1, sen / fm.span / cfg.sensuality.share_full), 1),
        "rationale": f"{len(sen_sc)} romance / item-number scenes",
        "moments": [_moment(s.start, fm.type_label(s), s.idx) for s in sen_sc[:4]],
    }
    vul, vul_sc = typed(cfg.vulgarity.types)
    dims["vulgarity"] = {
        "value": round(100 * min(1, vul / fm.span / cfg.vulgarity.share_full), 1),
        "rationale": f"{len(vul_sc)} item-number scenes",
        "moments": [_moment(s.start, fm.type_label(s), s.idx) for s in vul_sc[:4]],
    }
    fear = sum(float(np.nansum(fm.steps.get(f"i_{k}", np.zeros(1)))) for k in ("fear", "disgust"))
    alls = sum(float(np.nansum(fm.steps.get(f"i_{k}", np.zeros(1)))) for k in fm.f.valence) or 1.0
    dark = [s for s in fm.story_scenes if tonal(s, cfg.disturbing.tonality)]
    d_share = fear / alls
    dims["disturbing"] = {
        "value": round(
            100
            * (
                0.6 * min(1, d_share / cfg.disturbing.fear_share_full)
                + 0.4 * min(1, sum(s.dur for s in dark) / fm.span / 0.5)
            ),
            1,
        ),
        "rationale": f"fear + disgust {d_share:.0%} of the audience mix; {len(dark)} dark scenes",
        "moments": [_moment(s.start, "dark", s.idx) for s in dark[:4]],
    }
    top = max(dims, key=lambda k: dims[k]["value"])
    v = dims[top]["value"]
    return _metric(
        v,
        f"indicative {cfg.band(v)}: driven by {top} ({v:.0f}); no gore or nudity detector, so "
        "this is a risk signal, not a rating",
        {"dimensions": {k: d["value"] for k, d in dims.items()}},
        dims[top]["moments"],
        unit="risk",
        band=cfg.band(v),
        dimensions=dims,
    )


def repeat_value(fm: Film, peaks: list[dict[str, Any]], whistles: int) -> Metric:
    cfg = fm.tx.repeat_value
    mem = [
        s
        for s in fm.story_scenes
        if ((s.scores.get("memorability") or {}).get("value") or 0) >= cfg.memorable_at
    ]
    quot = [ln for ln in fm.f.lines if ln.kinds.get("quotable", 0) >= cfg.quotable_min]
    vir = [s.virality for s in fm.f.songs if s.virality is not None]
    parts = {
        "memorable_scenes": 100 * min(1, len(mem) / cfg.memorable_full),
        "quotable_lines": 100 * min(1, len(quot) / cfg.quotable_full),
        "songs": float(np.mean(vir)) if vir else None,
        "peaks": 100 * min(1, len(peaks) / fm.tx.peaks.max_peaks),
        "whistles": 100 * min(1, whistles / cfg.whistles_full),
    }
    v = _weighted(parts, cfg.weights)
    mem.sort(key=lambda s: -float((s.scores.get("memorability") or {}).get("value") or 0))
    moments = [
        _moment(s.start, f"memorable ({s.scores['memorability']['value']:.0f})", s.idx)
        for s in mem[:4]
    ]
    moments += [
        _moment(ln.t, f"“{ln.text[:60]}”", fm.scene_at(ln.t))
        for ln in sorted(quot, key=lambda ln: -ln.kinds["quotable"])[:3]
    ]
    return _metric(
        _r(v),
        f"{len(mem)} memorable scenes, {len(quot)} quotable lines, {len(peaks)} peaks, "
        f"{whistles} whistle moments" + (f", song virality {parts['songs']:.0f}" if vir else ""),
        {"parts": {k: _r(x) for k, x in parts.items()}, "weights": cfg.weights},
        moments,
        unit="score",
    )


def exact_verdict(rating: Mapping[str, Any]) -> float | None:
    """The verdict of a scorecard's rating block before rounding. The outlook multiplies it, so a
    rounded one would move a film's rating by up to a tenth."""
    v = rating.get("exact", rating.get("value"))
    return None if v is None else float(v)


# --------------------------------------------------------------------------------------------
# segment rubric cards
# --------------------------------------------------------------------------------------------
SEGMENT_ORDER = (
    "opening",
    "hero_intro",
    "heroine_intro",
    "villain_intro",
    "hero_buildup",
    "interval_block",
    "pre_climax",
    "climax",
)


def segment_cards(fm: Film) -> list[dict[str, Any]]:
    f = fm.f
    segs = [k for k in f.story.get("key_segments") or [] if k.get("kind") != "song"]
    if not segs:  # no LLM story: the most confident scene of each key type stands in
        for kind in SEGMENT_ORDER:
            cands = [s for s in fm.story_scenes if s.types.get(kind, 0) >= 0.5]
            if cands:
                s = max(cands, key=lambda s: s.types[kind])
                segs.append(
                    {
                        "kind": kind,
                        "start_s": s.start,
                        "end_s": s.end,
                        "start_scene": s.idx,
                        "end_scene": s.idx,
                        "confidence": s.types[kind],
                        "why": None,
                        "source": "scene_types",
                    }
                )
    out = []
    for k in segs:
        a, b, kind = float(k["start_s"]), float(k["end_s"]), str(k["kind"])
        rub, row = _rubric_in(fm, a, b, kind)
        crit = [c for c in (row or {}).get("criteria") or [] if c.get("score") is not None]
        pk = fm.peak_in(a, b)
        aud: dict[str, float] = {}
        for s in f.scenes:
            if s.start >= a and s.end <= b and s.audience.get("family"):
                fam = str(s.audience["family"])
                aud[fam] = aud.get(fam, 0.0) + s.dur
        out.append(
            {
                "kind": kind,
                "label": f.type_labels.get(kind, kind.replace("_", " ").capitalize()),
                "start_s": a,
                "end_s": b,
                "scenes": [k.get("start_scene"), k.get("end_scene")],
                "confidence": k.get("confidence"),
                "why": k.get("why"),
                "source": k.get("source", "llm"),
                "rubric": None
                if rub is None
                else {
                    "id": row.get("id") if row else kind,
                    "value": round(rub, 1),
                    "coverage": row.get("coverage") if row else None,
                    "rationale": row.get("rationale") if row else None,
                    "strengths": [
                        c["label"]
                        for c in sorted(crit, key=lambda c: -c["score"])[:3]
                        if c["score"] >= 65
                    ],
                    "weaknesses": [
                        c["label"]
                        for c in sorted(crit, key=lambda c: c["score"])[:3]
                        if c["score"] < 45
                    ],
                    "criteria": [
                        {"label": c["label"], "score": c["score"], "why": c.get("why")}
                        for c in crit
                    ],
                    "scene": row.get("scene") if row else None,
                },
                "engagement": {
                    "mean": _r(fm.mean_in(a, b)),
                    "peak": {"t": pk[0], "value": round(pk[1], 1)} if pk else None,
                },
                "audience_family": max(aud, key=lambda x: aud[x]) if aud else None,
            }
        )
    rank = {k: i for i, k in enumerate(SEGMENT_ORDER)}
    out.sort(key=lambda c: (c["start_s"], rank.get(c["kind"], 99)))
    return out


# --------------------------------------------------------------------------------------------
# rating, verdict, findings
# --------------------------------------------------------------------------------------------
COMPONENT_LABELS = {  # (phrase, verb)
    "engagement": ("overall engagement", "is"),
    "first_act": ("the first act", "is"),
    "interval": ("the interval hook", "is"),
    "climax": ("the climax", "is"),
    "craft": ("the craft", "is"),
    "songs": ("the songs", "are"),
    "variety": ("emotional variety", "is"),
    "repeat": ("memorable moments", "are"),
    "story": ("the story", "is"),
    "direction": ("the direction", "is"),
    "supporting": ("the supporting cast", "is"),
    "emotion": ("the emotion", "is"),
}
JUDGED = ("story", "direction", "supporting", "emotion")
HALVES = ("first_half", "second_half")
# judged and compared with audiences, but not in the rating
ELEMENTS = {"visuals": "Visuals", "action": "Action", "comedy": "Comedy", "villain": "Villain"}


def judged_block(fm: Film) -> dict[str, Metric]:
    """The film judgement (services/film_judgement.py) as metrics; empty when it has not run."""
    by_idx = {s.idx: s for s in fm.f.scenes}
    out: dict[str, Metric] = {}
    for key, a in ((fm.f.story.get("judgement") or {}).get("aspects") or {}).items():
        if key in HALVES:  # part of `halves`
            continue
        rows = sorted(a["criteria"], key=lambda c: c["score"])
        moments: list[dict[str, Any]] = []
        for c in rows:
            hit = next((n - 1 for n in c["scenes"] if n - 1 in by_idx), None)
            if hit is not None:
                moments.append(_moment(by_idx[hit].start, f"{c['label']} ({c['score']:g})", hit))
        out[f"judged_{key}"] = _metric(
            a["value"],
            " ".join(f"{c['label']} {c['score']:g}/10: {c['why']}" for c in rows),
            {"criteria": a["criteria"]},
            moments,
            unit="score",
        )
    for key, why in ((fm.f.story.get("judgement") or {}).get("not_judged") or {}).items():
        out[f"judged_{key}"] = _metric(None, why, unit="score", band="n/a")
    return out


def rating_block(fm: Film, m: dict[str, Any]) -> dict[str, Any]:
    cfg = fm.tx.rating
    lo, hi = cfg.engagement_scale

    def scale(x: float | None) -> float | None:
        return None if x is None else _clip(100 * (x - lo) / (hi - lo))

    comps = {
        "engagement": scale(fm.mean),
        "first_act": scale(m["first_act_grip"]["value"]),
        "interval": m["interval_hook"].get("score"),
        "climax": m["climax_payoff"].get("score"),
        "craft": m["craft"]["overall"],
        "songs": m["songs"]["mean_overall"],
        "variety": m["variety"]["value"],
        "repeat": m["repeat_value"]["value"],
        **{k: (m.get(f"judged_{k}") or {}).get("value") for k in JUDGED},
    }
    base = _weighted(comps, cfg.weights)
    drag = [s for s in fm.story_scenes if (s.scores.get("drag") or {}).get("flag")]
    drag_share = drag_share_of(fm)
    pen = {
        "sagging_middle": round(
            cfg.penalties["sagging_middle"] * m["sagging_middle"]["inputs"]["penalty_share"], 2
        ),
        "second_half_drop": cfg.penalties["second_half_drop"]
        if m["second_half_drop"].get("flag")
        else 0.0,
        "drag_share": round(
            cfg.penalties["drag_share"] * min(1, drag_share / cfg.drag_share_full), 2
        ),
    }
    if base is None or fm.mean is None:
        why = (
            "the virtual audience (audience_model) has not run: no engagement curve to rate"
            if fm.mean is None
            else "not enough signals to rate"
        )
        return {
            "value": None,
            "rationale": why,
            "components": {},
            "verdict": None,
            "verdict_line": None,
            "penalties": {},
            "moments": [],
        }
    exact = _clip(base / 10 - sum(pen.values()), 0, 10)
    value = round(exact, 1)
    got = {k: v for k, v in comps.items() if v is not None}
    best = max(got, key=lambda k: got[k])
    worst = min(got, key=lambda k: got[k])
    vd = cfg.verdict(value)
    (bp, bv), (wp, wv) = COMPONENT_LABELS[best], COMPONENT_LABELS[worst]
    verdict = (
        f"{vd.label}: {vd.line}. {bp[0].upper() + bp[1:]} {bv} its strength ({got[best]:.0f}); "
        f"{wp} {wv} the weak spot ({got[worst]:.0f})."
    )
    parts = ", ".join(f"{k} {v:.0f}x{cfg.weights[k]:.2f}" for k, v in got.items())
    pens = [f"-{v:.1f} {k.replace('_', ' ')}" for k, v in pen.items() if v]
    return {
        "value": value,  # as shown
        "exact": round(exact, 4),  # what ratings are computed from
        "out_of": 10,
        "base": round(base / 10, 2),
        "components": {k: {"value": _r(v), "weight": cfg.weights[k]} for k, v in comps.items()},
        "penalties": pen,
        "drag_scenes": [s.idx for s in drag],
        "verdict": vd.label,
        "verdict_line": verdict,
        "rationale": f"weighted mean {base / 10:.1f} ({parts})"
        + (f"; {'; '.join(pens)}" if pens else ""),
        "moments": [_moment(s.start, f"drag: {fm.type_label(s)}", s.idx) for s in drag[:5]],
    }


def findings(fm: Film, m: dict[str, Any], rating: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    """What worked / what didn't: the model's numeric findings (with the numbers and moments),
    then the LLM synthesis's points (its scene numbers are 1-based)."""
    cfg = fm.tx.findings
    good: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []
    named = {
        "first_act_grip": ("First act", "first_act"),
        "interval_hook": ("Interval hook", "interval"),
        "climax_payoff": ("Climax payoff", "climax"),
        "variety": ("Emotional variety", "variety"),
        "repeat_value": ("Memorable moments", "repeat"),
        "judged_story": ("Story", "story"),
        "judged_direction": ("Direction", "direction"),
        "judged_supporting": ("Supporting cast", "supporting"),
        "judged_emotion": ("Emotion", "emotion"),
    }
    comps = rating.get("components") or {}
    values = {key: (comps.get(comp) or {}).get("value") for key, (_, comp) in named.items()}
    titles = {key: title for key, (title, _) in named.items()}
    for k, title in ELEMENTS.items():
        titles[f"judged_{k}"] = title
        values[f"judged_{k}"] = (m.get(f"judged_{k}") or {}).get("value")
    for key, title in titles.items():
        v = values[key]
        if v is None:
            continue
        works, short = ("work", "fall short") if key == "repeat_value" else ("works", "falls short")
        verb = works if v >= cfg.good_at else short
        row = {
            "point": f"{title} {verb} ({v:.0f}/100)",
            "why": m[key]["rationale"],
            "moments": m[key]["moments"][:3],
            "source": "model",
            "metric": key,
        }
        if v >= cfg.good_at:
            good.append(row)
        elif v <= cfg.bad_at:
            bad.append(row)
    for key, title in (
        ("sagging_middle", "The middle sags"),
        ("second_half_drop", "The second half drops"),
    ):
        if m[key].get("flag"):
            bad.append(
                {
                    "point": title,
                    "why": m[key]["rationale"],
                    "moments": m[key]["moments"][:3],
                    "source": "model",
                    "metric": key,
                }
            )
    for p in m["arc"]["peaks"][:2]:
        good.append(
            {
                "point": f"Peak: {p['label']} at {tc(p['t'])} ({p['value']:.0f})",
                "why": p["why"],
                "moments": [_moment(p["t"], p["label"], p["scene"])],
                "source": "model",
                "metric": "arc",
            }
        )
    for s in m["songs"]["map"]:
        if s["is_speed_breaker"]:
            bad.append(
                {
                    "point": f"Song {s['idx'] + 1} is a speed-breaker",
                    "why": f"speed-breaker risk {s['speed_breaker']:.2f}",
                    "moments": [_moment(s["start_s"], f"song {s['idx'] + 1}", s["scene"])],
                    "source": "model",
                    "metric": "songs",
                }
            )
    syn = fm.f.story.get("synthesis") or {}
    by_idx = {s.idx: s for s in fm.f.scenes}

    def llm(points: list[Any]) -> list[dict[str, Any]]:
        out = []
        for p in points:
            mm = [
                _moment(by_idx[n - 1].start, f"S{n}", n - 1)
                for n in p.get("scenes") or []
                if n - 1 in by_idx
            ]
            out.append(
                {"point": p.get("point"), "why": p.get("why"), "moments": mm[:4], "source": "llm"}
            )
        return out

    good = llm(syn.get("what_worked") or [])[: cfg.max_each] + good[: cfg.max_each]
    bad = llm(syn.get("what_didnt") or [])[: cfg.max_each] + bad[: cfg.max_each]
    return good, bad


# --------------------------------------------------------------------------------------------
def comparable_features(sc: dict[str, Any]) -> dict[str, float]:
    """The numeric vector comparables are matched on (each later standardised across movies)."""
    m = sc["metrics"]
    arc = sc["arc"]
    out: dict[str, float] = {}

    def put(k: str, v: Any) -> None:
        if isinstance(v, (int, float)) and math.isfinite(v):
            out[k] = float(v)

    put("engagement_mean", arc.get("mean"))
    put("engagement_p90", arc.get("p90"))
    put("first_act", m["first_act_grip"]["value"])
    put("second_half_drop", m["second_half_drop"]["value"])
    put("variety", m["variety"]["value"])
    put("craft", m["craft"]["overall"])
    put("songs_per_hour", m["songs"]["count"] / max(1e-9, sc["stats"]["story_s"] / 3600))
    put("fights_per_hour", m["stats"]["fights"]["value"] / max(1e-9, sc["stats"]["story_s"] / 3600))
    put(
        "comedy_share",
        m["stats"]["comedy_minutes"]["value"] * 60 / max(1.0, sc["stats"]["story_s"]),
    )
    put("dialogue_density", m["stats"]["dialogue_density"]["value"])
    for k, v in (arc["shape"].get("fits") or {}).items():
        put(f"arc_{k}", v)
    fz = [x for x in arc.get("fortune_z") or [] if x is not None]
    if len(fz) >= 10:
        for i, v in enumerate(np.interp(np.linspace(0, len(fz) - 1, 8), np.arange(len(fz)), fz)):
            put(f"fortune_{i}", v)
    return out


def top_emotions(fm: Film, n: int = 3) -> list[dict[str, Any]]:
    """Share of story time each induced family dominates (the Library's emotion mix)."""
    fams = [k for k in fm.f.valence if f"i_{k}" in fm.steps]
    if not fams or not len(fm.t):
        return []
    mat = np.stack([np.nan_to_num(np.asarray(fm.steps[f"i_{k}"], float)) for k in fams])
    live = mat.sum(0) > 0
    if not live.any():
        return []
    dom = Counter(fams[i] for i in np.argmax(mat[:, live], 0))
    tot = sum(dom.values())
    return [{"family": k, "share": round(v / tot, 3)} for k, v in dom.most_common(n)]


def build_scorecard(f: FilmIn, tx: ScorecardTaxonomy) -> dict[str, Any]:
    fm = Film(f, tx)
    arc = arc_block(fm)
    acts = acts_block(fm)
    stats = stats_block(fm)
    mom = moments_block(fm)
    metrics: dict[str, Any] = {
        "arc": arc,
        "first_act_grip": first_act_grip(fm),
        "sagging_middle": sagging_middle(fm, acts),
        "second_half_drop": second_half_drop(fm),
        "interval_hook": interval_hook(fm),
        "climax_payoff": climax_payoff(fm),
        "variety": variety_index(fm),
        "songs": songs_block(fm),
        "craft": craft_block(fm),
        "certification": certification(fm),
        "stats": stats,
        **judged_block(fm),
        **people_block(fm),
        **mom,
    }
    metrics |= halves(fm, metrics["second_half_drop"])
    metrics["pacing"] = pacing_metric(fm, metrics["craft"], metrics["sagging_middle"])
    metrics["repeat_value"] = repeat_value(fm, arc["peaks"], mom["whistle_moments"]["value"])
    rating = rating_block(fm, metrics)
    good, bad = findings(fm, metrics, rating)
    sc: dict[str, Any] = {
        "version": SCORECARD_VERSION,
        "taxonomy": tx.version,
        "stats": {k: stats[k] for k in ("runtime_s", "story_s", "scenes", "songs")},
        "arc": arc,
        "acts": acts,
        "metrics": {k: v for k, v in metrics.items() if k != "arc"},
        "segments": segment_cards(fm),
        "characters": character_profiles(fm, f.presence_bins),
        "rating": rating,
        "what_worked": good,
        "what_didnt": bad,
    }
    sc["metrics"]["arc"] = {
        "value": arc["shape"]["label"],
        "rationale": arc["shape"]["rationale"],
        "moments": [_moment(p["t"], p["label"], p["scene"]) for p in arc["peaks"]],
    }
    sc["verdict"] = (
        f"{rating['verdict']}: {tx.rating.verdict(rating['value']).line}"
        if rating.get("value") is not None
        else None
    )
    sc["top_emotions"] = top_emotions(fm)
    sc["features"] = comparable_features({**sc, "metrics": {**sc["metrics"], "stats": stats}})
    return sc
