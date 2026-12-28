"""Virtual Audience model, heuristic v1 (PLAN.md §6): per-second engagement with fatigue and
recovery, attention-drop risk, reaction probabilities and the induced (audience) emotion.

Pipeline, all on a 1 s grid:

1. **Features** (`FEATURES`, each 0..1): film-relative ramps (p10 → p95 of the film) for signals
   without a natural scale (arousal, music energy, loudness, motion, cut rate), absolute ramps
   for probabilities (audio events, line impact), and per-scene constants from the LLM (P13
   induced emotion, scene types) modulated by the moment's expressed intensity.
2. **Stimulus** = weighted power mean (p = 2) of the stimulus features, so one strong cue (an
   explosion, a punch line) counts more than many faint ones. Each feature's share is kept
   (`contrib`). Time past the scene type's pacing norm (`overrun`) lowers it.
3. **Dynamics:** attention follows the stimulus with a fast attack and a slow release; fatigue
   builds over long low-attention stretches and past the pacing norm, and recovers on peaks.
   `engagement = 100 · (floor + (1 - floor) · attention) · (1 - κ · fatigue)`. Fatigue resets at
   the interval. Attention-drop risk = fatigue + sustained low attention.
4. **Reactions** = sigmoid(bias + Σ w · feature) per kind (audience.yaml), markers at peaks.
5. **Induced emotion** = LLM judgment per scene + expressed emotion mapped to what an audience
   feels + reactions, weighted (audience.yaml `induced`).

Everything a scene view reports keeps its inputs and a rationale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

# --------------------------------------------------------------------------------------------
# Feature catalogue (names referenced by profiles.yaml stimulus weights and audience.yaml)
# --------------------------------------------------------------------------------------------
FEATURES: dict[str, str] = {
    # stimulus
    "arousal": "expressed arousal and intensity (film-relative)",
    "change": "how fast the expressed emotion changes",
    "star": "hero / villain / heroine / a lead on screen",
    "novelty": "a new scene, or shots unlike the last 90 s",
    "music": "music energy, singing and BGM drops",
    "dialogue": "punch, humour, quotable or weighty lines (decaying after the line)",
    "events": "crowd, cheering, applause, laughter, impacts, screams",
    "spectacle": "motion, cutting and hero framing",
    "sound": "loudness and spectral flux (film-relative)",
    "feeling": "how strongly the LLM says the audience feels the scene, at this moment",
    # reaction inputs
    "humor_line": "a humour line just landed",
    "laughter_event": "laughter heard in the mix",
    "llm_amusement": "the LLM says the audience is amused (scene)",
    "comedy_scene": "the scene is a comedy track",
    "lightness": "joy expressed on screen",
    "hero_on": "the hero is on screen",
    "hero_shot": "a hero shot (low angle, slow motion, pose)",
    "hero_theme": "the hero's BGM theme is playing",
    "bgm_drop": "a BGM drop just hit",
    "punch_line": "a punch / mass line just landed",
    "cheering_event": "cheering, whistles or a crowd heard",
    "llm_heroism": "the LLM says the audience feels heroism (scene)",
    "hero_scene": "the scene is a hero intro or build-up",
    "applause_event": "applause heard",
    "llm_triumph": "the LLM says triumph / payoff (scene)",
    "payoff_end": "the last seconds of a payoff scene",
    "loudness_jump": "a sudden rise in loudness",
    "llm_surprise": "the LLM says the audience is surprised (scene)",
    "twist_scene": "the scene is a twist / reveal",
    "scream_event": "a scream heard",
    "impact_event": "explosion, gunshot, punch, sword or glass",
    "valence_drop": "the expressed valence just fell",
    "llm_sadness": "the LLM says the audience is sad or moved (scene)",
    "crying_event": "crying heard",
    "expressed_sadness": "sadness expressed on screen",
    "sad_music": "the BGM mood is sad",
    "emotional_scene": "the scene is emotional / family sentiment",
    "weight_line": "an emotionally weighted line",
    "llm_disgust": "the LLM says the audience is disgusted (scene)",
    "failed_comedy": "a comedy scene with no laugh cue nearby",
    "exposition_line": "an exposition line is being spoken",
    # dynamics outputs (available to reactions)
    "low_attention": "1 - attention",
    "fatigue": "accumulated fatigue",
    "overrun": "time past the scene type's pacing norm",
}
STIMULUS = (
    "arousal",
    "change",
    "star",
    "novelty",
    "music",
    "dialogue",
    "events",
    "spectacle",
    "sound",
    "feeling",
)
DYNAMIC = ("low_attention", "fatigue", "overrun", "failed_comedy")

HERO_TYPES = ("hero_intro", "hero_buildup")
EMOTIONAL_TYPES = ("emotional_breakdown", "family_sentiment")
PAYOFF_TYPES = ("climax", "interval_block", "pre_interval_bang", "hero_intro", "hero_buildup")
PAYOFF_FUNCTIONS = ("payoff", "resolution", "confrontation")
IMPACT_EVENTS = ("explosion", "gunshot", "punch", "sword", "glass_break")
CHEER_EVENTS = ("cheering", "whistle", "crowd", "chant")


# --------------------------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------------------------
@dataclass
class SceneIn:
    id: int
    idx: int
    start: float
    end: float
    types: dict[str, float]  # scene type -> confidence
    llm_family: str | None = None
    llm_nuance: str | None = None
    llm_intensity: float = 0.0  # 0..100
    llm_why: str | None = None
    function: str | None = None
    region: str | None = None
    expressed_nuances: dict[str, dict[str, float]] = field(default_factory=dict)

    @property
    def top_type(self) -> str | None:
        return max(self.types, key=lambda k: self.types[k]) if self.types else None


@dataclass
class LineIn:
    start: float
    end: float
    impact: dict[str, float]  # kind -> 0..1


@dataclass
class CueIn:
    start: float
    end: float
    role: str | None
    mood: dict[str, float]
    drops: list[tuple[float, float]]  # (t, rise)


@dataclass
class Inputs:
    duration: float
    series: dict[str, dict[str, np.ndarray]]  # key -> {"t": …, column: …}
    scenes: list[SceneIn]
    lines: list[LineIn]
    cues: list[CueIn]
    roles_on: dict[str, list[tuple[float, float]]]  # hero/villain/heroine/lead -> spans
    shot_novelty: list[tuple[float, float, float]] | None = None  # (start, end, novelty 0..1)
    interval_end: float | None = None


@dataclass(frozen=True)
class Params:
    step_s: float
    stimulus_weights: dict[str, float]
    attack_s: float
    release_s: float
    floor: float
    fatigue_weight: float
    fatigue_low: float
    fatigue_high: float
    fatigue_tau_s: float
    recover_tau_s: float
    overrun_tau_s: float
    overrun_span: float
    drag_weight: float
    risk_low: float
    risk_window_s: float
    risk_fatigue_w: float
    risk_low_w: float
    drop_risk: float
    drop_min_s: float
    onset_tau_s: float
    reset_at_interval: bool
    contrast: float = 0.0


# --------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------
def ramp(x: np.ndarray | float, lo: float, hi: float) -> Any:
    return np.clip((np.asarray(x, dtype=np.float64) - lo) / max(hi - lo, 1e-9), 0.0, 1.0)


def rel(x: np.ndarray, lo_q: float = 10, hi_q: float = 95) -> np.ndarray:
    """Film-relative ramp p10 → p95 (NaN → 0)."""
    f = x[np.isfinite(x)]
    if f.size < 5:
        return np.zeros_like(x)
    lo, hi = np.percentile(f, lo_q), np.percentile(f, hi_q)
    out: np.ndarray = ramp(np.nan_to_num(x, nan=float(lo)), float(lo), float(hi))
    return out


def to_grid(t: np.ndarray, v: np.ndarray, n: int, step: float, how: str = "mean") -> np.ndarray:
    """Bucket samples onto the step grid (mean or max per bucket); empty buckets are NaN,
    then filled from neighbours so a 0.5 s or 0.25 s series covers every second."""
    out = np.full(n, np.nan)
    ok = np.isfinite(v) & np.isfinite(t)
    if not ok.any():
        return out
    idx = np.clip((t[ok] / step).astype(int), 0, n - 1)
    vals = v[ok].astype(np.float64)
    if how == "max":
        np.fmax.at(out, idx, vals)
    else:
        s = np.bincount(idx, vals, minlength=n)
        c = np.bincount(idx, minlength=n)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = np.where(c > 0, s / np.maximum(c, 1), np.nan)
    good = np.isfinite(out)
    if good.any() and not good.all():
        xs = np.arange(n)
        out = np.interp(xs, xs[good], out[good])
    return out


def smooth(x: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0 or x.size < 3:
        return x
    r = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    pad = np.pad(x, r, mode="edge")
    return np.convolve(pad, k, mode="valid")


def spans_mask(spans: list[tuple[float, float]], n: int, step: float) -> np.ndarray:
    m = np.zeros(n, dtype=bool)
    for a, b in spans:
        i0, i1 = max(0, int(a // step)), min(n, math.ceil(b / step))
        if i1 > i0:
            m[i0:i1] = True
    return m


def impulses(
    events: list[tuple[float, float, float]], n: int, step: float, tau: float
) -> np.ndarray:
    """(start, end, value): value while it lasts, then exponential decay with `tau`."""
    out = np.zeros(n)
    horizon = int(4 * tau / step) + 1
    for a, b, v in events:
        if v <= 0:
            continue
        i0, i1 = max(0, int(a // step)), min(n, math.ceil(b / step))
        if i1 > i0:
            out[i0:i1] = np.maximum(out[i0:i1], v)
        j1 = min(n, i1 + horizon)
        if j1 > i1:
            k = np.arange(j1 - i1) * step
            out[i1:j1] = np.maximum(out[i1:j1], v * np.exp(-k / tau))
    return out


def sigmoid(x: np.ndarray) -> np.ndarray:
    out: np.ndarray = 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))
    return out


def _col(
    inp: Inputs, key: str, col: str, n: int, step: float, how: str = "mean"
) -> np.ndarray | None:
    s = inp.series.get(key)
    if not s or col not in s:
        return None
    return to_grid(s["t"], s[col], n, step, how)


# --------------------------------------------------------------------------------------------
# 1. features
# --------------------------------------------------------------------------------------------
@dataclass
class Grid:
    t: np.ndarray
    step: float
    scene_of: np.ndarray  # index into inputs.scenes, -1 outside scenes

    @property
    def n(self) -> int:
        return int(self.t.size)


def make_grid(inp: Inputs, step: float) -> Grid:
    n = max(1, math.ceil(inp.duration / step))
    t = np.arange(n) * step
    scene_of = np.full(n, -1, dtype=np.int64)
    for k, sc in enumerate(inp.scenes):
        i0, i1 = max(0, int(sc.start // step)), min(n, math.ceil(sc.end / step))
        scene_of[i0:i1] = k
    return Grid(t, step, scene_of)


def _per_scene(g: Grid, values: list[float]) -> np.ndarray:
    v = np.asarray([*values, 0.0])
    return np.asarray(v[g.scene_of], dtype=np.float64)


def features(
    inp: Inputs, g: Grid, onset_tau_s: float = 25.0
) -> tuple[dict[str, np.ndarray], dict[str, str]]:
    """Every feature in FEATURES except the dynamic ones, plus `missing`: feature → why."""
    n, step = g.n, g.step
    f: dict[str, np.ndarray] = {}
    missing: dict[str, str] = {}
    zeros = np.zeros(n)

    # --- expressed emotion (P11)
    ar = _col(inp, "emotion.affect", "arousal", n, step)
    it = _col(inp, "emotion.affect", "intensity", n, step)
    va = _col(inp, "emotion.affect", "valence", n, step)
    fam_cols = inp.series.get("emotion.expressed") or {}
    fams = {k: to_grid(fam_cols["t"], v, n, step) for k, v in fam_cols.items() if k != "t"}
    local = smooth(rel(it), 2.0) if it is not None else np.full(n, 0.5)
    if ar is not None and it is not None:
        f["arousal"] = smooth(0.6 * rel(ar) + 0.4 * rel(it), 1.5)
    else:
        f["arousal"] = zeros.copy()
        missing["arousal"] = "no emotion.affect series (P11)"
    if fams:
        mat = np.nan_to_num(np.stack(list(fams.values()), 1))
        lag = int(4 / step)
        d = np.zeros(n)
        if n > lag:
            d[lag:] = np.abs(mat[lag:] - mat[:-lag]).sum(1)
        f["change"] = smooth(rel(d), 1.5)
        f["lightness"] = ramp(np.nan_to_num(fams.get("joy", zeros)), 0.08, 0.4)
        f["expressed_sadness"] = ramp(np.nan_to_num(fams.get("sadness", zeros)), 0.1, 0.45)
    else:
        for k in ("change", "lightness", "expressed_sadness"):
            f[k] = zeros.copy()
            missing[k] = "no emotion.expressed series (P11)"
    if va is not None:
        lag = int(3 / step)
        dv = np.zeros(n)
        vv = np.nan_to_num(va)
        if n > lag:
            dv[lag:] = vv[:-lag] - vv[lag:]
        f["valence_drop"] = ramp(dv, 0.15, 0.7)
    else:
        f["valence_drop"] = zeros.copy()
        missing["valence_drop"] = "no valence (P11)"

    # --- who is on screen (P09 + P13 roles)
    on = {
        r: spans_mask(inp.roles_on.get(r, []), n, step)
        for r in ("hero", "villain", "heroine", "lead")
    }
    if any(inp.roles_on.get(r) for r in on):
        f["star"] = np.maximum.reduce(
            [on["hero"] * 1.0, on["villain"] * 0.8, on["heroine"] * 0.7, on["lead"] * 0.5]
        )
    else:
        leads = _col(inp, "faces.people", "leads", n, step)
        f["star"] = np.clip(np.nan_to_num(leads), 0, 1) * 0.5 if leads is not None else zeros.copy()
        missing["star"] = "no story roles or lead tracks; using faces.people leads"
    f["hero_on"] = on["hero"].astype(np.float64)
    if not inp.roles_on.get("hero"):
        missing["hero_on"] = "no hero (P13 roles) on screen"

    # --- novelty: scene onsets + shot embeddings unlike the recent past
    onset = np.zeros(n)
    for sc in inp.scenes:
        i0 = int(sc.start // step)
        ks = np.arange(max(0, min(n - i0, int(4 * onset_tau_s / step))))
        if i0 < n and ks.size:
            onset[i0 : i0 + ks.size] = np.maximum(
                onset[i0 : i0 + ks.size], np.exp(-ks * step / onset_tau_s)
            )
    nov = np.zeros(n)
    if inp.shot_novelty:
        nov = impulses([(a, b, v) for a, b, v in inp.shot_novelty], n, step, 3.0)
    else:
        missing["novelty"] = "no shot embeddings (P05); scene onsets only"
    f["novelty"] = np.maximum(0.7 * onset, nov)

    # --- music (P06) + BGM cues/drops
    me = _col(inp, "audio.music_energy", "value", n, step)
    drops = [(t, t + 1.0, float(min(1.0, rise / 0.4))) for c in inp.cues for t, rise in c.drops]
    f["bgm_drop"] = impulses(drops, n, step, 6.0)
    sing = _col(inp, "audio.class", "singing", n, step)
    sung = 0.7 * ramp(np.nan_to_num(sing), 0.2, 0.7) if sing is not None else zeros
    if me is not None:
        f["music"] = np.maximum.reduce([smooth(rel(me), 1.0), f["bgm_drop"], sung])
    else:
        f["music"] = f["bgm_drop"].copy()
        missing["music"] = "no audio.music_energy series (P06)"
    hero_cues = [(c.start, c.end) for c in inp.cues if c.role == "hero"]
    f["hero_theme"] = spans_mask(hero_cues, n, step).astype(np.float64)
    sad = np.zeros(n)
    for c in inp.cues:
        v = float(c.mood.get("sad", 0.0)) + (0.5 if c.role == "sad" else 0.0)
        if v > 0:
            m = spans_mask([(c.start, c.end)], n, step)
            sad[m] = np.maximum(sad[m], min(1.0, v))
    f["sad_music"] = sad

    # --- dialogue impact (P13)
    def line_feature(
        kinds: tuple[str, ...], tau: float, weights: tuple[float, ...] | None = None
    ) -> np.ndarray:
        ws = weights or tuple(1.0 for _ in kinds)
        ev = [
            (
                ln.start,
                ln.end,
                max(w * ln.impact.get(k, 0.0) for k, w in zip(kinds, ws, strict=True)),
            )
            for ln in inp.lines
        ]
        return impulses(ev, n, step, tau)

    f["humor_line"] = line_feature(("humor",), 4.0)
    f["punch_line"] = line_feature(("punch", "quotable"), 6.0, (1.0, 0.6))
    f["weight_line"] = line_feature(("emotional_weight",), 8.0)
    ex = [(ln.start, ln.end, ln.impact.get("exposition", 0.0)) for ln in inp.lines]
    f["exposition_line"] = impulses(ex, n, step, 0.5)
    f["dialogue"] = np.maximum.reduce(
        [f["humor_line"], f["punch_line"], 0.8 * f["weight_line"], line_feature(("threat",), 6.0)]
    )
    if not any(ln.impact for ln in inp.lines):
        missing["dialogue"] = "no line impact (P13 scene understanding)"

    # --- audio events (P06)
    ev_cols = inp.series.get("audio.events") or {}

    def ev(*names: str) -> np.ndarray:
        cols = [to_grid(ev_cols["t"], ev_cols[c], n, step, "max") for c in names if c in ev_cols]
        if not cols:
            return np.zeros(n)
        out: np.ndarray = ramp(np.nan_to_num(np.maximum.reduce(cols)), 0.05, 0.35)
        return out

    f["laughter_event"] = ev("laughter")
    f["cheering_event"] = np.maximum(ev("cheering", "whistle"), 0.6 * ev("crowd", "chant"))
    f["applause_event"] = ev("applause")
    f["scream_event"] = ev("scream")
    f["crying_event"] = ev("crying")
    f["impact_event"] = ev(*IMPACT_EVENTS)
    f["events"] = np.maximum.reduce(
        [
            f["cheering_event"],
            f["applause_event"],
            f["laughter_event"],
            f["impact_event"],
            f["scream_event"],
        ]
    )
    if not ev_cols:
        missing["events"] = "no audio.events series (P06)"

    # --- visual (P12)
    mo = _col(inp, "visual.motion", "energy", n, step)
    cr = _col(inp, "visual.cut_rate", "cuts_per_min", n, step)
    hs = _col(inp, "visual.aesthetic", "hero", n, step)
    f["hero_shot"] = ramp(np.nan_to_num(hs), 0.2, 0.6) if hs is not None else zeros.copy()
    parts, wsum = zeros.copy(), 0.0
    for x, w in ((mo, 0.4), (cr, 0.3)):
        if x is not None:
            parts += w * rel(x)
            wsum += w
    parts += 0.3 * f["hero_shot"]
    wsum += 0.3
    f["spectacle"] = parts / wsum
    if mo is None and cr is None:
        missing["spectacle"] = "no visual.motion / visual.cut_rate series (P12)"

    # --- sound (P06)
    lo = _col(inp, "audio.loudness", "short_term", n, step)
    lo_max = _col(inp, "audio.loudness", "short_term", n, step, "max")
    fl = _col(inp, "audio.flux", "value", n, step)
    if lo is not None:
        f["sound"] = 0.6 * rel(lo) + (0.4 * rel(fl) if fl is not None else 0.4 * rel(lo))
        base = np.convolve(
            np.pad(np.nan_to_num(lo), (3, 0), mode="edge"), np.ones(3) / 3, mode="valid"
        )[:n]
        f["loudness_jump"] = ramp(
            np.nan_to_num(lo_max if lo_max is not None else lo) - base, 3.0, 10.0
        )
    else:
        f["sound"] = zeros.copy()
        f["loudness_jump"] = zeros.copy()
        missing["sound"] = "no audio.loudness series (P06)"

    # --- per-scene constants from the LLM and scene types (P13)
    def scene_llm(fn: Any) -> np.ndarray:
        return _per_scene(g, [float(fn(sc)) for sc in inp.scenes]) * (0.4 + 0.6 * local)

    def fam_is(*names: str, nuances: tuple[str, ...] = (), half: tuple[str, ...] = ()) -> Any:
        def fn(sc: SceneIn) -> float:
            x = sc.llm_intensity / 100.0
            if sc.llm_nuance in nuances:
                return x
            if sc.llm_family in names:
                return x if not nuances else 0.7 * x
            if sc.llm_family in half:
                return 0.4 * x
            return 0.0

        return fn

    f["llm_amusement"] = scene_llm(fam_is("joy", nuances=("amusement", "playfulness", "delight")))
    f["llm_heroism"] = scene_llm(fam_is("heroism"))
    f["llm_triumph"] = scene_llm(
        fam_is("heroism", nuances=("triumph", "adulation", "goosebumps"), half=("joy",))
    )
    f["llm_surprise"] = scene_llm(fam_is("surprise", half=("fear",)))
    f["llm_sadness"] = scene_llm(fam_is("sadness", half=("love", "devotion")))
    f["llm_disgust"] = scene_llm(fam_is("disgust"))
    f["feeling"] = np.maximum(
        scene_llm(lambda sc: sc.llm_intensity / 100.0), 0.6 * f["weight_line"]
    )
    if not any(sc.llm_family for sc in inp.scenes):
        for k in (
            "llm_amusement",
            "llm_heroism",
            "llm_triumph",
            "llm_surprise",
            "llm_sadness",
            "llm_disgust",
            "feeling",
        ):
            missing[k] = "no LLM scene understanding (P13)"

    def typ(*names: str) -> np.ndarray:
        return _per_scene(
            g, [max((sc.types.get(x, 0.0) for x in names), default=0.0) for sc in inp.scenes]
        )

    f["comedy_scene"] = typ("comedy_track")
    f["hero_scene"] = typ(*HERO_TYPES)
    f["twist_scene"] = typ("twist_reveal")
    f["emotional_scene"] = typ(*EMOTIONAL_TYPES)
    pay = np.zeros(n)
    for sc in inp.scenes:
        w = max(
            [sc.types.get(x, 0.0) for x in PAYOFF_TYPES]
            + [0.7 if sc.function in PAYOFF_FUNCTIONS else 0.0]
        )
        if w <= 0:
            continue
        i1 = min(n, math.ceil(sc.end / step))
        i0 = max(int(sc.start // step), i1 - int(20 / step))
        if i1 > i0:
            pay[i0:i1] = np.maximum(pay[i0:i1], w * np.linspace(0.3, 1.0, i1 - i0))
    f["payoff_end"] = pay
    return f, missing


# --------------------------------------------------------------------------------------------
# 2-3. stimulus and dynamics
# --------------------------------------------------------------------------------------------
@dataclass
class Dynamics:
    stimulus: np.ndarray
    attention: np.ndarray
    fatigue: np.ndarray
    engagement: np.ndarray
    risk: np.ndarray
    overrun: np.ndarray
    contrib: dict[str, np.ndarray]  # feature -> share of the stimulus (0..1)
    drops: list[dict[str, Any]]  # sustained attention-drop windows ("phone-check moments")


def overrun_series(inp: Inputs, g: Grid, norms: Any, p: Params) -> np.ndarray:
    """0..1 per second: how far past its type's pacing norm (upper end) the scene has run."""
    out = np.zeros(g.n)
    for sc in inp.scenes:
        _, nm = norms(sc.top_type)
        hi = float(nm.duration_s[1])
        i0 = max(0, int(sc.start // g.step))
        i1 = min(g.n, math.ceil(sc.end / g.step))
        if i1 <= i0:
            continue
        el = g.t[i0:i1] - sc.start
        out[i0:i1] = ramp(el - hi, 0.0, hi * p.overrun_span)
    return out


def dynamics(
    f: dict[str, np.ndarray], overrun: np.ndarray, g: Grid, p: Params, interval_end: float | None
) -> Dynamics:
    n, dt = g.n, g.step
    ws = {k: w for k, w in p.stimulus_weights.items() if w > 0 and k in f}
    wsum = sum(ws.values()) or 1.0
    sq = {k: w * f[k] ** 2 for k, w in ws.items()}
    tot = np.sum(list(sq.values()), axis=0) if sq else np.zeros(n)
    stim = np.sqrt(tot / wsum)
    if p.contrast > 0:  # blend in the film-relative stimulus: every film gets its peaks and dips
        stim = (1 - p.contrast) * stim + p.contrast * rel(smooth(stim, 2.0), 5, 98)
    with np.errstate(invalid="ignore", divide="ignore"):
        contrib = {k: np.where(tot > 0, v / tot, 0.0) for k, v in sq.items()}
    stim = np.clip(stim * (1.0 - p.drag_weight * overrun), 0.0, 1.0)

    a_up = 1 - math.exp(-dt / p.attack_s)
    a_dn = 1 - math.exp(-dt / p.release_s)
    att = np.zeros(n)
    fat = np.zeros(n)
    a = float(stim[0]) if n else 0.0
    fa = 0.0
    reset_i = int(interval_end // dt) if (p.reset_at_interval and interval_end) else -1
    for i in range(n):
        s = stim[i]
        a += (a_up if s > a else a_dn) * (s - a)
        if a < p.fatigue_low:
            fa += dt / p.fatigue_tau_s * (p.fatigue_low - a) / p.fatigue_low * (1 - fa)
        if overrun[i] > 0:
            fa += dt / p.overrun_tau_s * overrun[i] * (1 - fa)
        if s > p.fatigue_high:
            fa -= dt / p.recover_tau_s * (s - p.fatigue_high) / (1 - p.fatigue_high) * fa
        if i == reset_i:
            fa = 0.0
        fa = min(1.0, max(0.0, fa))
        att[i], fat[i] = a, fa
    eng = 100.0 * (p.floor + (1 - p.floor) * att) * (1 - p.fatigue_weight * fat)

    win = max(1, int(p.risk_window_s / dt))
    low = (att < p.risk_low).astype(np.float64)
    c = np.cumsum(np.r_[0.0, low])
    lo_share = (c[win:] - c[:-win]) / win if n >= win else np.full(n, low.mean())
    lo_share = np.r_[np.full(n - lo_share.size, lo_share[0] if lo_share.size else 0.0), lo_share]
    risk = np.clip(p.risk_fatigue_w * fat + p.risk_low_w * lo_share * (1 - att), 0.0, 1.0)

    drops: list[dict[str, Any]] = []
    on = risk >= p.drop_risk
    i = 0
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            if (j - i) * dt >= p.drop_min_s:
                k = i + int(np.argmax(risk[i:j]))
                drops.append(
                    {
                        "start_s": round(float(g.t[i]), 1),
                        "end_s": round(float(g.t[j - 1] + dt), 1),
                        "peak_s": round(float(g.t[k]), 1),
                        "risk": round(float(risk[k]), 3),
                    }
                )
            i = j
        else:
            i += 1
    return Dynamics(stim, att, fat, eng, risk, overrun, contrib, drops)


# --------------------------------------------------------------------------------------------
# 4. reactions
# --------------------------------------------------------------------------------------------
def reactions(f: dict[str, np.ndarray], tax: Any) -> dict[str, np.ndarray]:
    out = {}
    for name, r in tax.reactions.items():
        x = np.full(next(iter(f.values())).shape, r.bias)
        for k, w in r.weights.items():
            x = x + w * f[k]
        out[name] = sigmoid(x)
    return out


def reaction_markers(
    rx: dict[str, np.ndarray], f: dict[str, np.ndarray], g: Grid, tax: Any, inp: Inputs
) -> list[dict[str, Any]]:
    """Local peaks ≥ marker_p, one per min_gap_s, each with its top contributing features."""
    out: list[dict[str, Any]] = []
    for name, p in rx.items():
        r = tax.reactions[name]
        gap = max(1, int(r.min_gap_s / g.step))
        order = np.argsort(-p)
        taken = np.zeros(p.size, dtype=bool)
        for i in order:
            if p[i] < r.marker_p:
                break
            lo, hi = max(0, i - gap), min(p.size, i + gap + 1)
            if taken[lo:hi].any():
                continue
            taken[i] = True
            parts = sorted(((w * float(f[k][i]), k) for k, w in r.weights.items()), reverse=True)
            why = [FEATURES[k] for v, k in parts[:3] if v > 0.05]
            k = int(g.scene_of[i])
            out.append(
                {
                    "t": round(float(g.t[i]), 1),
                    "kind": name,
                    "p": round(float(p[i]), 3),
                    "scene": inp.scenes[k].idx if k >= 0 else None,
                    "inputs": {k2: round(float(f[k2][i]), 3) for _, k2 in parts[:4]},
                    "why": "; ".join(why),
                }
            )
    out.sort(key=lambda m: m["t"])
    return out


# --------------------------------------------------------------------------------------------
# 5. induced emotion
# --------------------------------------------------------------------------------------------
@dataclass
class Induced:
    families: list[str]
    mat: np.ndarray  # (n, families)
    parts: dict[str, np.ndarray]  # llm / signals / reactions, each (n, families)


def induced(
    inp: Inputs,
    g: Grid,
    f: dict[str, np.ndarray],
    rx: dict[str, np.ndarray],
    families: list[str],
    tax: Any,
) -> Induced:
    n = g.n
    fi = {k: i for i, k in enumerate(families)}
    cfg = tax.induced
    local = 0.4 + 0.6 * np.clip(f["arousal"], 0, 1)

    llm = np.zeros((n, len(families)))
    for k, sc in enumerate(inp.scenes):
        if sc.llm_family in fi and sc.llm_intensity > 0:
            m = g.scene_of == k
            llm[m, fi[sc.llm_family]] = sc.llm_intensity / 100.0 * local[m]
    has_llm = bool(llm.any())

    sig = np.zeros((n, len(families)))
    fam_cols = inp.series.get("emotion.expressed") or {}
    it = _col(inp, "emotion.affect", "intensity", n, g.step)
    scale = np.clip(np.nan_to_num(it) / 100.0, 0, 1) if it is not None else np.ones(n)
    villain = spans_mask(inp.roles_on.get("villain", []), n, g.step)
    for src, col in fam_cols.items():
        if src == "t" or src not in cfg.expressed_to_induced:
            continue
        v = np.nan_to_num(to_grid(fam_cols["t"], col, n, g.step)) * scale
        spread = cfg.expressed_to_induced[src]
        alt = cfg.villain_on_screen.get(src)
        for fam, w in spread.items():
            if fam in fi:
                sig[:, fi[fam]] += v * w * (~villain if alt else 1)
        if alt:
            for fam, w in alt.items():
                if fam in fi:
                    sig[:, fi[fam]] += v * w * villain
    has_sig = bool(sig.any())

    rea = np.zeros((n, len(families)))
    for name, spread in cfg.reactions_to_induced.items():
        for fam, w in spread.items():
            if fam in fi:
                rea[:, fi[fam]] += rx[name] * w

    w = cfg.weights
    parts = {"llm": llm, "signals": sig, "reactions": rea}
    used = {
        k: w[k] for k, ok in (("llm", has_llm), ("signals", has_sig), ("reactions", True)) if ok
    }
    tot = sum(used.values()) or 1.0
    mat = sum(parts[k] * v for k, v in used.items()) / tot
    return Induced(families, np.clip(mat, 0, 1), parts)


# --------------------------------------------------------------------------------------------
# scene views (engagement + audience emotion) with inputs and rationale
# --------------------------------------------------------------------------------------------
def _tc(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 60)}:{int(t % 60):02d}"


def scene_engagement(
    k: int,
    sc: SceneIn,
    g: Grid,
    d: Dynamics,
    rx: dict[str, np.ndarray],
    markers: list[dict[str, Any]],
    norms: Any,
    film_median: float,
) -> dict[str, Any]:
    m = g.scene_of == k
    if not m.any():
        return {}
    e, t = d.engagement[m], g.t[m]
    dur = max(sc.end - sc.start, g.step)
    tail = e[-max(1, min(e.size, int(30 / g.step))) :]
    head = e[: max(1, min(e.size, int(60 / g.step)))]
    slope = float(np.polyfit(t / 60.0, e, 1)[0]) if e.size >= 3 else 0.0
    i_pk, i_dp = int(np.argmax(e)), int(np.argmin(e))
    contrib = {k2: round(float(v[m].mean()), 3) for k2, v in d.contrib.items()}
    top = sorted(contrib.items(), key=lambda kv: -kv[1])[:3]
    mk = [x for x in markers if sc.start <= x["t"] < sc.end]
    rx_view = {}
    for name, p in rx.items():
        pm = p[m]
        j = int(np.argmax(pm))
        cnt = sum(1 for x in mk if x["kind"] == name)
        rx_view[name] = {
            "max": round(float(pm[j]), 3),
            "t": round(float(t[j]), 1),
            "markers": cnt,
            "per_min": round(cnt / (dur / 60.0), 2),
        }
    tname, nm = norms(sc.top_type)
    over_s = max(0.0, dur - float(nm.duration_s[1]))
    risk = d.risk[m]
    mean = float(e.mean())
    parts = [
        f"mean {mean:.0f} (film median {film_median:.0f})",
        f"peak {float(e[i_pk]):.0f} at {_tc(float(t[i_pk]))}",
        f"low {float(e[i_dp]):.0f} at {_tc(float(t[i_dp]))}",
        f"trend {slope:+.1f}/min",
    ]
    if top:
        parts.append("driven by " + ", ".join(f"{k2} {v:.0%}" for k2, v in top))
    if over_s > 0:
        parts.append(
            f"{over_s:.0f} s past the {tname.replace('_', ' ')} norm (≤ {nm.duration_s[1]:.0f} s)"
        )
    return {
        "mean": round(mean, 1),
        "median": round(float(np.median(e)), 1),
        "min": round(float(e[i_dp]), 1),
        "max": round(float(e[i_pk]), 1),
        "p10": round(float(np.percentile(e, 10)), 1),
        "p90": round(float(np.percentile(e, 90)), 1),
        "start": round(float(head.mean()), 1),
        "end": round(float(tail.mean()), 1),
        "end_lift": round(float(tail.mean()) - mean, 1),
        "slope_per_min": round(slope, 2),
        "peak": {"t": round(float(t[i_pk]), 1), "value": round(float(e[i_pk]), 1)},
        "dip": {"t": round(float(t[i_dp]), 1), "value": round(float(e[i_dp]), 1)},
        "drop_risk": round(float(risk.mean()), 3),
        "drop_risk_share": round(float((risk >= 0.5).mean()), 3),
        "fatigue": round(float(d.fatigue[m].mean()), 3),
        "overrun_s": round(over_s, 1),
        "norm": {"type": tname, "duration_s": list(nm.duration_s), "cut_rate": list(nm.cut_rate)},
        "contrib": contrib,
        "reactions": rx_view,
        "film_median": round(film_median, 1),
        "rationale": "; ".join(parts),
    }


def scene_audience(
    k: int, sc: SceneIn, g: Grid, ind: Induced, d: Dynamics, rx: dict[str, np.ndarray]
) -> dict[str, Any]:
    m = g.scene_of == k
    if not m.any():
        return {}
    w = d.engagement[m] / 100.0 + 0.2
    mean = (ind.mat[m] * w[:, None]).sum(0) / w.sum()
    tot = float(mean.sum())
    if tot <= 1e-6:
        return {}
    shares = mean / tot
    j = int(np.argmax(shares))
    fam = ind.families[j]
    intensity = round(100.0 * min(1.0, float(ind.mat[m].sum(1).mean())), 1)
    src: dict[str, dict[str, Any]] = {}
    for name, part in ind.parts.items():
        pm = part[m].mean(0)
        if pm.sum() > 1e-6:
            src[name] = {
                "family": ind.families[int(np.argmax(pm))],
                "families": {
                    ind.families[i]: round(float(v / pm.sum()), 3)
                    for i, v in enumerate(pm)
                    if v / pm.sum() >= 0.02
                },
            }
    agrees = sc.llm_family == fam
    nuance = sc.llm_nuance if agrees else None
    if nuance is None:
        nu = sc.expressed_nuances.get(fam) or {}
        nuance = max(nu, key=lambda x: nu[x]) if nu else None
    if sc.llm_family:
        src["llm"] = {
            **src.get("llm", {}),
            "family": sc.llm_family,
            "nuance": sc.llm_nuance,
            "intensity": sc.llm_intensity,
            "why": sc.llm_why,
            "agrees": agrees,
        }
    top_rx = max(rx, key=lambda r: float(rx[r][m].max()))
    bits = [f"audience feels {fam} ({shares[j]:.0%} of the mix, intensity {intensity:.0f})"]
    if sc.llm_family:
        bits.append(
            f"LLM: {sc.llm_family}/{sc.llm_nuance} {sc.llm_intensity:.0f}"
            + ("" if agrees else " (signals disagree)")
        )
    if "signals" in src:
        bits.append(f"on-screen signals point to {src['signals']['family']}")
    bits.append(f"strongest reaction {top_rx} {float(rx[top_rx][m].max()):.2f}")
    return {
        "dominant": fam,
        "family": fam,
        "nuance": nuance,
        "intensity": intensity,
        "families": {
            ind.families[i]: round(float(v), 3) for i, v in enumerate(shares) if v >= 0.01
        },
        "sources": src,
        "rationale": "; ".join(bits),
    }


# --------------------------------------------------------------------------------------------
# the whole model on one set of inputs (a film, or one scene on its own: P27)
# --------------------------------------------------------------------------------------------
@dataclass
class Simulation:
    features: dict[str, np.ndarray]
    missing: dict[str, str]
    dynamics: Dynamics
    reactions: dict[str, np.ndarray]
    markers: list[dict[str, Any]]
    induced: Induced


def simulate(inp: Inputs, g: Grid, p: Params, tax: Any, families: list[str]) -> Simulation:
    f, missing = features(inp, g, p.onset_tau_s)
    over = overrun_series(inp, g, tax.norm, p)
    d = dynamics(f, over, g, p, inp.interval_end)
    f["low_attention"] = 1.0 - d.attention
    f["fatigue"] = d.fatigue
    f["overrun"] = over
    f["failed_comedy"] = f["comedy_scene"] * (1 - np.maximum(f["humor_line"], f["laughter_event"]))
    rx = reactions(f, tax)
    markers = reaction_markers(rx, f, g, tax, inp)
    return Simulation(f, missing, d, rx, markers, induced(inp, g, f, rx, families, tax))


def shot_novelty(
    emb: np.ndarray, spans: list[tuple[float, float]], window_s: float
) -> list[tuple[float, float, float]]:
    """(start, end, novelty): each shot's cosine distance to the mean of the shots of the last
    `window_s`, ramped over the given shots (p50 → p98)."""
    e = emb.astype(np.float64)
    e = e / np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    starts = np.asarray([a for a, _ in spans])
    dist = np.zeros(len(spans))
    j0 = 0
    for i, (a, _) in enumerate(spans):
        while starts[j0] < a - window_s:
            j0 += 1
        if j0 >= i:
            continue
        m = e[j0:i].mean(0)
        m /= max(float(np.linalg.norm(m)), 1e-9)
        dist[i] = 1.0 - float(e[i] @ m)
    nov = rel(dist, 50, 98)
    return [(a, b, float(v)) for (a, b), v in zip(spans, nov, strict=True) if v > 0]
