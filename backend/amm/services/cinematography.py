"""Cinematography labels from measurements (P12). Pure functions; thresholds come in as config.

Every label is returned with the inputs it was decided from and a short rationale (CLAUDE.md:
"every score stores its inputs and a short rationale").
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

SCALES = ("ecu", "cu", "mcu", "ms", "fs", "ws", "ews")
SCALE_LABELS = {
    "ecu": "Extreme close-up",
    "cu": "Close-up",
    "mcu": "Medium close-up",
    "ms": "Medium shot",
    "fs": "Full shot",
    "ws": "Wide shot",
    "ews": "Extreme wide",
}
ANGLE_LABELS = {
    "low": "Low angle",
    "eye": "Eye level",
    "high": "High angle",
    "overhead": "Overhead",
    "dutch": "Dutch angle",
}
MOTION_LABELS = {
    "static": "Static",
    "pan": "Pan",
    "tilt": "Tilt",
    "zoom_in": "Zoom / push in",
    "zoom_out": "Zoom / pull out",
    "handheld": "Handheld",
    "drone": "Drone / aerial",
    "tracking": "Tracking / moving",
    "unknown": "Unknown",
}


def _r(x: float | None, n: int = 4) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), n)


def ramp(x: float, lo: float, hi: float) -> float:
    if hi == lo:
        return float(x >= hi)
    return float(np.clip((x - lo) / (hi - lo), 0.0, 1.0))


# --------------------------------------------------------------------------------------------
# shot scale
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ScaleParams:
    face_bins: tuple[float, float, float, float, float]  # face height ≥ → ecu, cu, mcu, ms, fs
    face_weight: float  # weight of the face evidence vs SigLIP when faces are seen
    min_face_share: float  # faces in at least this share of the shot's samples


def face_scale_vector(face_h: float, bins: Sequence[float]) -> np.ndarray:
    """A soft one-hot over SCALES from the main face's height (fraction of frame height)."""
    v = np.zeros(len(SCALES))
    k = next((i for i, b in enumerate(bins) if face_h >= b), len(bins))  # 5 = smaller than fs
    if k >= len(bins):  # a small face: full shot or wider; SigLIP decides between ws / ews
        v[SCALES.index("fs")] = 0.3
        v[SCALES.index("ws")] = 0.5
        v[SCALES.index("ews")] = 0.2
        return v
    v[k] = 0.7
    if k > 0:
        v[k - 1] += 0.15
    v[min(k + 1, len(SCALES) - 1)] += 0.15
    return np.asarray(v / v.sum())


def shot_scale(
    siglip: Mapping[str, float] | None, face_h: float | None, face_share: float, p: ScaleParams
) -> dict[str, Any]:
    sig = np.array([float((siglip or {}).get(s, 0.0)) for s in SCALES])
    has_sig = sig.sum() > 0
    if has_sig:
        sig = sig / sig.sum()
    use_face = face_h is not None and face_share >= p.min_face_share
    if use_face:
        fv = face_scale_vector(float(face_h or 0.0), p.face_bins)
        v = p.face_weight * fv + (1 - p.face_weight) * sig if has_sig else fv
        why = f"main face {face_h:.0%} of frame height in {face_share:.0%} of samples"
    elif has_sig:
        v = sig
        why = "no clear face; SigLIP shot-scale prompts"
    else:
        return {"label": None, "confidence": 0.0, "rationale": "no faces and no tags"}
    k = int(np.argmax(v))
    if has_sig:
        why += f" + SigLIP {SCALES[int(np.argmax(sig))]} {sig.max():.0%}"
    return {
        "label": SCALES[k],
        "confidence": _r(float(v[k]), 3),
        "scores": {s: _r(float(x), 3) for s, x in zip(SCALES, v, strict=True)},
        "face_h": _r(face_h, 3),
        "face_share": _r(face_share, 3),
        "rationale": why,
    }


# --------------------------------------------------------------------------------------------
# camera motion
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CameraParams:
    static_max: float  # camera speed below this (widths / s) is static
    move_min: float  # a pan / tilt is at least this fast
    zoom_min: float  # |zoom| per s for a zoom / push
    handheld_jitter: float  # std of frame-to-frame camera speed changes (widths / s)
    drone_aerial_min: float  # aerial tag score (SigLIP p) for a drone shot
    min_pairs: int  # fewer flow pairs → unknown


def camera_motion(
    pairs: np.ndarray, aerial_p: float, scale: str | None, p: CameraParams
) -> dict[str, Any]:
    """pairs: [n, 6] rows of (mag, tx, ty, zoom, rot, resid) within one shot."""
    n = len(pairs)
    if n < p.min_pairs:
        return {"label": "unknown", "confidence": 0.0, "rationale": f"{n} flow pairs"}
    tx, ty, zm = pairs[:, 1], pairs[:, 2], pairs[:, 3]
    mtx, mty, mz = float(np.median(tx)), float(np.median(ty)), float(np.median(zm))
    speed = math.hypot(mtx, mty)
    jitter = float(np.hypot(np.diff(tx), np.diff(ty)).std()) if n > 2 else 0.0
    feats = {
        "tx": _r(mtx),
        "ty": _r(mty),
        "zoom": _r(mz),
        "jitter": _r(jitter),
        "resid": _r(float(np.median(pairs[:, 5]))),
        "pairs": n,
    }
    smooth = jitter < p.handheld_jitter
    moving = speed >= p.move_min or abs(mz) >= p.zoom_min
    if moving and smooth and aerial_p >= p.drone_aerial_min and scale in (None, "ws", "ews"):
        label, conf = "drone", ramp(aerial_p, p.drone_aerial_min, 3 * p.drone_aerial_min)
        why = f"smooth move, aerial tag {aerial_p:.2f}"
    elif not smooth and speed < 2 * p.move_min and abs(mz) < p.zoom_min:
        label, conf = "handheld", ramp(jitter, p.handheld_jitter, 2.5 * p.handheld_jitter)
        why = f"camera jitter {jitter:.3f} widths/s with little net move"
    elif speed < p.static_max and abs(mz) < p.zoom_min:
        label, conf = "static", 1.0 - ramp(speed, 0.0, p.static_max)
        conf = max(conf, 0.5)
        why = f"camera speed {speed:.3f} < {p.static_max}"
    elif abs(mz) >= p.zoom_min and abs(mz) >= 2 * speed:
        label = "zoom_in" if mz > 0 else "zoom_out"
        conf = ramp(abs(mz), p.zoom_min, 3 * p.zoom_min)
        why = f"scale change {mz:+.3f}/s"
    elif speed >= p.move_min and abs(mtx) >= 2 * abs(mty):
        label, conf = "pan", ramp(abs(mtx), p.move_min, 3 * p.move_min)
        why = f"horizontal camera move {mtx:+.3f} widths/s"
    elif speed >= p.move_min and abs(mty) >= 2 * abs(mtx):
        label, conf = "tilt", ramp(abs(mty), p.move_min, 3 * p.move_min)
        why = f"vertical camera move {mty:+.3f} heights/s"
    else:
        label, conf = "tracking", 0.5
        why = f"mixed camera move ({speed:.3f} widths/s, zoom {mz:+.3f})"
    return {"label": label, "confidence": _r(conf, 3), **feats, "rationale": why}


# --------------------------------------------------------------------------------------------
# lighting key, colour
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LightingParams:
    low_luma: tuple[float, float]  # low key strength ramps as mean luma falls from [1] to [0]
    low_shadows: tuple[float, float]  # …and the shadow fraction rises from [0] to [1]
    high_luma: tuple[float, float]  # high key ramps as luma rises [0] → [1]
    high_shadows_max: float  # …with almost no deep shadows


def lighting_key(luma: float, shadows: float, range_: float, p: LightingParams) -> dict[str, Any]:
    low = (1 - ramp(luma, p.low_luma[0], p.low_luma[1])) * ramp(shadows, *p.low_shadows)
    low *= ramp(range_, 0.15, 0.35)  # a flat dark frame (fade, night haze) is not "low key"
    high = ramp(luma, *p.high_luma) * (
        1 - ramp(shadows, p.high_shadows_max, 2 * p.high_shadows_max)
    )
    if low >= 0.5 and low >= high:
        label = "low_key"
    elif high >= 0.5:
        label = "high_key"
    else:
        label = "mid_key"
    return {
        "label": label,
        "low": _r(low, 3),
        "high": _r(high, 3),
        "luma": _r(luma, 3),
        "shadows": _r(shadows, 3),
        "range": _r(range_, 3),
        "rationale": f"mean luma {luma:.2f}, {shadows:.0%} in shadow, range {range_:.2f}",
    }


def grading_consistency(
    labs: Sequence[tuple[float, float, float]],
    weights: Sequence[float],
    scale_l: float,
    scale_ab: float,
) -> dict[str, Any] | None:
    """How uniform a scene's grade is: weighted std of the shots' mean L and of their (a, b)
    → exp(-sigma / scale). 1 = one look throughout."""
    if len(labs) < 2:
        return None
    x = np.asarray(labs, np.float64)
    w = np.asarray(weights, np.float64)
    w = w / max(w.sum(), 1e-9)
    mu = (x * w[:, None]).sum(axis=0)
    sd = np.sqrt(((x - mu) ** 2 * w[:, None]).sum(axis=0))
    s_l = float(sd[0])
    s_ab = float(math.hypot(sd[1], sd[2]))
    c_l = math.exp(-s_l / scale_l)
    c_ab = math.exp(-s_ab / scale_ab)
    return {
        "score": _r(0.4 * c_l + 0.6 * c_ab, 3),
        "luma": _r(c_l, 3),
        "colour": _r(c_ab, 3),
        "sd_L": _r(s_l, 2),
        "sd_ab": _r(s_ab, 2),
        "mean_lab": [_r(float(v), 2) for v in mu],
    }


# --------------------------------------------------------------------------------------------
# slow motion, hero shots
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SlowMoParams:
    tag_z: tuple[float, float]  # SigLIP slow-motion logit z ramp
    resid_range: tuple[float, float]  # subjects visibly moving, but slowly (widths / s)
    resid_max: float  # faster than this is real-time action
    smooth_max: float  # frame-to-frame variation of subject motion (relative)
    min_pairs: int
    tag_weight: float
    threshold: float
    # native-frame-rate check (see `NativeMotion`): the fast parts must move slowly and evenly
    native_speed: tuple[float, float] = (0.25, 0.45)  # p90 subject speed ramp, widths / s
    native_jitter: tuple[float, float] = (0.3, 0.5)  # relative frame-to-frame change ramp
    native_floor: float = 0.2  # score multiplier when the frames say "real time"


@dataclass(frozen=True)
class NativeMotion:
    """Subject motion between consecutive frames at the film's own frame rate (a short window in
    the middle of the shot). At 1/6 s spacing Farneback underestimates fast limbs, so real-time
    dancing can pass for slow motion; consecutive frames do not alias."""

    p90: float  # median over frame pairs of the 90th-percentile subject speed, widths / s
    jitter: float  # median |change of p90| between pairs, relative to the median p90
    frames: int
    fps: float


def slow_motion(
    tag_z: float | None,
    pairs: np.ndarray,
    p: SlowMoParams,
    native: NativeMotion | None = None,
) -> dict[str, Any]:
    """Slow-motion feel: the SigLIP tag plus a flow cue (subjects keep moving, slowly and evenly:
    over-cranked footage has no jerky frame-to-frame changes). When the native-frame-rate
    reading is there, it scales the score: fast or jerky motion between consecutive frames means
    real time, whatever the picture looks like (splashing water fools the tag)."""
    tag = ramp(tag_z, *p.tag_z) if tag_z is not None and math.isfinite(tag_z) else 0.0
    flow = 0.0
    feats: dict[str, Any] = {"tag_z": _r(tag_z, 2)}
    if len(pairs) >= p.min_pairs:
        r = pairs[:, 5]
        med = float(np.median(r))
        rel = float(np.median(np.abs(np.diff(r))) / max(med, 1e-6))
        moving = ramp(med, *p.resid_range) * (1 - ramp(med, p.resid_max, 2 * p.resid_max))
        steady = 1 - ramp(rel, p.smooth_max, 2.5 * p.smooth_max)
        flow = moving * steady
        feats |= {"subject_motion": _r(med), "variation": _r(rel, 3)}
    score = p.tag_weight * tag + (1 - p.tag_weight) * flow
    if tag > 0 and flow > 0:  # both agree: more than the sum of weak parts
        score = max(score, math.sqrt(tag * flow))
    why = f"slow-mo tag {tag:.2f}, steady slow subject motion {flow:.2f}"
    if native is not None:
        slow_parts = 1 - ramp(native.p90, *p.native_speed)
        even = 1 - ramp(native.jitter, *p.native_jitter)
        frames_ok = slow_parts * even
        mult = p.native_floor + (1 - p.native_floor) * frames_ok
        score *= mult
        feats |= {
            "native": {
                "p90": _r(native.p90),
                "jitter": _r(native.jitter, 3),
                "frames": native.frames,
                "fps": native.fps,
                "slow": _r(frames_ok, 3),
            }
        }
        why += (
            f"; at {native.fps:g} fps the fast parts move {native.p90:.2f} widths/s "
            f"(jitter {native.jitter:.2f}) -> x{mult:.2f}"
        )
    return {
        "score": _r(score, 3),
        "on": score >= p.threshold,
        "tag": _r(tag, 3),
        "flow": _r(flow, 3),
        **feats,
        "rationale": why,
    }


@dataclass(frozen=True)
class HeroParams:
    low_share: tuple[float, float]  # low-angle share ramp
    hero_pose_z: tuple[float, float]
    threshold: float
    single_weight: float = 0.3  # below the threshold: one figure alone is no hero shot


def hero_shot(
    low_share: float,
    slowmo: float,
    hero_pose_z: float | None,
    single_subject: float,
    p: HeroParams,
    person: bool = True,
) -> dict[str, Any]:
    """A "mass" hero shot: a low angle on a figure, played slow or posed. Score =
    low-angle x max(slow-mo, hero pose, single_weight x single subject), and 0 with nobody on
    screen (no face and SigLIP counts no people): a low-angle slow shot of a gate is not one."""
    if not person:
        return {
            "score": 0.0,
            "on": False,
            "low_angle": _r(ramp(low_share, *p.low_share), 3),
            "slow_motion": _r(slowmo, 3),
            "hero_pose": 0.0,
            "person": False,
            "rationale": "no person on screen (no face detected, SigLIP: no people)",
        }
    low = ramp(low_share, *p.low_share)
    pose = ramp(hero_pose_z, *p.hero_pose_z) if hero_pose_z is not None else 0.0
    single = p.single_weight * single_subject
    lift = max(slowmo, pose, single)
    score = low * lift
    return {
        "score": _r(score, 3),
        "on": score >= p.threshold,
        "low_angle": _r(low, 3),
        "slow_motion": _r(slowmo, 3),
        "hero_pose": _r(pose, 3),
        "person": True,
        "rationale": f"low angle {low:.2f} x max(slow-mo {slowmo:.2f}, hero pose {pose:.2f}, "
        f"single subject {single:.2f})",
    }


# --------------------------------------------------------------------------------------------
# film-level series
# --------------------------------------------------------------------------------------------
def cut_rate(
    shot_starts: Sequence[float], duration: float, hz: float, sigma_s: float
) -> tuple[np.ndarray, np.ndarray]:
    """Cuts per minute, Gaussian-smoothed (sigma = sigma_s), sampled at `hz`. The film start is not
    a cut."""
    n = max(1, math.ceil(duration * hz))
    t = np.arange(n) / hz
    cuts = np.asarray([s for s in shot_starts if s > 1e-6], np.float64)
    if not len(cuts):
        return t, np.zeros(n)
    x = np.zeros(n)
    np.add.at(x, np.clip((cuts * hz).astype(int), 0, n - 1), 1.0)
    rad = math.ceil(4 * sigma_s * hz)
    k = np.exp(-0.5 * (np.arange(-rad, rad + 1) / (sigma_s * hz)) ** 2)
    k /= k.sum()
    # full convolution sliced back to n: mode="same" returns max(n, len(k)) samples, longer than
    # the film when the kernel is (a short clip with a 15 s sigma)
    rate = np.convolve(x, k)[rad : rad + n] * hz * 60.0
    return t, rate


# --------------------------------------------------------------------------------------------
# visual mood (P11 hook)
# --------------------------------------------------------------------------------------------
def mood_vector(
    mood_shares: Mapping[str, float],
    mood_families: Mapping[str, Mapping[str, float]],
    cue_strengths: Mapping[str, float],
    cues: Mapping[str, tuple[float, Mapping[str, float]]],
    tags_on: Sequence[str],
    tag_families: Mapping[str, Mapping[str, float]],
    tag_weight: float,
) -> dict[str, float]:
    """Emotion-family vector for a shot: SigLIP mood prompts + cinematography cues + ON tags."""
    acc: dict[str, float] = {}

    def add(spread: Mapping[str, float], w: float) -> None:
        for f, v in spread.items():
            acc[f] = acc.get(f, 0.0) + w * float(v)

    for m, share in mood_shares.items():
        add(mood_families.get(m, {}), float(share))
    for c, strength in cue_strengths.items():
        if c in cues and strength > 0:
            w, fams = cues[c]
            add(fams, w * float(strength))
    for t in tags_on:
        if t in tag_families:
            add(tag_families[t], tag_weight)
    total = sum(acc.values())
    return {f: round(v / total, 4) for f, v in acc.items()} if total > 0 else {}


def scene_mood(
    shot_spans: Sequence[tuple[float, float]],
    vectors: Sequence[Mapping[str, float]],
    scene: tuple[float, float],
) -> dict[str, float] | None:
    """Overlap-weighted mean of the shots' mood vectors over a scene span."""
    a, b = scene
    acc: dict[str, float] = {}
    total = 0.0
    for (s, e), v in zip(shot_spans, vectors, strict=True):
        w = max(0.0, min(e, b) - max(s, a))
        if w <= 0 or not v:
            continue
        total += w
        for f, x in v.items():
            acc[f] = acc.get(f, 0.0) + w * x
    if total <= 0:
        return None
    return {f: round(x / total, 4) for f, x in acc.items()}


# --------------------------------------------------------------------------------------------
# briefs for list payloads (shot / scene segments)
# --------------------------------------------------------------------------------------------


def shot_brief(clip_tags: dict[str, Any], cine: dict[str, Any]) -> dict[str, Any] | None:
    """The compact per-shot visual record carried by shot segments (Debug panel, tracks)."""
    if not clip_tags and not cine:
        return None
    single = {g: v.get("tag") for g, v in (clip_tags.get("single") or {}).items()}
    c = cine or {}
    color = c.get("color") or {}
    return {
        "tags": single,
        "on": sorted((clip_tags.get("on") or {}), key=lambda t: -float(clip_tags["on"][t])),
        "scale": (c.get("scale") or {}).get("label"),
        "angle": (c.get("angle") or {}).get("label"),
        "camera": (c.get("camera") or {}).get("label"),
        "lighting": (c.get("lighting") or {}).get("label"),
        "energy": (c.get("motion") or {}).get("energy"),
        "aesthetic": c.get("aesthetic"),
        "slow_motion": (c.get("slow_motion") or {}).get("score"),
        "hero": (c.get("hero") or {}).get("score"),
        "hero_on": bool((c.get("hero") or {}).get("on")),
        "warmth": color.get("warmth"),
        "palette": [p.get("hex") for p in (color.get("palette") or [])[:5]],
    }


def scene_brief(v: dict[str, Any]) -> dict[str, Any] | None:
    if not v:
        return None
    mood = v.get("mood") or {}
    top = max(mood.items(), key=lambda kv: kv[1])[0] if mood else None
    return {
        "tags": {g: x.get("tag") for g, x in ((v.get("tags") or {}).get("single") or {}).items()},
        "on": (v.get("tags") or {}).get("on") or {},
        "cut_rate": v.get("cut_rate"),
        "grading": (v.get("grading") or {}).get("score"),
        "aesthetic": v.get("aesthetic"),
        "hero_shots": len(v.get("hero_shots") or []),
        "palette": [p.get("hex") for p in (v.get("palette") or [])],
        "scale_mix": v.get("scale_mix"),
        "mood": top,
    }
