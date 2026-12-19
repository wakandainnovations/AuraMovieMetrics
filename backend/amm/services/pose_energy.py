"""Pose-based energy for songs and fights (P12). Pure numpy over RTMO output.

* **Choreography energy**: how fast bodies move. Per matched person between two samples, the
  mean keypoint speed (extremities count double) in body heights per second; per sample the
  mean over people; energy = 1 - exp(-speed / scale).
* **Synchronisation**: do the dancers strike the same pose at the same time? Per sample, the
  mean pairwise similarity of the people's limb-angle vectors (8 joint angles; a mirrored pose
  counts as the same move), over samples with ≥ 2 confident dancers. 1 = unison.
* **Fight intensity**: limb speed + strikes (extremity speed spikes per minute) + how close the
  fighters are + the audio action events in the span.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from amm.ml.pose import ANGLES, EXTREMITIES

# left ↔ right swap of the ANGLES list (pairs of indices), for mirror-invariant similarity
_MIRROR = (1, 0, 3, 2, 5, 4, 7, 6)
_KP_WEIGHT = np.ones(17)
_KP_WEIGHT[list(EXTREMITIES)] = 2.0


@dataclass
class Sample:
    t: float
    boxes: np.ndarray  # [n, 4] fractions
    kps: np.ndarray  # [n, 17, 3] fractions + confidence
    ids: list[int] = field(default_factory=list)  # person ids after matching


def limb_angles(kps: np.ndarray, min_conf: float) -> np.ndarray:
    """[8] joint angles in radians (NaN where a keypoint is not confident)."""
    out = np.full(len(ANGLES), np.nan)
    for k, (j, a, b) in enumerate(ANGLES):
        if min(kps[j, 2], kps[a, 2], kps[b, 2]) < min_conf:
            continue
        v1 = kps[a, :2] - kps[j, :2]
        v2 = kps[b, :2] - kps[j, :2]
        n = float(np.linalg.norm(v1) * np.linalg.norm(v2))
        if n < 1e-9:
            continue
        out[k] = math.acos(float(np.clip(np.dot(v1, v2) / n, -1.0, 1.0)))
    return out


def pose_similarity(a: np.ndarray, b: np.ndarray, min_joints: int = 4) -> float | None:
    """1 - mean |Δangle| / π over joints both have; mirror-invariant. None if too few joints."""

    def sim(x: np.ndarray, y: np.ndarray) -> float | None:
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() < min_joints:
            return None
        return float(1.0 - np.abs(x[ok] - y[ok]).mean() / math.pi)

    s1 = sim(a, b)
    s2 = sim(a, b[list(_MIRROR)])
    cands = [s for s in (s1, s2) if s is not None]
    return max(cands) if cands else None


def iou(a: np.ndarray, b: np.ndarray) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / ua) if ua > 0 else 0.0


def match(prev: Sample | None, cur: Sample, min_iou: float, next_id: int) -> int:
    """Greedy IoU association of `cur` people to `prev`'s ids; new ids from `next_id`.
    Returns the next free id."""
    cur.ids = [-1] * len(cur.boxes)
    if prev is not None and len(prev.boxes) and len(cur.boxes):
        pairs = sorted(
            (
                (iou(pb, cb), i, j)
                for i, pb in enumerate(prev.boxes)
                for j, cb in enumerate(cur.boxes)
            ),
            reverse=True,
        )
        used_p: set[int] = set()
        for s, i, j in pairs:
            if s < min_iou:
                break
            if i in used_p or cur.ids[j] != -1:
                continue
            cur.ids[j] = prev.ids[i]
            used_p.add(i)
    for j in range(len(cur.ids)):
        if cur.ids[j] == -1:
            cur.ids[j] = next_id
            next_id += 1
    return next_id


def person_speed(
    a_kps: np.ndarray, b_kps: np.ndarray, height: float, dt: float, min_conf: float
) -> float | None:
    """Weighted mean keypoint displacement, body heights per second."""
    ok = (a_kps[:, 2] >= min_conf) & (b_kps[:, 2] >= min_conf)
    if ok.sum() < 5 or height <= 1e-3 or dt <= 0:
        return None
    d = np.linalg.norm(b_kps[ok, :2] - a_kps[ok, :2], axis=1)
    w = _KP_WEIGHT[ok]
    return float((d * w).sum() / w.sum() / height / dt)


@dataclass
class SampleMetrics:
    t: float
    people: int
    speed: float | None  # mean over matched people
    sync: float | None
    strike: float | None  # fastest extremity speed, body heights / s
    proximity: float | None  # closest pair: 1 overlapping … 0 a body width apart


def sample_metrics(prev: Sample | None, cur: Sample, min_conf: float) -> SampleMetrics:
    speeds: list[float] = []
    strikes: list[float] = []
    if prev is not None:
        dt = cur.t - prev.t
        by_id = {pid: k for k, pid in enumerate(prev.ids)}
        for j, pid in enumerate(cur.ids):
            k = by_id.get(pid)
            if k is None:
                continue
            h = float(cur.boxes[j, 3] - cur.boxes[j, 1])
            v = person_speed(prev.kps[k], cur.kps[j], h, dt, min_conf)
            if v is not None:
                speeds.append(v)
                ext = [
                    float(np.linalg.norm(cur.kps[j, e, :2] - prev.kps[k, e, :2]) / h / dt)
                    for e in EXTREMITIES
                    if min(cur.kps[j, e, 2], prev.kps[k, e, 2]) >= min_conf
                ]
                if ext:
                    strikes.append(max(ext))
    angles = [limb_angles(k, min_conf) for k in cur.kps]
    sims = [
        s
        for i in range(len(angles))
        for j in range(i + 1, len(angles))
        if (s := pose_similarity(angles[i], angles[j])) is not None
    ]
    prox: float | None = None
    if len(cur.boxes) >= 2:
        # the two largest figures (the fighters in frame); over every pair, a crowd of
        # bystanders made "someone is close to someone" true in every fight (Maamannan: ~1.0)
        area = (cur.boxes[:, 2] - cur.boxes[:, 0]) * (cur.boxes[:, 3] - cur.boxes[:, 1])
        i, j = np.argsort(-area)[:2]
        a, b = cur.boxes[i], cur.boxes[j]
        wid = max(1e-3, 0.5 * ((a[2] - a[0]) + (b[2] - b[0])))
        gap = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
        prox = max(0.0, 1.0 - gap / wid)
    return SampleMetrics(
        cur.t,
        len(cur.boxes),
        float(np.mean(speeds)) if speeds else None,
        float(np.mean(sims)) if sims else None,
        max(strikes) if strikes else None,
        prox,
    )


def _mean(xs: Sequence[float | None]) -> float | None:
    v = [x for x in xs if x is not None and math.isfinite(x)]
    return float(np.mean(v)) if v else None


def span_summary(
    kind: str,
    a: float,
    b: float,
    ms: Sequence[SampleMetrics],
    energy_scale: float,
    sync_min_people: int,
    audio_events: int = 0,
) -> dict[str, Any]:
    """Per song / fight span: energy, sync, and (fights) intensity, with inputs + rationale."""
    dur = max(b - a, 1e-6)
    speeds = [m.speed for m in ms if m.speed is not None]
    energy = [1 - math.exp(-s / energy_scale) for s in speeds]
    sync = [m.sync for m in ms if m.sync is not None and m.people >= sync_min_people]
    people = [m.people for m in ms]
    out: dict[str, Any] = {
        "kind": kind,
        "start_s": round(a, 2),
        "end_s": round(b, 2),
        "samples": len(ms),
        "with_people": sum(1 for p in people if p > 0),
        "people_median": float(np.median(people)) if people else 0.0,
        "energy": round(float(np.mean(energy)), 3) if energy else None,
        "energy_p90": round(float(np.percentile(energy, 90)), 3) if energy else None,
        "sync": round(float(np.mean(sync)), 3) if sync else None,
        "sync_samples": len(sync),
    }
    if kind == "song":
        out["rationale"] = (
            f"limb speed over {len(speeds)} matched samples → energy {out['energy'] or 0:.2f}; "
            f"pose agreement {out['sync'] if out['sync'] is not None else '—'} over "
            f"{len(sync)} samples with ≥ {sync_min_people} dancers"
        )
        return out
    strikes = [m.strike for m in ms if m.strike is not None]
    n_strikes = sum(1 for s in strikes if s >= 3 * energy_scale)
    strike_rate = n_strikes / (dur / 60.0)
    prox = _mean([m.proximity for m in ms])
    e = out["energy"] or 0.0
    s_part = 1 - math.exp(-strike_rate / 20.0)
    a_part = 1 - math.exp(-audio_events / max(dur / 10.0, 1.0))
    intensity = 0.4 * e + 0.25 * s_part + 0.15 * (prox or 0.0) + 0.2 * a_part
    out |= {
        "strikes": n_strikes,
        "strikes_per_min": round(strike_rate, 1),
        "proximity": round(prox, 3) if prox is not None else None,
        "audio_events": audio_events,
        "intensity": round(intensity, 3),
        "rationale": (
            f"energy {e:.2f}, {n_strikes} fast strikes ({strike_rate:.0f}/min), "
            f"fighters' closeness {prox or 0:.2f}, {audio_events} action sounds"
        ),
    }
    return out


def join_spans(
    points: Sequence[tuple[float, float]],
    join_s: float,
    pad_s: float,
    min_s: float,
    duration: float,
) -> list[tuple[float, float]]:
    """Merge cue intervals closer than `join_s`, pad, keep ≥ `min_s`."""
    out: list[list[float]] = []
    for a, b in sorted(points):
        if out and a - out[-1][1] <= join_s:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    res = []
    for a, b in out:
        a, b = max(0.0, a - pad_s), min(duration, b + pad_s)
        if b - a >= min_s:
            res.append((round(a, 2), round(b, 2)))
    return res
