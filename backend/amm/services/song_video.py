"""Song video features (P15 `song_video`).

Per song, from the shots it overlaps (each weighted by its overlap in seconds):

* aesthetics (LAION, P12), colourfulness / saturation (P12 colour), a merged palette;
* location diversity = Gini-Simpson index (1 - Σ p²) of the shots' SigLIP location tags, with the
  locations and their shares;
* cut rate, and **beat-cut alignment**: share of cuts within `tolerance_s` of a beat, corrected
  for chance (a random cut hits with p = 2·tol / beat period): (hit - chance) / (1 - chance);
* choreography energy and dancer sync from pose (P12 `visual.pose` inside its spans; songs P12
  did not pose are posed here with the same RTMO model and settings);
* lead presence = share of song time with a lead's face on screen (`faces.people.leads`);
* scale = 0.6 · crowd share (SigLIP crowd / huge crowd) + 0.4 · set grandeur (aesthetic ramp,
  big-set locations such as palace, stage, temple, stadium);
* VFX share (shots with the VFX / CGI tag on) and dance-tag share.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

BIG_SETS = (
    "palace",
    "stage_hall",
    "temple",
    "stadium",
    "assembly",
    "restaurant_bar",
    "foreign_locale",
)


@dataclass(frozen=True)
class ShotIn:
    start_s: float
    end_s: float
    aesthetic: float | None
    colourfulness: float | None
    saturation: float | None
    palette: list[dict[str, Any]]
    location: str | None
    crowd: str | None
    on: dict[str, float]


def overlap(a: float, b: float, s: ShotIn) -> float:
    return max(0.0, min(b, s.end_s) - max(a, s.start_s))


def _wmean(vals: Sequence[tuple[float | None, float]]) -> float | None:
    v = [(x, w) for x, w in vals if x is not None and w > 0]
    tot = sum(w for _, w in v)
    return float(sum(x * w for x, w in v) / tot) if tot else None


def merge_palette(
    items: Sequence[tuple[list[dict[str, Any]], float]], k: int = 6
) -> list[dict[str, Any]]:
    """Greedy merge of hex palettes (weighted by share x seconds) into ≤ k colours."""
    cols: list[tuple[np.ndarray, float]] = []
    for pal, w in items:
        for c in pal or []:
            h = str(c.get("hex", "")).lstrip("#")
            if len(h) != 6:
                continue
            rgb = np.asarray([int(h[i : i + 2], 16) for i in (0, 2, 4)], np.float64)
            cols.append((rgb, float(c.get("share") or 0) * w))
    merged: list[list[Any]] = []
    for rgb, w in sorted(cols, key=lambda p: -p[1]):
        for m in merged:
            if np.linalg.norm(m[0] - rgb) < 40:
                m[0] = (m[0] * m[1] + rgb * w) / max(m[1] + w, 1e-9)
                m[1] += w
                break
        else:
            merged.append([rgb, w])
    merged.sort(key=lambda m: -m[1])
    tot = sum(m[1] for m in merged[:k]) or 1.0
    return [
        {"hex": "#" + "".join(f"{round(x):02x}" for x in m[0]), "share": round(m[1] / tot, 3)}
        for m in merged[:k]
    ]


def beat_cut(cuts: Sequence[float], beats: Sequence[float], tol: float) -> dict[str, Any]:
    b = np.asarray(sorted(beats), np.float64)
    c = np.asarray(sorted(cuts), np.float64)
    if b.size < 8 or c.size < 3:
        return {
            "alignment": None,
            "cuts": int(c.size),
            "beats": int(b.size),
            "rationale": "too few cuts or beats",
        }
    period = float(np.median(np.diff(b)))
    idx = np.clip(np.searchsorted(b, c), 1, b.size - 1)
    d = np.minimum(np.abs(c - b[idx - 1]), np.abs(c - b[idx]))
    hits = int(np.sum(d <= tol))
    rate = hits / c.size
    chance = min(0.95, 2 * tol / max(period, 1e-6))
    align = (rate - chance) / (1 - chance)
    return {
        "alignment": round(float(np.clip(align, 0.0, 1.0)), 3),
        "raw": round(float(align), 3),
        "hit_rate": round(rate, 3),
        "chance": round(chance, 3),
        "cuts": int(c.size),
        "hits": hits,
        "beat_period_s": round(period, 3),
        "median_offset_s": round(float(np.median(d)), 3),
        "rationale": (
            f"{hits}/{c.size} cuts within {tol * 1000:.0f} ms of a beat "
            f"({rate:.0%}; chance {chance:.0%})"
        ),
    }


def series_share(t: np.ndarray, x: np.ndarray, a: float, b: float, pred: Any) -> float | None:
    sel = (t >= a) & (t < b) & np.isfinite(x)
    return float(np.mean(pred(x[sel]))) if sel.sum() >= 2 else None


def series_mean(t: np.ndarray, x: np.ndarray, a: float, b: float) -> float | None:
    sel = (t >= a) & (t < b) & np.isfinite(x)
    return float(np.mean(x[sel])) if sel.sum() >= 2 else None


def features(
    a: float,
    b: float,
    shots: Sequence[ShotIn],
    beats: Sequence[float],
    pose: dict[str, Any] | None,
    leads: tuple[np.ndarray, np.ndarray] | None,
    tol_s: float,
) -> dict[str, Any]:
    mine = [(s, overlap(a, b, s)) for s in shots if overlap(a, b, s) > 0]
    dur = max(b - a, 1e-6)
    aest = _wmean([(s.aesthetic, w) for s, w in mine])
    colour = _wmean([(s.colourfulness, w) for s, w in mine])
    sat = _wmean([(s.saturation, w) for s, w in mine])
    locs: dict[str, float] = {}
    for s, w in mine:
        if s.location:
            locs[s.location] = locs.get(s.location, 0.0) + w
    tot = sum(locs.values())
    shares = {k: v / tot for k, v in sorted(locs.items(), key=lambda kv: -kv[1])} if tot else {}
    diversity = (1 - sum(p * p for p in shares.values())) if shares else None
    crowd = sum(w for s, w in mine if s.crowd in ("crowd", "huge_crowd")) / dur if mine else None
    big = sum(w for s, w in mine if s.location in BIG_SETS) / dur if mine else 0.0
    vfx = sum(w for s, w in mine if (s.on or {}).get("vfx_cgi")) / dur if mine else None
    dance = sum(w for s, w in mine if (s.on or {}).get("dance")) / dur if mine else None
    cuts = [s.start_s for s, _ in mine if a + 0.5 < s.start_s < b - 0.5]
    bc = beat_cut(cuts, beats, tol_s)
    lead = None
    if leads is not None:
        lead = series_share(leads[0], leads[1], a, b, lambda x: x >= 1)
    grand = None if aest is None else float(np.clip((aest - 4.0) / 2.0, 0, 1))
    scale = None
    if crowd is not None:
        sets = max(grand or 0.0, min(1.0, big * 1.5))
        scale = 0.6 * min(1.0, crowd) + 0.4 * sets
    p = pose or {}
    out = {
        "shots": len(mine),
        "cut_rate_per_min": round(len(cuts) / (dur / 60), 1),
        "aesthetic": None if aest is None else round(aest, 2),
        "colourfulness": None if colour is None else round(colour, 3),
        "saturation": None if sat is None else round(sat, 3),
        "palette": merge_palette([(s.palette, w) for s, w in mine]),
        "locations": [{"location": k, "share": round(v, 3)} for k, v in list(shares.items())[:8]],
        "location_diversity": None if diversity is None else round(diversity, 3),
        "crowd_share": None if crowd is None else round(crowd, 3),
        "big_set_share": round(big, 3),
        "scale": None if scale is None else round(scale, 3),
        "vfx_share": None if vfx is None else round(vfx, 3),
        "dance_tag_share": None if dance is None else round(dance, 3),
        "beat_cut": bc,
        "lead_presence": None if lead is None else round(lead, 3),
        "choreo_energy": p.get("energy"),
        "dancer_sync": p.get("sync"),
        "people_median": p.get("people_median"),
        "pose_source": p.get("source"),
    }
    bits = [
        f"{len(mine)} shots ({out['cut_rate_per_min']}/min)",
        f"aesthetic {aest:.1f}" if aest is not None else "no aesthetic",
        f"{len(shares)} location(s), diversity {diversity:.2f}"
        if diversity is not None
        else "no locations",
        bc["rationale"],
    ]
    if p.get("energy") is not None:
        bits.append(
            f"choreography {p['energy']:.2f}"
            + (f", sync {p['sync']:.2f}" if p.get("sync") is not None else "")
        )
    if lead is not None:
        bits.append(f"lead on screen {lead:.0%}")
    out["rationale"] = "; ".join(bits)
    return out
