"""shot_embeddings: one image embedding per keyframe (SigLIP2 on MPS), plus a mean per shot.

Writes `embeddings/shots.npz` (pgvector is not installed locally; see the 2026-12-14 decision):

* `emb` float16 [n_keyframes, dim], L2-normalised, and `shot_idx`, `kind`, `t` per row,
* `shot_mean` float32 [n_shots, dim]: the normalised mean of each shot's keyframes, which the
  `scenes` stage links on,
* `model`: backend/model id (vectors from different models are never mixed).

If open_clip cannot load the model (no network on the first run, for example), the stage falls back
to the weight-free colour-histogram embedder. It says so in the log and in `outputs.backend`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.ml.clip import ImageEmbedder, load_embedder
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext

NPZ = "embeddings/shots.npz"


class ShotEmbeddingsConfig(StageConfig):
    backend: Literal["open_clip", "color_hist"]
    model: str
    pretrained: str
    device: Literal["auto", "mps", "cpu"]
    batch: int
    kinds: list[Literal["start", "mid", "sharpest"]]


@register
class ShotEmbeddingsStage(Stage):
    name = "shot_embeddings"
    version = "1"
    depends_on = ("shots",)
    resource = "gpu-heavy"
    config_model = ShotEmbeddingsConfig
    label = "Shot embeddings"
    description = "SigLIP2 image embeddings per keyframe (MPS)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: ShotEmbeddingsConfig = ctx.config
        doc = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())
        shots = doc["shots"]
        rows: list[tuple[int, str, float, str]] = []  # shot idx, kind, t, jpg
        for s in shots:
            seen: set[str] = set()
            for k in s["keyframes"]:
                if k["kind"] in cfg.kinds and k["jpg"] not in seen:
                    seen.add(k["jpg"])
                    rows.append((int(s["idx"]), str(k["kind"]), float(k["t"]), str(k["jpg"])))
        if shots and not rows:
            raise NonRetryableError("shots have no keyframes to embed")

        batch = ctx.batch(cfg.batch)
        embedder = self._load(ctx, cfg)
        t0 = time.monotonic()
        try:
            parts: list[np.ndarray] = []
            for i in range(0, len(rows), batch):
                ctx.check_cancelled()
                paths = [ctx.path(r[3]) for r in rows[i : i + batch]]
                parts.append(embedder.embed(paths))
                ctx.progress(0.05 + 0.9 * min(1.0, (i + batch) / len(rows)),
                             f"embedding keyframes ({embedder.device})")  # fmt: skip
        finally:
            embedder.close()
        seconds = time.monotonic() - t0
        emb = np.concatenate(parts) if parts else np.zeros((0, embedder.dim), np.float32)
        shot_idx = np.asarray([r[0] for r in rows], dtype=np.int32)
        shot_mean = np.zeros((len(shots), emb.shape[1] if emb.size else embedder.dim), np.float32)
        for i in range(len(shots)):
            sel = emb[shot_idx == i]
            if len(sel):
                v = sel.mean(axis=0)
                shot_mean[i] = v / max(float(np.linalg.norm(v)), 1e-12)

        ctx.path("embeddings").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(
                fh,
                emb=emb.astype(np.float16),
                shot_idx=shot_idx,
                kind=np.asarray([r[1] for r in rows]),
                t=np.asarray([r[2] for r in rows], dtype=np.float64),
                shot_mean=shot_mean,
                model=np.asarray(embedder.name),
            )
        ctx.log(
            f"{len(rows)} keyframes of {len(shots)} shots → {embedder.name} "
            f"({emb.shape[1] if emb.size else embedder.dim}-d) on {embedder.device}, "
            f"{len(rows) / max(seconds, 1e-6):.0f} img/s"
        )
        return {
            "files": [NPZ],
            "npz": NPZ,
            "backend": "color_hist" if embedder.name.startswith("color_hist") else "open_clip",
            "model": embedder.name,
            "dim": int(emb.shape[1]) if emb.size else embedder.dim,
            "count": len(rows),
            "shots": len(shots),
            "device": embedder.device,
            "metrics": {
                "keyframes": len(rows),
                "img_per_s": round(len(rows) / max(seconds, 1e-6), 1),
                "device": embedder.device,
                "model": embedder.name,
            },
        }

    def _load(self, ctx: StageContext, cfg: ShotEmbeddingsConfig) -> ImageEmbedder:
        from amm.ml.device import resolve_device

        device = resolve_device(cfg.device) if cfg.backend == "open_clip" else "cpu"
        ctx.progress(0.01, f"loading {cfg.model if cfg.backend == 'open_clip' else cfg.backend}")
        try:
            return load_embedder(cfg.backend, cfg.model, cfg.pretrained, device)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            ctx.log(
                f"Could not load {cfg.model} ({exc}); falling back to colour histograms. "
                "Scene grouping will be weaker; rerun this stage once the model is available.",
                "warning",
            )
            return load_embedder("color_hist", "", "", "cpu")


def load_shot_embeddings(path: Path) -> dict[str, Any]:
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}
