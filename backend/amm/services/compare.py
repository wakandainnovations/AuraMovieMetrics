"""Compare 2-4 movies (P19): overlaid arcs on a common 0-100 % story axis, scorecard deltas
against the first movie, song scores side by side, and a feature diff table ranked by how far
apart the films are (spread as a share of each feature's schema range)."""

from __future__ import annotations

from typing import Any

import numpy as np

from amm.taxonomy.predictor import PredictorSchema

SONG_SCORES = (
    "overall",
    "audio_score",
    "lyrics_score",
    "video_score",
    "placement_score",
    "virality",
)


def resample_arc(arc: dict[str, Any] | None, points: int) -> dict[str, list[float | None]] | None:
    """Engagement (smoothed) and fortune (z) on `points` evenly spaced story positions."""
    if not arc or not arc.get("t"):
        return None
    t = np.asarray(arc["t"], dtype=float)
    a, b = (arc.get("story_span") or [float(t[0]), float(t[-1])])[:2]
    span = max(1e-6, float(b) - float(a))
    x = np.linspace(0.0, 1.0, points)
    out: dict[str, list[float | None]] = {}
    for key, name in (("engagement", "engagement_smooth"), ("fortune", "fortune_z")):
        ys = np.asarray(
            [np.nan if v is None else float(v) for v in arc.get(name) or []], dtype=float
        )
        if len(ys) != len(t):
            out[key] = [None] * points
            continue
        pos = (t - float(a)) / span
        ok = np.isfinite(ys) & (pos >= -1e-9) & (pos <= 1 + 1e-9)
        if ok.sum() < 2:
            out[key] = [None] * points
            continue
        vals = np.interp(x, pos[ok], ys[ok], left=np.nan, right=np.nan)
        out[key] = [None if not np.isfinite(v) else round(float(v), 3) for v in vals]
    return out


def _delta(v: Any, base: Any) -> float | None:
    if isinstance(v, bool) or isinstance(base, bool):
        return None
    if isinstance(v, (int, float)) and isinstance(base, (int, float)):
        return round(float(v) - float(base), 4)
    return None


def scorecard_rows(schema: PredictorSchema, feats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for r in schema.compare.scorecard:
        f = schema.feature(r.key)
        values = [x.get(r.key) for x in feats]
        base = values[0] if values else None
        rows.append(
            {
                "key": r.key,
                "label": r.label,
                "unit": f.unit if f else "",
                "better": r.better,
                "values": values,
                "deltas": [None if i == 0 else _delta(v, base) for i, v in enumerate(values)],
            }
        )
    return rows


def feature_diff(schema: PredictorSchema, feats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every movie feature, its values, and its spread: (max - min) / schema range for numbers,
    1 when categorical values differ. Sorted by spread, largest first; equal or missing last."""
    rows: list[dict[str, Any]] = []
    for f in schema.features("movie"):
        values = [x.get(f.key) for x in feats]
        known = [v for v in values if v is not None]
        spread: float | None = None
        if f.type in ("number", "integer") and len(known) >= 2 and f.range:
            nums = [
                float(v) for v in known if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            width = (f.range[1] - f.range[0]) or 1.0
            spread = round((max(nums) - min(nums)) / width, 4) if len(nums) >= 2 else None
        elif len(known) >= 2:
            norm = [tuple(v) if isinstance(v, list) else v for v in known]
            spread = 0.0 if len(set(norm)) == 1 else 1.0
        rows.append(
            {
                "key": f.key,
                "group": f.group,
                "type": f.type,
                "unit": f.unit,
                "avail": f.avail,
                "definition": f.definition,
                "values": values,
                "deltas": [None if i == 0 else _delta(v, values[0]) for i, v in enumerate(values)],
                "spread": spread,
            }
        )
    rows.sort(key=lambda r: (r["spread"] is None, -(r["spread"] or 0.0)))
    return rows


def song_rows(songs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "idx": s.get("idx"),
            "title": s.get("title"),
            "start_s": s.get("start_s"),
            "duration_s": s.get("duration_s"),
            "song_type": s.get("song_type"),
            "presentation": s.get("presentation"),
            **{k: s.get(k) for k in SONG_SCORES},
        }
        for s in songs
    ]
