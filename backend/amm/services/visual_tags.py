"""Zero-shot visual tags per shot (P12): keyframe image vectors x tag text vectors.

`score_shots` turns cosine similarities into per-group results using the bank's rules
(`taxonomy/visual_tags.yaml`):

* single groups: softmax over the group at `temperature`, film-prior corrected
  (p' ∝ p / mean_film(p)^alpha), top tag when share ≥ `min_share` and not a fallback;
* multi groups: SigLIP's sigmoid(scale·cos + bias) per tag, ON when p ≥ threshold and the
  logit's film z-score ≥ `min_z`.

Shots with no keyframe vector get no result (all NaN). Pure numpy: the model work happens in the
stage.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from amm.taxonomy.visual_tags import VisualTagBank


@dataclass(frozen=True)
class TagSpace:
    """The bank flattened: tag ids in bank order and their group."""

    tags: tuple[str, ...]
    groups: tuple[str, ...]

    @classmethod
    def of(cls, bank: VisualTagBank) -> TagSpace:
        tags: list[str] = []
        groups: list[str] = []
        for g, grp in bank.groups.items():
            for t in grp.tags:
                tags.append(t)
                groups.append(g)
        return cls(tuple(tags), tuple(groups))

    def cols(self, group: str) -> list[int]:
        return [i for i, g in enumerate(self.groups) if g == group]

    def prompts(self, bank: VisualTagBank) -> list[list[str]]:
        return [bank.groups[g].tags[t].prompts for t, g in zip(self.tags, self.groups, strict=True)]


def tag_matrix(prompt_vecs: Sequence[np.ndarray]) -> np.ndarray:
    """One unit vector per tag: the normalised mean of its (unit) prompt vectors."""
    out = []
    for v in prompt_vecs:
        m = np.asarray(v, np.float32).reshape(-1, np.asarray(v).shape[-1]).mean(axis=0)
        out.append(m / max(float(np.linalg.norm(m)), 1e-12))
    return np.stack(out).astype(np.float32)


def shot_cosines(emb: np.ndarray, shot_idx: np.ndarray, n_shots: int, T: np.ndarray) -> np.ndarray:
    """[n_shots, n_tags] mean cosine over each shot's keyframes (NaN rows for shots without)."""
    cos = emb.astype(np.float32) @ T.T
    out = np.full((n_shots, T.shape[0]), np.nan, np.float32)
    if len(cos):
        sums = np.zeros_like(out, dtype=np.float64)
        counts = np.bincount(shot_idx, minlength=n_shots).astype(np.float64)
        np.add.at(sums, shot_idx, cos)
        has = counts > 0
        out[has] = (sums[has] / counts[has, None]).astype(np.float32)
    return out


@dataclass
class GroupResult:
    group: str
    mode: str
    tags: list[str]
    scores: np.ndarray  # [n, k]: single → corrected shares; multi → sigmoid p
    top: list[str | None]  # single: the answer per shot (None = uncertain / no data)
    on: np.ndarray | None = None  # multi: [n, k] bool
    z: np.ndarray | None = None  # multi: [n, k] logit z-scores


def _softmax(x: np.ndarray) -> np.ndarray:
    x = x - np.nanmax(x, axis=1, keepdims=True)
    e = np.exp(x)
    return np.asarray(e / e.sum(axis=1, keepdims=True))


def score_shots(
    bank: VisualTagBank, space: TagSpace, cos: np.ndarray, scale: float, bias: float
) -> dict[str, GroupResult]:
    ok = ~np.isnan(cos).any(axis=1)
    out: dict[str, GroupResult] = {}
    for g, grp in bank.groups.items():
        cols = space.cols(g)
        tags = [space.tags[c] for c in cols]
        c = cos[:, cols].astype(np.float64)
        n, k = c.shape
        if grp.mode == "single":
            p = np.full((n, k), np.nan)
            if ok.any():
                p[ok] = _softmax(c[ok] * scale / grp.temperature)
                if grp.prior_alpha > 0:
                    prior = np.maximum(p[ok].mean(axis=0), 1e-9)
                    q = p[ok] / prior**grp.prior_alpha
                    p[ok] = q / q.sum(axis=1, keepdims=True)
            top: list[str | None] = []
            for i in range(n):
                if not ok[i]:
                    top.append(None)
                    continue
                j = int(np.argmax(p[i]))
                fallback = grp.tags[tags[j]].fallback
                top.append(None if fallback or p[i, j] < grp.min_share else tags[j])
            out[g] = GroupResult(g, "single", tags, p, top)
        else:
            logit = c * scale + bias
            p = 1.0 / (1.0 + np.exp(-logit))
            z = np.full((n, k), np.nan)
            if ok.sum() >= 2:
                mu = logit[ok].mean(axis=0)
                sd = np.maximum(logit[ok].std(axis=0), 1e-6)
                z[ok] = (logit[ok] - mu) / sd
            thr = np.array([grp.threshold_of(t) for t in tags])
            on = ok[:, None] & (p >= thr[None, :]) & (np.nan_to_num(z, nan=-9) >= grp.min_z)
            out[g] = GroupResult(g, "multi", tags, p, [None] * n, on, z)
    return out


def shot_record(res: dict[str, GroupResult], i: int, top_k: int = 3) -> dict[str, Any]:
    """The compact per-shot JSON stored in `shots.clip_tags`:
    {"single": {group: {"tag", "share", "top": [[tag, share]…]}}, "on": {tag: p}}."""
    single: dict[str, Any] = {}
    on: dict[str, float] = {}
    for g, r in res.items():
        row = r.scores[i]
        if np.isnan(row).all():
            continue
        if r.mode == "single":
            order = np.argsort(-row)[:top_k]
            single[g] = {
                "tag": r.top[i],
                "share": round(float(row[order[0]]), 4),
                "top": [[r.tags[j], round(float(row[j]), 4)] for j in order],
            }
        else:
            assert r.on is not None
            for j in np.nonzero(r.on[i])[0]:
                on[r.tags[j]] = round(float(row[j]), 4)
    return {"single": single, "on": on}


def scene_summary(
    bank: VisualTagBank,
    res: dict[str, GroupResult],
    shot_spans: Sequence[tuple[float, float]],
    scene: tuple[float, float],
) -> dict[str, Any]:
    """Duration-weighted vote of a scene's shots: the single-group answers with their share of
    the scene's time, and the multi tags ON for ≥ 1 s with their share of time."""
    a, b = scene
    w = np.array([max(0.0, min(e, b) - max(s, a)) for s, e in shot_spans])
    total = float(w.sum())
    out: dict[str, Any] = {"single": {}, "on": {}}
    if total <= 0:
        return out
    for g, r in res.items():
        if r.mode == "single":
            votes: dict[str, float] = {}
            for i in np.nonzero(w > 0)[0]:
                t = r.top[i]
                if t is not None:
                    votes[t] = votes.get(t, 0.0) + float(w[i])
            if votes:
                t, v = max(votes.items(), key=lambda x: x[1])
                out["single"][g] = {"tag": t, "label": bank.label(t), "share": round(v / total, 3)}
        else:
            assert r.on is not None
            for j, t in enumerate(r.tags):
                secs = float(w[r.on[:, j]].sum())
                if secs >= 1.0:
                    out["on"][t] = round(secs / total, 3)
    return out
