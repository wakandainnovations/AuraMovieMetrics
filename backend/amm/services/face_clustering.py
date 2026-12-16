"""Movie-wide clusters of face tracks (one cluster ≈ one person).

1. **Eligible tracks**: an embedding and quality ≥ `min_quality` (tiny, blurred or profile faces
   embed poorly and would glue clusters together).
2. **HDBSCAN** on the L2-normalised track embeddings (euclidean on unit vectors ≈ cosine). It finds
   dense groups and leaves doubtful tracks as noise instead of forcing them anywhere.
3. **Must-not-link repair**: two tracks seen in the same frame are two people. A cluster holding
   such a pair is split: members are taken best-first (closest to the centroid) and each joins
   the first sub-group it does not co-occur with.
4. **Noise attach**: a noise track joins its nearest cluster when the similarity to the centroid
   is ≥ `attach_sim` and it co-occurs with none of the members. Otherwise it is a singleton.
5. **Re-merge pass** (makeup / age / beard / lighting variants): clusters whose *linkage* (mean of
   the `link_top_k` most similar cross pairs, which is high when some looks match even if the
   centroids differ) is ≥ `remerge_sim` merge, strongest pair first, unless any of their tracks
   co-occur. Each merge is logged with its linkage (explainability).
6. Low-quality tracks (step 1) are attached with the stricter `weak_attach_sim`. Otherwise they
   stay unclustered (`-1`): they still count as faces on screen but get no identity.

Cluster ids are renumbered by screen time (0 = most on screen). Pure numpy/sklearn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class ClusterParams:
    min_quality: float = 0.25
    min_cluster_size: int = 3
    min_samples: int = 2
    selection: str = "leaf"  # HDBSCAN cluster_selection_method: leaf (finer) | eom
    attach_sim: float = 0.5
    weak_attach_sim: float = 0.6
    remerge_sim: float = 0.45
    link_top_k: int = 5
    candidate_margin: float = 0.2  # re-merge scores pairs with centroid sim ≥ remerge_sim - this


@dataclass
class ClusterResult:
    labels: np.ndarray  # cluster per track (-1 = unclustered)
    merges: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def _norm_rows(x: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return np.asarray(x / np.maximum(n, 1e-12), dtype=np.float32)


def _centroid(emb: np.ndarray, members: list[int], weight: np.ndarray) -> np.ndarray:
    v = (emb[members] * weight[members, None]).sum(axis=0)
    return np.asarray(v / max(float(np.linalg.norm(v)), 1e-12), dtype=np.float32)


def linkage(emb: np.ndarray, a: list[int], b: list[int], top_k: int) -> float:
    """Mean of the `top_k` highest cosine similarities between members of a and b."""
    sims = emb[a] @ emb[b].T
    flat = np.sort(sims.ravel())[::-1]
    return float(flat[: max(1, min(top_k, flat.size))].mean())


def split_conflicts(
    members: list[int], emb: np.ndarray, weight: np.ndarray, cnl: dict[int, set[int]]
) -> list[list[int]]:
    """Split a cluster so that no two co-occurring tracks share a group."""
    c = _centroid(emb, members, weight)
    order = sorted(members, key=lambda m: -float(emb[m] @ c))
    groups: list[list[int]] = []
    for m in order:
        best, best_sim = None, -2.0
        for g in groups:
            if cnl.get(m, set()) & set(g):
                continue
            s = float(emb[m] @ _centroid(emb, g, weight))
            if s > best_sim:
                best, best_sim = g, s
        if best is None:
            groups.append([m])
        else:
            best.append(m)
    return groups


def cluster_tracks(
    emb: np.ndarray,
    has_emb: np.ndarray,
    quality: np.ndarray,
    duration: np.ndarray,
    cannot_link: set[tuple[int, int]],
    p: ClusterParams,
) -> ClusterResult:
    """Cluster ids per track (see the module doc). `duration` (screen seconds per track) orders the
    final ids and weights centroids together with quality."""
    n = len(emb)
    labels = np.full(n, -1, np.int64)
    if n == 0:
        return ClusterResult(labels, stats={"clusters": 0})
    emb = _norm_rows(emb.astype(np.float32))
    weight = np.maximum(quality, 1e-3) * np.sqrt(np.maximum(duration, 1e-3))
    cnl: dict[int, set[int]] = {}
    for a, b in cannot_link:
        cnl.setdefault(a, set()).add(b)
        cnl.setdefault(b, set()).add(a)

    good = np.flatnonzero(has_emb & (quality >= p.min_quality))
    weak = np.flatnonzero(has_emb & (quality < p.min_quality))
    stats: dict[str, Any] = {"tracks": n, "eligible": len(good), "weak": len(weak),
                             "no_embedding": int((~has_emb).sum())}  # fmt: skip

    # 2. HDBSCAN
    groups: list[list[int]] = []
    noise: list[int] = []
    if len(good) >= max(2, p.min_cluster_size):
        from sklearn.cluster import HDBSCAN

        hl = HDBSCAN(
            min_cluster_size=p.min_cluster_size,
            min_samples=p.min_samples,
            metric="euclidean",
            cluster_selection_method=p.selection,
            copy=True,
        ).fit_predict(emb[good])
        for lab in sorted(set(hl.tolist()) - {-1}):
            groups.append([int(good[i]) for i in np.flatnonzero(hl == lab)])
        noise = [int(good[i]) for i in np.flatnonzero(hl == -1)]
    else:
        noise = [int(i) for i in good]
    stats["hdbscan_clusters"] = len(groups)
    stats["hdbscan_noise"] = len(noise)

    # 3. must-not-link repair
    repaired: list[list[int]] = []
    splits = 0
    for g in groups:
        if any(cnl.get(m, set()) & set(g) for m in g):
            parts = split_conflicts(g, emb, weight, cnl)
            splits += len(parts) - 1
            repaired.extend(parts)
        else:
            repaired.append(g)
    groups = repaired
    stats["conflict_splits"] = splits

    # 4. noise attach
    def attach(tracks: list[int], thr: float) -> list[int]:
        left: list[int] = []
        if not groups:
            return list(tracks)
        group_of = np.full(n, -1, np.int64)
        for gi, g in enumerate(groups):
            group_of[g] = gi
        cents = np.stack([_centroid(emb, g, weight) for g in groups])
        for m in sorted(tracks, key=lambda m: -float(quality[m])):
            sims = cents @ emb[m]
            for other in cnl.get(m, ()):  # groups holding a co-occurring track are out
                if group_of[other] >= 0:
                    sims[group_of[other]] = -2.0
            gi = int(np.argmax(sims))
            if sims[gi] >= thr:
                groups[gi].append(m)
                group_of[m] = gi
                cents[gi] = _centroid(emb, groups[gi], weight)
            else:
                left.append(m)
        return left

    singles = attach(noise, p.attach_sim)
    stats["noise_attached"] = len(noise) - len(singles)
    groups.extend([[m] for m in singles])

    # 5. re-merge pass
    groups, merges = remerge(groups, emb, weight, cnl, p)
    stats["remerges"] = len(merges)

    # 6. weak tracks
    weak_left = attach([int(i) for i in weak], p.weak_attach_sim)
    stats["weak_attached"] = len(weak) - len(weak_left)

    # renumber by screen time
    groups.sort(key=lambda g: (-float(duration[g].sum()), min(g)))
    for cid, g in enumerate(groups):
        labels[g] = cid
    stats["clusters"] = len(groups)
    stats["singletons"] = sum(1 for g in groups if len(g) == 1)
    stats["unclustered"] = int((labels < 0).sum())
    return ClusterResult(labels, merges, stats)


def remerge(
    groups: list[list[int]],
    emb: np.ndarray,
    weight: np.ndarray,
    cnl: dict[int, set[int]],
    p: ClusterParams,
) -> tuple[list[list[int]], list[dict[str, Any]]]:
    """Agglomerative re-merge by linkage, strongest first, never across a must-not-link.

    Only pairs whose centroids are within `candidate_margin` of `remerge_sim` are scored (linkage
    is never far above the centroid similarity for real variants), and a heap keeps it
    O(candidates · log) instead of rescanning every pair after each merge."""
    import heapq

    g = [list(x) for x in groups]
    m = len(g)
    if m < 2:
        return g, []
    group_of = np.full(len(emb), -1, np.int64)
    for gi, members in enumerate(g):
        group_of[members] = gi
    conflict = np.zeros((m, m), bool)
    for a, bs in cnl.items():
        ga = group_of[a]
        if ga < 0:
            continue
        for b in bs:
            gb = group_of[b]
            if gb >= 0:
                conflict[ga, gb] = conflict[gb, ga] = True
    cents = np.stack([_centroid(emb, x, weight) for x in g])
    alive = np.ones(m, bool)
    version = np.zeros(m, np.int64)
    floor = p.remerge_sim - p.candidate_margin
    heap: list[tuple[float, int, int, int, int]] = []

    def push_pairs(i: int) -> None:
        sims = cents @ cents[i]
        for jj in np.flatnonzero(alive & (sims >= floor) & ~conflict[i]):
            j = int(jj)
            if j == i:
                continue
            s = linkage(emb, g[i], g[j], p.link_top_k)
            if s >= p.remerge_sim:
                a, b = min(i, j), max(i, j)
                heapq.heappush(heap, (-s, a, b, int(version[a]), int(version[b])))

    cs = cents @ cents.T
    for i in range(m):
        for jj in np.flatnonzero((cs[i, i + 1 :] >= floor) & ~conflict[i, i + 1 :]):
            j = int(jj) + i + 1
            s = linkage(emb, g[i], g[j], p.link_top_k)
            if s >= p.remerge_sim:
                heapq.heappush(heap, (-s, i, j, 0, 0))

    merges: list[dict[str, Any]] = []
    while heap:
        neg, i, j, vi, vj = heapq.heappop(heap)
        if not (alive[i] and alive[j]) or version[i] != vi or version[j] != vj or conflict[i, j]:
            continue
        merges.append({"linkage": round(-neg, 4), "sizes": [len(g[i]), len(g[j])],
                       "tracks": [int(g[i][0]), int(g[j][0])]})  # fmt: skip
        g[i] = g[i] + g[j]
        g[j] = []
        alive[j] = False
        conflict[i] |= conflict[j]
        conflict[:, i] = conflict[i]
        version[i] += 1
        cents[i] = _centroid(emb, g[i], weight)
        push_pairs(i)
    return [x for x in g if x], merges


def centroids(emb: np.ndarray, labels: np.ndarray, weight: np.ndarray) -> dict[int, np.ndarray]:
    emb = _norm_rows(emb.astype(np.float32))
    out: dict[int, np.ndarray] = {}
    for cid in sorted(set(labels.tolist()) - {-1}):
        out[int(cid)] = _centroid(emb, [int(i) for i in np.flatnonzero(labels == cid)], weight)
    return out
