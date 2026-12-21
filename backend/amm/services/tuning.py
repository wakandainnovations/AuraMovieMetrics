"""The weight tuner (P18, PLAN.md §6.3 / §7.4): refits fusion and audience-model weights on the
social validation and human annotation targets, as versioned proposals.

Kinds (social.yaml `tune.kinds`):

- `scene_emotion`: the headline scene emotion score's fusion weights (audience.yaml
  `scores.emotion`: induced intensity, engagement p90, reaction peak).
- `audience_stimulus`: the Virtual Audience stimulus weights (profiles.yaml
  `audience_model.stimulus`), refitted on per-scene means of each stimulus feature
  (`audience/steps.parquet` `f_*` columns) through the same power mean (p = 2).
- `rating`: the movie rating component weights (scorecard.yaml), across films.

Targets per scene: observed approval and buzz (validation), and human ratings (annotations
`scene_emotion` / `rating` 1-5, and `scene_score` corrections of `emotion`), weighted
`annotation_weight`. The fit maximises a smooth rank objective (Pearson of the prediction with
each target's ranks) with an L2 pull towards the current weights, inside a x/÷ `max_weight_ratio`
box. Leave-one-out Spearman before/after is the report; a proposal "improves" only if it gains
`accept_gain`. Nothing edits the YAML: a version is *activated*, which writes
`$AMM_DATA_DIR/tuning/active.json`; the stages read it (`active_weights`) and its hash is in
their fingerprints, so activating (or rolling back) re-runs exactly them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from amm.core.config import get_settings

ACTIVE_FILE = "tuning/active.json"


# --------------------------------------------------------------------------------------------
# The active overlay
# --------------------------------------------------------------------------------------------
def active_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().amm_data_dir) / ACTIVE_FILE


def active_doc(data_dir: Path | None = None) -> dict[str, Any]:
    p = active_path(data_dir)
    try:
        doc: dict[str, Any] = json.loads(p.read_text())
        return doc
    except (OSError, json.JSONDecodeError):
        return {}


def active_weights(kind: str, data_dir: Path | None = None) -> dict[str, float] | None:
    ent = active_doc(data_dir).get(kind)
    if not isinstance(ent, dict) or not isinstance(ent.get("weights"), dict):
        return None
    return {str(k): float(v) for k, v in ent["weights"].items()}


def active_version(kind: str, data_dir: Path | None = None) -> str | None:
    ent = active_doc(data_dir).get(kind)
    return str(ent["version"]) if isinstance(ent, dict) and ent.get("version") else None


def active_hash(kind: str, data_dir: Path | None = None) -> str:
    ent = active_doc(data_dir).get(kind)
    if not ent:
        return "baseline"
    return hashlib.sha256(json.dumps(ent, sort_keys=True).encode()).hexdigest()[:12]


def write_active(
    kind: str, version: str | None, weights: dict[str, float] | None, data_dir: Path | None = None
) -> None:
    p = active_path(data_dir)
    doc = active_doc(data_dir)
    if version is None or weights is None:
        doc.pop(kind, None)
    else:
        doc[kind] = {"version": version, "weights": weights}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True))
    tmp.replace(p)


# --------------------------------------------------------------------------------------------
# Fitting
# --------------------------------------------------------------------------------------------
@dataclass
class Sample:
    key: str  # "<movie id>:scene:<id>"
    features: dict[str, float | None]  # 0..1 each, None = missing
    targets: dict[str, float]  # target kind → value


Model = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]


def weighted_mean_model(F: np.ndarray, M: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Σ w·f / Σ w over the available features (the scene emotion score)."""
    ww = M * w
    out: np.ndarray = (F * ww).sum(1) / np.maximum(ww.sum(1), 1e-9)
    return out


def power_mean_model(F: np.ndarray, M: np.ndarray, w: np.ndarray) -> np.ndarray:
    """sqrt(Σ w·f² / Σ w): the audience stimulus power mean (p = 2)."""
    ww = M * w
    out: np.ndarray = np.sqrt((F**2 * ww).sum(1) / np.maximum(ww.sum(1), 1e-9))
    return out


def _ranks(y: np.ndarray) -> np.ndarray:
    from scipy.stats import rankdata

    out: np.ndarray = rankdata(y) / len(y)
    return out


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 3 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def _spearman(a: Sequence[float], b: Sequence[float]) -> float | None:
    from scipy.stats import spearmanr

    if len(a) < 3 or np.ptp(a) == 0 or np.ptp(b) == 0:
        return None
    return round(float(spearmanr(a, b)[0]), 3)


def _matrix(samples: Sequence[Sample], names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    F = np.zeros((len(samples), len(names)))
    M = np.zeros_like(F)
    for i, s in enumerate(samples):
        for j, n in enumerate(names):
            v = s.features.get(n)
            if v is not None and np.isfinite(v):
                F[i, j] = float(v)
                M[i, j] = 1.0
    return F, M


def fit_weights(
    samples: Sequence[Sample],
    baseline: dict[str, float],
    model: Model,
    *,
    target_weights: dict[str, float],
    l2: float,
    max_ratio: float,
) -> dict[str, float]:
    """Weights (same keys as `baseline`, same total) maximising Σ_t wt · corr(pred, ranks(y_t))
    - l2 · Σ log(w / w0)², with log-weights boxed to ± log(max_ratio)."""
    from scipy.optimize import minimize

    names = [k for k, v in baseline.items() if v > 0]
    F, M = _matrix(samples, names)
    w0 = np.array([baseline[n] for n in names], float)
    tgts: list[tuple[np.ndarray, np.ndarray, float]] = []
    for t, wt in target_weights.items():
        idx = np.array([i for i, s in enumerate(samples) if t in s.targets])
        if len(idx) >= 3:
            y = np.array([samples[i].targets[t] for i in idx])
            if np.ptp(y) > 0:
                tgts.append((idx, _ranks(y), wt))
    if not tgts:
        return dict(baseline)
    lim = float(np.log(max_ratio))

    def loss(z: np.ndarray) -> float:
        z = np.clip(z, -lim, lim)
        w = w0 * np.exp(z)
        p = model(F, M, w)
        obj = sum(wt * _pearson(p[idx], r) for idx, r, wt in tgts) / sum(wt for *_, wt in tgts)
        return -obj + l2 * float(np.sum(z**2)) / len(z)

    best = minimize(
        loss,
        np.zeros(len(names)),
        method="Nelder-Mead",
        options={"maxiter": 600 * len(names), "xatol": 1e-3, "fatol": 1e-5},
    )
    z = np.clip(best.x, -lim, lim)
    w = w0 * np.exp(z)
    w *= w0.sum() / max(w.sum(), 1e-12)
    out = dict(baseline)
    for n, v in zip(names, w, strict=True):
        out[n] = round(float(v), 3)
    return out


def evaluate(samples: Sequence[Sample], weights: dict[str, float], model: Model) -> dict[str, Any]:
    names = [k for k, v in weights.items() if v > 0]
    F, M = _matrix(samples, names)
    p = model(F, M, np.array([weights[n] for n in names], float))
    out: dict[str, Any] = {}
    for t in sorted({t for s in samples for t in s.targets}):
        idx = [i for i, s in enumerate(samples) if t in s.targets]
        out[t] = {
            "n": len(idx),
            "spearman": _spearman([p[i] for i in idx], [samples[i].targets[t] for i in idx]),
        }
    return out


def loo(
    samples: Sequence[Sample], baseline: dict[str, float], model: Model, **fit_kw: Any
) -> dict[str, Any]:
    """Held-out predictions: leave-one-out up to 10 samples, else 10 interleaved folds. Each
    sample is predicted with weights fitted without it; Spearman per target of those."""
    names = [k for k, v in baseline.items() if v > 0]
    preds = np.zeros(len(samples))
    folds = min(len(samples), 10)
    for k in range(folds):
        held = [i for i in range(len(samples)) if i % folds == k]
        rest = [s for j, s in enumerate(samples) if j % folds != k]
        w = fit_weights(rest, baseline, model, **fit_kw)
        F, M = _matrix([samples[i] for i in held], names)
        preds[held] = model(F, M, np.array([w[n] for n in names], float))
    out: dict[str, Any] = {}
    for t in sorted({t for s in samples for t in s.targets}):
        idx = [i for i, s in enumerate(samples) if t in s.targets]
        out[t] = {
            "n": len(idx),
            "spearman": _spearman([preds[i] for i in idx], [samples[i].targets[t] for i in idx]),
        }
    return out


def mean_rho(ev: dict[str, Any], target_weights: dict[str, float]) -> float | None:
    acc = w = 0.0
    for t, r in ev.items():
        if r.get("spearman") is not None and t in target_weights:
            acc += target_weights[t] * float(r["spearman"])
            w += target_weights[t]
    return round(acc / w, 3) if w > 0 else None


def propose(
    kind: str,
    samples: Sequence[Sample],
    baseline: dict[str, float],
    model: Model,
    *,
    target_weights: dict[str, float],
    l2: float,
    max_ratio: float,
    accept_gain: float,
    min_samples: int,
) -> dict[str, Any]:
    """A proposal: fitted weights and the before/after report (in-sample and leave-one-out)."""
    n = len(samples)
    report: dict[str, Any] = {"kind": kind, "n_samples": n, "target_weights": target_weights}
    if n < min_samples:
        return report | {
            "status": "insufficient",
            "weights": dict(baseline),
            "rationale": f"{n} samples; needs {min_samples}",
        }
    kw: dict[str, Any] = {"target_weights": target_weights, "l2": l2, "max_ratio": max_ratio}
    w = fit_weights(samples, baseline, model, **kw)
    before, after = evaluate(samples, baseline, model), evaluate(samples, w, model)
    loo_after = loo(samples, baseline, model, **kw)
    b, a = mean_rho(before, target_weights), mean_rho(loo_after, target_weights)
    gain = None if a is None or b is None else round(a - b, 3)
    better = gain is not None and gain >= accept_gain
    changes = {
        k: {"from": baseline[k], "to": w[k]} for k in baseline if abs(w[k] - baseline[k]) > 1e-3
    }
    return report | {
        "status": "improves" if better else "no_gain",
        "weights": w,
        "baseline": dict(baseline),
        "changes": changes,
        "before": {"in_sample": before, "mean_rho": b},
        "after": {
            "in_sample": after,
            "loo": loo_after,
            "mean_rho_loo": a,
            "mean_rho_in_sample": mean_rho(after, target_weights),
        },
        "gain_loo": gain,
        "rationale": (
            f"leave-one-out mean rho {b} → {a} ({'+' if gain >= 0 else ''}{gain}) on {n} samples"
            if gain is not None
            else "no correlation to compare"
        ),
    }
