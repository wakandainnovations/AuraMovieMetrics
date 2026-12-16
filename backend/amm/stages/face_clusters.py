"""face_clusters: group the film's face tracks into people (amm/services/face_clustering).

Must-not-link pairs are the tracks seen in the same sample frame. Writes `faces/clusters.json`:
the parameters, stats, re-merge log, `labels` (cluster per track, in `faces/tracks.npz` order;
-1 = unclustered) and a summary per cluster (tracks, screen time, quality). It also sets
`face_tracks.cluster_id` (identity may still move tracks after human edits).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services.face_clustering import ClusterParams, cluster_tracks
from amm.services.face_tracking import cooccurring_pairs
from amm.stages.face_tracks import load_tracks_npz

CLUSTERS_JSON = "faces/clusters.json"


class FaceClustersConfig(StageConfig):
    min_quality: float
    min_cluster_size: int
    min_samples: int
    selection: str
    attach_sim: float
    weak_attach_sim: float
    remerge_sim: float
    link_top_k: int
    candidate_margin: float


@register
class FaceClustersStage(Stage):
    name = "face_clusters"
    version = "1"
    depends_on = ("face_tracks",)
    resource = "cpu"
    config_model = FaceClustersConfig
    label = "Face clusters"
    description = "HDBSCAN over track embeddings, must-not-link, variant re-merge"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        import pyarrow.parquet as pq

        cfg: FaceClustersConfig = ctx.config
        up = ctx.upstream["face_tracks"]
        tr = load_tracks_npz(ctx.path(up["tracks_npz"]))
        series = pq.read_table(ctx.path(up["tracks_parquet"]), columns=["frame", "track"])
        cnl = cooccurring_pairs(series.column("track").to_numpy().astype(np.int64),
                                series.column("frame").to_numpy().astype(np.int64))  # fmt: skip
        duration = (tr["end_s"] - tr["start_s"]).astype(np.float64)

        t0 = time.monotonic()
        ctx.progress(0.1, f"clustering {len(duration)} tracks")
        res = cluster_tracks(
            tr["embedding"], tr["has_emb"].astype(bool), tr["quality"].astype(np.float64),
            duration, cnl, ClusterParams(**cfg.model_dump()),
        )  # fmt: skip
        seconds = time.monotonic() - t0
        labels = res.labels
        clusters = summarize(labels, tr)
        doc = {
            "version": self.version,
            "params": cfg.model_dump(),
            "stats": {**res.stats, "cannot_link_pairs": len(cnl), "seconds": round(seconds, 2)},
            "merges": res.merges,
            "track_ids": tr["track_id"].astype(int).tolist(),
            "labels": labels.astype(int).tolist(),
            "cannot_link": sorted([list(p) for p in cnl]),
            "clusters": clusters,
        }
        with ctx.atomic(CLUSTERS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        self._store(ctx, tr["track_id"], labels)

        big = sum(1 for c in clusters if c["screen_s"] >= 10)
        ctx.log(
            f"{len(clusters)} clusters ({big} with ≥ 10 s on screen) from {len(labels)} tracks "
            f"in {seconds:.1f} s; {res.stats.get('remerges', 0)} variant re-merges, "
            f"{res.stats.get('conflict_splits', 0)} must-not-link splits, "
            f"{res.stats.get('unclustered', 0)} tracks unclustered"
        )
        return {
            "files": [CLUSTERS_JSON],
            "clusters_json": CLUSTERS_JSON,
            "metrics": {
                "clusters": len(clusters),
                "clusters_10s": big,
                "tracks": len(labels),
                **{k: v for k, v in res.stats.items() if isinstance(v, int | float)},
            },
        }

    def _store(self, ctx: StageContext, track_ids: np.ndarray, labels: np.ndarray) -> None:
        from sqlalchemy import bindparam, update

        from amm.db.models import FaceTrack

        rows = [{"tid": int(t), "cid": None if c < 0 else int(c)}
                for t, c in zip(track_ids, labels, strict=True)]  # fmt: skip
        stmt = (
            update(FaceTrack)
            .where(FaceTrack.movie_id == ctx.movie.id, FaceTrack.track_id == bindparam("tid"))
            .values(cluster_id=bindparam("cid"))
        )
        with ctx.db() as s:
            conn = s.connection()
            for i in range(0, len(rows), 1000):
                conn.execute(stmt, rows[i : i + 1000])


def summarize(labels: np.ndarray, tr: dict[str, np.ndarray]) -> list[dict[str, Any]]:
    """Per cluster: track ids, track count, screen seconds, first appearance, mean quality."""
    out = []
    dur = tr["end_s"] - tr["start_s"]
    for cid in sorted(set(labels.tolist()) - {-1}):
        sel = np.flatnonzero(labels == cid)
        out.append(
            {
                "id": int(cid),
                "tracks": tr["track_id"][sel].astype(int).tolist(),
                "n": len(sel),
                "screen_s": round(float(dur[sel].sum()), 2),
                "first_s": round(float(tr["start_s"][sel].min()), 2),
                "quality": round(float(tr["quality"][sel].mean()), 4),
            }
        )
    return out
