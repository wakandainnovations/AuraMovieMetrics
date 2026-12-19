"""Scene grouping: shots → scenes, with explainable boundary scores and human corrections.

Pipeline (the `scenes` stage calls `plan_scenes`, then `apply_edits` + `persist_scenes`; the API's
split/merge calls `rederive`, which repeats the last two steps on the saved plan):

1. **Signals.** Every boundary between shot *i* and *i+1* gets a discontinuity score in [0, 1] from
   each registered signal provider (`@scene_signal`). Built in:
   * `visual`: SigLIP shot embeddings. A shot *links* to any of the next `link_window` shots that
     start within `link_window_s` (catches shot/reverse-shot A-B-A-B). A boundary's
     discontinuity is 1 - the strongest link that crosses it, normalised per film between the
     `visual_q_lo` and `visual_q_hi` quantiles.
   * `transition`: fades, dissolves and black gaps (from the shots stage).
   * `audio` (P06) and `transcript` (P07) are **hooks**. They read a per-second feature parquet
     that an upstream stage advertises as `outputs.scene_features.{audio|transcript}` and score
     the change across each boundary (`window_discontinuity`). Until such a stage exists (and is
     added to `ScenesStage.depends_on`), they return None and their weight drops out.
2. **Score** = Σ wₖ·sₖ / Σ wₖ over the available signals (weights in `profiles.yaml`).
3. **Select.** Forced boundaries (credits regions) go first. Then, strongest first, a boundary is
   accepted if its score ≥ `threshold` and neither neighbouring scene would get shorter than
   `min_scene_s`. Scenes longer than `max_scene_s` are split at their strongest internal boundary.
4. **Refine.** `refine_scenes`: refiners named in config run in order (`@scene_refiner`). P13 adds
   an LLM merge/split reviewer here.
5. **Human edits** (annotations `target_type=scene, field=boundary`) apply last, in order: a
   split adds a boundary (snapped to a shot boundary within `snap_s`), a merge removes the
   nearest one. Humans always win.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict

PLAN_JSON = "scenes/plan.json"
REFINEMENTS_JSON = "scenes/refinements.json"  # P13 refine_scenes: LLM merges/splits
EDIT_TARGET = "scene"
EDIT_FIELD = "boundary"


# --------------------------------------------------------------------------------------------
# Config (the `scenes` stage's config model; values live in profiles.yaml)
# --------------------------------------------------------------------------------------------
class ScenesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    weights: dict[str, float]
    link_window: int
    link_window_s: float
    visual_q_lo: float
    visual_q_hi: float
    transition_scores: dict[str, float]
    dark_gap_luma: float
    threshold: float
    min_scene_s: float
    max_scene_s: float
    credits_force_boundaries: bool
    snap_s: float
    refiners: list[str]
    feature_window_s: float = 10.0  # audio/transcript hooks: seconds compared on each side


# --------------------------------------------------------------------------------------------
# Inputs, plan, registries
# --------------------------------------------------------------------------------------------
@dataclass
class SceneInputs:
    shots: list[dict[str, Any]]  # shots.json entries (idx, start_s, end_s, transition_in, stats…)
    shot_mean: np.ndarray | None  # [n_shots, dim] normalised shot embeddings
    regions: list[dict[str, Any]]  # {kind, start_s, end_s, confidence}
    upstream: dict[str, dict[str, Any]]
    movie_dir: Path
    duration: float

    @property
    def bounds(self) -> np.ndarray:
        """Shot boundary times (start of shots 1..n-1)."""
        return np.asarray([float(s["start_s"]) for s in self.shots[1:]], dtype=np.float64)


@dataclass
class SignalResult:
    values: np.ndarray  # [n_shots - 1] in [0, 1], 1 = strong discontinuity
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Choice:
    t: float
    confidence: float
    source: str  # auto | region | refined:<name> | human | max_split
    rationale: str
    signals: dict[str, float] = field(default_factory=dict)
    shot_idx: int | None = None  # first shot after the boundary, when on a shot boundary


@dataclass
class ScenePlan:
    duration: float
    bounds: list[float]
    scores: list[float]
    signals: dict[str, list[float]]
    weights: dict[str, float]
    chosen: list[Choice]
    config: dict[str, Any]
    unavailable: dict[str, str] = field(default_factory=dict)  # signal → why

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["chosen"] = [asdict(c) for c in self.chosen]
        return d

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> ScenePlan:
        return cls(
            duration=float(d["duration"]),
            bounds=[float(x) for x in d["bounds"]],
            scores=[float(x) for x in d["scores"]],
            signals={k: [float(x) for x in v] for k, v in d["signals"].items()},
            weights={k: float(v) for k, v in d["weights"].items()},
            chosen=[Choice(**c) for c in d["chosen"]],
            config=dict(d["config"]),
            unavailable=dict(d.get("unavailable", {})),
        )


SignalFn = Callable[[SceneInputs, ScenesConfig], "SignalResult | str"]
RefinerFn = Callable[[ScenePlan, SceneInputs, ScenesConfig], ScenePlan]
SIGNALS: dict[str, SignalFn] = {}
REFINERS: dict[str, RefinerFn] = {}


def scene_signal(name: str) -> Callable[[SignalFn], SignalFn]:
    """Register a boundary signal. Return a SignalResult, or a string saying why it is
    unavailable (then its weight is dropped). Its weight is `scenes.weights.<name>`."""

    def deco(fn: SignalFn) -> SignalFn:
        SIGNALS[name] = fn
        return fn

    return deco


def scene_refiner(name: str) -> Callable[[RefinerFn], RefinerFn]:
    """Register a `refine_scenes` step (enable it by listing its name in `scenes.refiners`).
    A refiner gets the plan after automatic selection and returns a new plan. It may add, move or
    drop `chosen` boundaries, and should set `source="refined:<name>"` and a rationale on what it
    changes. Human edits are applied after all refiners."""

    def deco(fn: RefinerFn) -> RefinerFn:
        REFINERS[name] = fn
        return fn

    return deco


# --------------------------------------------------------------------------------------------
# Built-in signals
# --------------------------------------------------------------------------------------------
def link_similarity(
    emb: np.ndarray, starts: np.ndarray, ends: np.ndarray, window: int, window_s: float
) -> np.ndarray:
    """For each boundary b (between shot b and b+1): the strongest cosine similarity between any
    shot p ≤ b and q > b with q - p ≤ window and start[q] - end[p] ≤ window_s."""
    n = len(emb)
    out = np.full(max(0, n - 1), -1.0, dtype=np.float64)
    if n < 2:
        return out
    for p in range(n - 1):
        for q in range(p + 1, min(n, p + window + 1)):
            if starts[q] - ends[p] > window_s and q > p + 1:
                break
            sim = float(np.dot(emb[p], emb[q]))
            # the link (p, q) crosses boundaries p .. q-1
            seg = out[p:q]
            np.maximum(seg, sim, out=seg)
    return out


def quantile_normalise(x: np.ndarray, q_lo: float, q_hi: float) -> np.ndarray:
    if len(x) == 0:
        return x
    lo, hi = float(np.quantile(x, q_lo)), float(np.quantile(x, q_hi))
    if hi - lo < 1e-6:
        return np.zeros_like(x)
    return np.clip((x - lo) / (hi - lo), 0.0, 1.0)


@scene_signal("visual")
def visual_signal(inp: SceneInputs, cfg: ScenesConfig) -> SignalResult | str:
    if inp.shot_mean is None or len(inp.shot_mean) != len(inp.shots):
        return "no shot embeddings"
    starts = np.asarray([s["start_s"] for s in inp.shots], dtype=np.float64)
    ends = np.asarray([s["end_s"] for s in inp.shots], dtype=np.float64)
    sim = link_similarity(inp.shot_mean, starts, ends, cfg.link_window, cfg.link_window_s)
    disc = 1.0 - sim
    return SignalResult(
        quantile_normalise(disc, cfg.visual_q_lo, cfg.visual_q_hi),
        {"link_sim": [round(float(x), 4) for x in sim]},
    )


@scene_signal("transition")
def transition_signal(inp: SceneInputs, cfg: ScenesConfig) -> SignalResult | str:
    n = len(inp.shots)
    v = np.zeros(max(0, n - 1), dtype=np.float64)
    ts = cfg.transition_scores
    for b in range(n - 1):
        nxt = inp.shots[b + 1]
        v[b] = float(ts.get(str(nxt.get("transition_in")), 0.0))
        for side in (inp.shots[b], nxt):
            luma = (side.get("stats") or {}).get("luma")
            if luma is not None and luma < cfg.dark_gap_luma:
                v[b] = max(v[b], float(ts.get("dark_gap", 0.0)))
    return SignalResult(v)


def window_discontinuity(
    t: np.ndarray, x: np.ndarray, boundaries: np.ndarray, window_s: float
) -> np.ndarray:
    """Cosine distance between the mean feature vector in [b - w, b) and in [b, b + w), mapped to
    [0, 1]. NaN (no data on a side) becomes 0. `x` is [n_samples, n_features]."""
    out = np.zeros(len(boundaries), dtype=np.float64)
    if len(t) == 0:
        return out
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    c = np.vstack([np.zeros((1, x.shape[1])), np.cumsum(x, axis=0)])
    for i, b in enumerate(boundaries):
        lo, mid, hi = np.searchsorted(t, [b - window_s, b, b + window_s])
        if mid - lo == 0 or hi - mid == 0:
            continue
        left = (c[mid] - c[lo]) / (mid - lo)
        right = (c[hi] - c[mid]) / (hi - mid)
        den = float(np.linalg.norm(left) * np.linalg.norm(right))
        if den < 1e-12:
            continue
        out[i] = float(np.clip((1.0 - float(np.dot(left, right)) / den), 0.0, 1.0))
    return out


def _feature_signal(kind: str, inp: SceneInputs, cfg: ScenesConfig) -> SignalResult | str:
    import pyarrow.parquet as pq

    from amm.core.storage import UnsafePathError, safe_child

    for stage, out in inp.upstream.items():
        rel = (out.get("scene_features") or {}).get(kind)
        if not rel:
            continue
        try:
            path = safe_child(inp.movie_dir, rel)
        except UnsafePathError:
            continue
        if not path.is_file():
            continue
        table = pq.read_table(path)
        cols = [c for c in table.column_names if c != "t"]
        t = np.asarray(table.column("t").to_numpy(), dtype=np.float64)
        x = np.stack([np.asarray(table.column(c).to_numpy(), dtype=np.float64) for c in cols], 1)
        v = window_discontinuity(t, x, inp.bounds, cfg.feature_window_s)
        return SignalResult(quantile_normalise(v, 0.5, 0.97), {"source": f"{stage}:{rel}"})
    phase = {"audio": "P06", "transcript": "P07"}.get(kind, "a later prompt")
    return f"no {kind} scene features yet ({phase})"


@scene_signal("audio")
def audio_signal(inp: SceneInputs, cfg: ScenesConfig) -> SignalResult | str:
    """Hook for P06: audio continuity (music/ambience change across the boundary)."""
    return _feature_signal("audio", inp, cfg)


@scene_signal("transcript")
def transcript_signal(inp: SceneInputs, cfg: ScenesConfig) -> SignalResult | str:
    """Hook for P07: transcript continuity (speaker/topic change across the boundary)."""
    return _feature_signal("transcript", inp, cfg)


# --------------------------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------------------------
def _snap(t: float, bounds: np.ndarray, snap_s: float) -> tuple[float, int | None]:
    if len(bounds):
        i = int(np.argmin(np.abs(bounds - t)))
        if abs(bounds[i] - t) <= snap_s:
            return float(bounds[i]), i + 1
    return float(t), None


def _rationale(signals: dict[str, float], weights: dict[str, float], extra: str = "") -> str:
    parts = sorted(signals.items(), key=lambda kv: -kv[1] * weights.get(kv[0], 0.0))
    text = ", ".join(f"{k} {v:.2f}" for k, v in parts if weights.get(k, 0.0) > 0)
    return f"{extra}{'; ' if extra and text else ''}{text}"


def select_boundaries(
    bounds: np.ndarray,
    scores: np.ndarray,
    duration: float,
    forced: Sequence[float],
    threshold: float,
    min_scene_s: float,
    max_scene_s: float,
) -> list[tuple[float, str]]:
    """(time, reason) for each chosen boundary, sorted. reason: forced | auto | max_split."""
    chosen: dict[float, str] = {round(float(f), 4): "forced" for f in forced if 0 < f < duration}

    def fits(t: float) -> bool:
        edges = sorted([0.0, duration, *chosen])
        i = int(np.searchsorted(edges, t))
        return t - edges[i - 1] >= min_scene_s and edges[i] - t >= min_scene_s

    order = np.argsort(-scores, kind="stable")
    for i in order:
        t = round(float(bounds[i]), 4)
        if scores[i] < threshold:
            break
        if t not in chosen and fits(t):
            chosen[t] = "auto"

    # long scenes: split at the strongest internal boundary that respects min_scene_s
    changed = True
    while changed:
        changed = False
        edges = sorted([0.0, duration, *chosen])
        for a, b in itertools.pairwise(edges):
            if b - a <= max_scene_s:
                continue
            inside = [(scores[i], round(float(bounds[i]), 4)) for i in range(len(bounds))
                      if a + min_scene_s <= bounds[i] <= b - min_scene_s]  # fmt: skip
            if inside:
                _, t = max(inside)
                chosen[t] = "max_split"
                changed = True
                break
    return sorted(chosen.items())


def plan_scenes(inp: SceneInputs, cfg: ScenesConfig) -> ScenePlan:
    n = len(inp.shots)
    bounds = inp.bounds
    signals: dict[str, np.ndarray] = {}
    unavailable: dict[str, str] = {}
    for name, fn in SIGNALS.items():
        w = cfg.weights.get(name, 0.0)
        if w <= 0:
            continue
        res = fn(inp, cfg)
        if isinstance(res, str):
            unavailable[name] = res
        else:
            signals[name] = np.asarray(res.values, dtype=np.float64)
    used = {k: cfg.weights[k] for k in signals}
    total_w = sum(used.values())
    scores = np.zeros(max(0, n - 1), dtype=np.float64)
    if total_w > 0:
        for k, v in signals.items():
            scores += used[k] * v
        scores /= total_w

    forced: list[float] = []
    region_at: dict[float, str] = {}
    if cfg.credits_force_boundaries:
        for r in inp.regions:
            for edge in (float(r["start_s"]), float(r["end_s"])):
                if 0 < edge < inp.duration:
                    t, _ = _snap(edge, bounds, cfg.snap_s)
                    forced.append(t)
                    region_at[round(t, 4)] = str(r["kind"])
    picked = select_boundaries(
        bounds, scores, inp.duration, forced, cfg.threshold, cfg.min_scene_s, cfg.max_scene_s
    )
    chosen: list[Choice] = []
    for t, reason in picked:
        idx = int(np.argmin(np.abs(bounds - t))) if len(bounds) else -1
        on_shot = idx >= 0 and abs(bounds[idx] - t) < 1e-3
        sig = {k: round(float(v[idx]), 3) for k, v in signals.items()} if on_shot else {}
        score = float(scores[idx]) if on_shot else 0.0
        if reason == "forced":
            kind = region_at.get(round(t, 4), "region")
            chosen.append(Choice(t, 1.0, "region", f"{kind.replace('_', ' ')} edge", sig,
                                 idx + 1 if on_shot else None))  # fmt: skip
        else:
            extra = "longest-scene split" if reason == "max_split" else ""
            chosen.append(Choice(t, round(score, 3), "auto" if reason == "auto" else "max_split",
                                 _rationale(sig, used, extra), sig, idx + 1))  # fmt: skip
    plan = ScenePlan(
        duration=inp.duration,
        bounds=[round(float(b), 4) for b in bounds],
        scores=[round(float(s), 4) for s in scores],
        signals={k: [round(float(x), 4) for x in v] for k, v in signals.items()},
        weights=used,
        chosen=chosen,
        config=cfg.model_dump(),
        unavailable=unavailable,
    )
    return refine_scenes(plan, inp, cfg)


def refine_scenes(plan: ScenePlan, inp: SceneInputs, cfg: ScenesConfig) -> ScenePlan:
    """Extension point: run the configured refiners (P13: LLM merge/split review)."""
    for name in cfg.refiners:
        fn = REFINERS.get(name)
        if fn is None:
            raise ValueError(f"unknown scene refiner {name!r} (registered: {sorted(REFINERS)})")
        plan = fn(plan, inp, cfg)
    return plan


# --------------------------------------------------------------------------------------------
# P13 refinements (LLM merges/splits, saved by the refine_scenes stage)
# --------------------------------------------------------------------------------------------
def plan_key(plan: ScenePlan) -> str:
    """Identifies the automatic plan a refinements file was made for."""
    import hashlib

    blob = json.dumps([[round(c.t, 3), c.source] for c in plan.chosen] + [len(plan.bounds)])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def load_refinements(movie_dir: Path, plan: ScenePlan) -> list[dict[str, Any]]:
    """The applied LLM refinements for this plan ([] when none, or made for another plan)."""
    f = movie_dir / REFINEMENTS_JSON
    if not f.is_file():
        return []
    try:
        data = json.loads(f.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if data.get("plan_key") != plan_key(plan):
        return []
    return [r for r in data.get("applied", []) if r.get("op") in ("merge", "split")]


def apply_refinements(plan: ScenePlan, refinements: Sequence[dict[str, Any]]) -> ScenePlan:
    """A copy of the plan with LLM merges (boundary removed) and splits (boundary added, source
    `refined:llm`). Region and human boundaries are never touched here."""
    if not refinements:
        return plan
    bounds = np.asarray(plan.bounds, dtype=np.float64)
    chosen = {round(c.t, 4): c for c in plan.chosen}
    for r in refinements:
        t = round(float(r["t"]), 4)
        if r["op"] == "merge":
            c = chosen.get(t)
            if c is not None and c.source in ("auto", "max_split"):
                del chosen[t]
        elif r["op"] == "split" and t not in chosen and len(bounds):
            i = int(np.argmin(np.abs(bounds - t)))
            sig = {k: v[i] for k, v in plan.signals.items()}
            chosen[t] = Choice(t, round(float(r.get("confidence", 0.0)), 3), "refined:llm",
                               f"LLM split: {r.get('why', '')}".strip(), sig, i + 1)  # fmt: skip
    out = ScenePlan.from_json(plan.to_json())
    out.chosen = sorted(chosen.values(), key=lambda c: c.t)
    return out


# --------------------------------------------------------------------------------------------
# Human edits
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Edit:
    id: int
    op: str  # split | merge
    at_s: float
    note: str | None = None


@dataclass
class EditOutcome:
    edit_id: int
    op: str
    requested_s: float
    applied_s: float | None  # None: nothing to merge near there
    snapped: bool


def apply_edits(
    plan: ScenePlan, edits: Sequence[Edit], snap_s: float | None = None
) -> tuple[list[Choice], list[EditOutcome]]:
    """The plan's boundaries with human splits/merges applied in order."""
    snap = float(plan.config.get("snap_s", 1.0) if snap_s is None else snap_s)
    bounds = np.asarray(plan.bounds, dtype=np.float64)
    current = {round(c.t, 4): c for c in plan.chosen}
    outcomes: list[EditOutcome] = []
    for e in edits:
        if e.op == "split":
            t, shot = _snap(e.at_s, bounds, snap)
            t = round(t, 4)
            if 0 < t < plan.duration:
                i = shot - 1 if shot is not None else None
                sig = {k: v[i] for k, v in plan.signals.items()} if i is not None else {}
                why = "split by an editor" + ("" if shot is not None else " (inside a shot)")
                current[t] = Choice(t, 1.0, "human", why, sig, shot)
                outcomes.append(EditOutcome(e.id, e.op, e.at_s, t, shot is not None))
            else:
                outcomes.append(EditOutcome(e.id, e.op, e.at_s, None, False))
        elif e.op == "merge":
            if current:
                ts = np.asarray(sorted(current))
                j = int(np.argmin(np.abs(ts - e.at_s)))
                if abs(ts[j] - e.at_s) <= max(snap, 0.5):
                    t = float(ts[j])
                    del current[round(t, 4)]
                    outcomes.append(EditOutcome(e.id, e.op, e.at_s, t, True))
                    continue
            outcomes.append(EditOutcome(e.id, e.op, e.at_s, None, False))
    return sorted(current.values(), key=lambda c: c.t), outcomes


# --------------------------------------------------------------------------------------------
# Scenes from boundaries
# --------------------------------------------------------------------------------------------
@dataclass
class SceneRow:
    idx: int
    start_s: float
    end_s: float
    shot_idx: list[int]
    confidence: float
    source: str
    boundary: dict[str, Any]
    region: str | None


def build_scenes(
    choices: Sequence[Choice],
    shots: Sequence[dict[str, Any]],
    duration: float,
    regions: Sequence[dict[str, Any]],
) -> list[SceneRow]:
    edges = [0.0, *(c.t for c in choices), duration]
    starts = [None, *choices]
    out: list[SceneRow] = []
    for i, (a, b) in enumerate(itertools.pairwise(edges)):
        if b - a <= 1e-6:
            continue
        inside = [int(s["idx"]) for s in shots if float(s["end_s"]) > a + 1e-6
                  and float(s["start_s"]) < b - 1e-6]  # fmt: skip
        region = None
        for r in regions:
            ov = min(b, float(r["end_s"])) - max(a, float(r["start_s"]))
            if ov > 0.5 * (b - a):
                region = str(r["kind"])
        c = starts[i]
        boundary = (
            {"t": round(a, 4), "source": "start", "rationale": "start of the film", "signals": {}}
            if c is None
            else {
                "t": round(c.t, 4),
                "source": c.source,
                "rationale": c.rationale,
                "signals": c.signals,
                "confidence": c.confidence,
            }
        )
        out.append(
            SceneRow(
                idx=len(out),
                start_s=round(a, 4),
                end_s=round(b, 4),
                shot_idx=inside,
                confidence=1.0 if c is None else round(float(c.confidence), 4),
                source="auto"
                if c is None
                else (
                    "human"
                    if c.source == "human"
                    else ("refined" if c.source.startswith("refined") else "auto")
                ),
                boundary=boundary,
                region=region,
            )
        )
    return out


# Columns later stages fill per scene: kept when a scene's span is unchanged by a re-derive.
_KEEP = (
    "location", "time_of_day", "scene_types", "genre_mix", "summary", "llm_analysis",
    "expressed_emotion", "audience_emotion", "engagement", "scores", "human_feedback", "visual",
)  # fmt: skip


def persist_scenes(session: Any, movie_id: int, rows: Sequence[SceneRow]) -> int:
    from sqlalchemy import delete, insert, select

    from amm.db.models import Scene, Shot

    shot_ids = dict(
        session.execute(select(Shot.idx, Shot.id).where(Shot.movie_id == movie_id)).all()
    )
    old = {
        (round(s.start_s, 3), round(s.end_s, 3)): s
        for s in session.scalars(select(Scene).where(Scene.movie_id == movie_id))
    }
    keep: dict[tuple[float, float], dict[str, Any]] = {
        k: {c: getattr(s, c) for c in _KEEP} for k, s in old.items()
    }
    session.execute(delete(Scene).where(Scene.movie_id == movie_id))
    values = []
    for r in rows:
        v: dict[str, Any] = {
            "movie_id": movie_id,
            "idx": r.idx,
            "start_s": r.start_s,
            "end_s": r.end_s,
            "shot_ids": [shot_ids[i] for i in r.shot_idx if i in shot_ids],
            "confidence": r.confidence,
            "boundary": r.boundary,
            "source": r.source,
            "region": r.region,
        }
        v.update(keep.get((round(r.start_s, 3), round(r.end_s, 3)), {}))
        values.append(v)
    for i in range(0, len(values), 1000):
        session.execute(insert(Scene), values[i : i + 1000])
    return len(values)


# --------------------------------------------------------------------------------------------
# Loading + re-derive (API)
# --------------------------------------------------------------------------------------------
def load_edits(session: Any, movie_id: int) -> list[Edit]:
    from sqlalchemy import select

    from amm.db.models import Annotation

    rows = session.scalars(
        select(Annotation)
        .where(
            Annotation.movie_id == movie_id,
            Annotation.target_type == EDIT_TARGET,
            Annotation.field == EDIT_FIELD,
        )
        .order_by(Annotation.id)
    )
    out = []
    for a in rows:
        nv = a.new_value or {}
        op = str(nv.get("op", ""))
        at = nv.get("at_s", a.at_s)
        if op in ("split", "merge") and at is not None and math.isfinite(float(at)):
            out.append(Edit(a.id, op, float(at), a.note))
    return out


def load_regions(session: Any, movie_id: int) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from amm.db.models import Region

    return [
        {
            "kind": r.kind,
            "start_s": r.start_s,
            "end_s": r.end_s,
            "confidence": r.confidence,
            "source": r.source,
        }
        for r in session.scalars(
            select(Region).where(Region.movie_id == movie_id).order_by(Region.start_s)
        )
    ]


class PlanMissingError(RuntimeError):
    pass


def rederive(session: Any, movie_dir: Path, movie_id: int) -> tuple[int, list[EditOutcome]]:
    """Rebuild a movie's scenes from the saved plan + all human edits (no models re-run)."""
    plan_path = movie_dir / PLAN_JSON
    shots_path = movie_dir / "shots" / "shots.json"
    if not plan_path.is_file() or not shots_path.is_file():
        raise PlanMissingError("scenes have not been computed for this movie yet")
    plan = ScenePlan.from_json(json.loads(plan_path.read_text()))
    plan = apply_refinements(plan, load_refinements(movie_dir, plan))
    shots = json.loads(shots_path.read_text())["shots"]
    choices, outcomes = apply_edits(plan, load_edits(session, movie_id))
    rows = build_scenes(choices, shots, plan.duration, load_regions(session, movie_id))
    return persist_scenes(session, movie_id, rows), outcomes
