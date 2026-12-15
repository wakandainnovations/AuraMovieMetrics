"""Boundary evaluation against hand-labelled files (format: docs/LABELING.md).

`amm eval-boundaries LABELS --movie ID` compares a movie's shots / scenes / regions with a label
file:

* **boundaries**: one-to-one matching. Each predicted boundary matches at most one label and vice
  versa, nearest pairs first. A pair counts when the distance is ≤ tolerance, where distance to a
  gradual label with a `span` is 0 anywhere inside the span. Reports precision, recall, F1 and the
  mean absolute offset of the matches.
* **regions**: temporal IoU per labelled region (best-overlapping prediction of the same kind).
Times inside an `ignore` interval are dropped from both sides.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FORMAT = "amm-boundaries/1"


class LabelError(ValueError):
    pass


@dataclass(frozen=True)
class LabelPoint:
    t: float
    lo: float  # span start (== t for a cut)
    hi: float
    kind: str | None = None
    note: str | None = None


@dataclass
class LabelRegion:
    kind: str
    start_s: float
    end_s: float


@dataclass
class Labels:
    media: dict[str, Any]
    tolerance_s: float
    shots: list[LabelPoint] | None
    scenes: list[LabelPoint] | None
    regions: list[LabelRegion] | None
    ignore: list[tuple[float, float]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


_TC = re.compile(r"^(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$")
_SMPTE = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})[:;](\d{1,3})$")


def parse_time(v: Any, fps: float | None = None) -> float:
    """Seconds from a number, `[h:]mm:ss[.mmm]`, or SMPTE `h:mm:ss:ff` (needs media.fps)."""
    if isinstance(v, bool):
        raise LabelError(f"bad time {v!r}")
    if isinstance(v, int | float):
        return float(v)
    s = str(v).strip()
    m = _SMPTE.match(s)
    if m:
        if not fps:
            raise LabelError(f"timecode {s!r} has frames; set media.fps")
        h, mi, se, ff = (int(x) for x in m.groups())
        return h * 3600 + mi * 60 + se + ff / fps
    m = _TC.match(s)
    if m:
        hh, mm, ss = m.groups()
        return int(hh or 0) * 3600 + int(mm) * 60 + float(ss)
    try:
        return float(s)
    except ValueError:
        raise LabelError(f"bad time {v!r}") from None


def _points(items: Any, fps: float | None, what: str) -> list[LabelPoint]:
    if not isinstance(items, list):
        raise LabelError(f"'{what}' must be a list")
    out = []
    for it in items:
        if isinstance(it, dict):
            if "t" not in it:
                raise LabelError(f"{what}: entry {it!r} needs 't'")
            t = parse_time(it["t"], fps)
            span = it.get("span")
            lo, hi = (parse_time(span[0], fps), parse_time(span[1], fps)) if span else (t, t)
            if not lo <= t <= hi:
                raise LabelError(f"{what}: t={t} is outside its span [{lo}, {hi}]")
            out.append(LabelPoint(t, lo, hi, it.get("kind"), it.get("note")))
        else:
            t = parse_time(it, fps)
            out.append(LabelPoint(t, t, t))
    return sorted(out, key=lambda p: p.t)


def load_labels(path: Path) -> Labels:
    try:
        d = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise LabelError(f"{path}: not valid YAML ({exc})") from exc
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise LabelError(f"{path}: expected `format: {FORMAT}`")
    media = dict(d.get("media") or {})
    fps = float(media["fps"]) if media.get("fps") else None
    regions = None
    if "regions" in d:
        regions = [
            LabelRegion(str(r["kind"]), parse_time(r["start"], fps), parse_time(r["end"], fps))
            for r in d["regions"] or []
        ]
    ignore = [(parse_time(a, fps), parse_time(b, fps)) for a, b in d.get("ignore") or []]
    return Labels(
        media=media,
        tolerance_s=float(d.get("tolerance_s", 1.0)),
        shots=_points(d["shots"], fps, "shots") if "shots" in d else None,
        scenes=_points(d["scenes"], fps, "scenes") if "scenes" in d else None,
        regions=regions,
        ignore=ignore,
        meta={k: d.get(k) for k in ("labeler", "date", "method", "notes") if d.get(k)},
    )


@dataclass
class BoundaryScore:
    tolerance_s: float
    n_pred: int
    n_true: int
    tp: int
    precision: float
    recall: float
    f1: float
    mean_abs_offset_s: float | None
    matches: list[tuple[float, float]]  # (pred, label t)
    false_positives: list[float]
    misses: list[float]


def _ignored(t: float, ignore: Sequence[tuple[float, float]]) -> bool:
    return any(a <= t <= b for a, b in ignore)


def score_boundaries(
    pred: Sequence[float],
    truth: Sequence[LabelPoint],
    tolerance_s: float,
    ignore: Sequence[tuple[float, float]] = (),
) -> BoundaryScore:
    p = sorted(t for t in pred if not _ignored(t, ignore))
    g = [x for x in truth if not _ignored(x.t, ignore)]
    pairs = []
    for i, pt in enumerate(p):
        for j, lab in enumerate(g):
            d = 0.0 if lab.lo <= pt <= lab.hi else min(abs(pt - lab.lo), abs(pt - lab.hi))
            if d <= tolerance_s + 1e-9:
                pairs.append((d, abs(pt - lab.t), i, j))
    pairs.sort()
    used_p: set[int] = set()
    used_g: set[int] = set()
    matches: list[tuple[float, float]] = []
    offsets = []
    for _d, off, i, j in pairs:
        if i in used_p or j in used_g:
            continue
        used_p.add(i)
        used_g.add(j)
        matches.append((p[i], g[j].t))
        offsets.append(off)
    tp = len(matches)
    prec = tp / len(p) if p else (1.0 if not g else 0.0)
    rec = tp / len(g) if g else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return BoundaryScore(
        tolerance_s=tolerance_s,
        n_pred=len(p),
        n_true=len(g),
        tp=tp,
        precision=round(prec, 4),
        recall=round(rec, 4),
        f1=round(f1, 4),
        mean_abs_offset_s=round(sum(offsets) / len(offsets), 3) if offsets else None,
        matches=sorted(matches),
        false_positives=[p[i] for i in range(len(p)) if i not in used_p],
        misses=[g[j].t for j in range(len(g)) if j not in used_g],
    )


def region_iou(pred: Sequence[LabelRegion], truth: Sequence[LabelRegion]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for r in truth:
        best = 0.0
        hit = None
        for q in pred:
            if q.kind != r.kind:
                continue
            inter = max(0.0, min(r.end_s, q.end_s) - max(r.start_s, q.start_s))
            union = max(r.end_s, q.end_s) - min(r.start_s, q.start_s)
            iou = inter / union if union > 0 else 0.0
            if iou > best:
                best, hit = iou, q
        out[f"{r.kind}@{r.start_s:g}"] = {
            "iou": round(best, 3),
            "label": [r.start_s, r.end_s],
            "pred": [hit.start_s, hit.end_s] if hit else None,
        }
    extra = [q for q in pred if not any(q.kind == r.kind for r in truth)]
    if extra:
        out["unlabelled_predictions"] = [[q.kind, q.start_s, q.end_s] for q in extra]
    return out


def evaluate(
    labels: Labels,
    shot_bounds: Sequence[float] | None,
    scene_bounds: Sequence[float] | None,
    regions: Sequence[LabelRegion] | None,
    tolerance_s: float | None = None,
) -> dict[str, Any]:
    tol = labels.tolerance_s if tolerance_s is None else tolerance_s
    report: dict[str, Any] = {"tolerance_s": tol, "media": labels.media, **labels.meta}
    if labels.shots is not None and shot_bounds is not None:
        report["shots"] = vars(score_boundaries(shot_bounds, labels.shots, tol, labels.ignore))
    if labels.scenes is not None and scene_bounds is not None:
        report["scenes"] = vars(score_boundaries(scene_bounds, labels.scenes, tol, labels.ignore))
    if labels.regions is not None and regions is not None:
        report["regions"] = region_iou(regions, labels.regions)
    return report
