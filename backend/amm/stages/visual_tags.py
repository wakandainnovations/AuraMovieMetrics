"""visual_tags: SigLIP2 zero-shot tags per shot over the versioned tag bank
(`taxonomy/visual_tags.yaml`).

The image side is free: `shot_embeddings` already holds SigLIP2 vectors for every keyframe. The
text side (≈ 300 prompts) is embedded once per (model, bank version) and cached under
`$AMM_DATA_DIR/_cache/visual_tags/`, so re-tagging a film costs seconds.

Writes:
* `visual/tags.npz`: the raw [n_shots, n_tags] mean cosine matrix + tag ids, groups, model,
  scale/bias (later stages re-score from it without the model);
* `visual/tags.json`: per-shot compact results and per-scene summaries;
* `shots.clip_tags` (per shot) and `scenes.location` / `scenes.time_of_day` (the scene's
  duration-weighted majority; P13's LLM may refine them later).

If the shot embeddings are not SigLIP (the colour-histogram fallback, or tests), there is no text
tower to compare with: the stage records `available: false` and tags nothing.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import visual_tags as vt
from amm.taxonomy.visual_tags import load_visual_tags, visual_tags_hash

TAGS_NPZ = "visual/tags.npz"
TAGS_JSON = "visual/tags.json"


class VisualTagsConfig(StageConfig):
    backend: Literal["siglip", "none"]
    device: Literal["cpu", "auto"]


def text_cache_dir() -> Path:
    from amm.core.config import get_settings

    return get_settings().amm_data_dir / "_cache" / "visual_tags"


def load_tag_vectors(
    model_id: str, prompts: list[list[str]], device: str
) -> tuple[np.ndarray, float, float]:
    """[n_tags, dim] text vectors for the bank + the model's logit scale and bias. Cached on disk
    by (model, prompts)."""
    key = hashlib.sha256(json.dumps([model_id, prompts]).encode()).hexdigest()[:20]
    path = text_cache_dir() / f"{key}.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as z:
            return z["T"], float(z["scale"]), float(z["bias"])
    from amm.ml.clip import TextTower

    model, _, pretrained = model_id.partition("/")
    tower = TextTower(model, pretrained, device)
    try:
        flat = [p for ps in prompts for p in ps]
        e = tower.encode(flat)
        out, k = [], 0
        for ps in prompts:
            out.append(e[k : k + len(ps)])
            k += len(ps)
        T = vt.tag_matrix(out)
        scale, bias = tower.scale, tower.bias
    finally:
        tower.close()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.npz")
    np.savez(tmp, T=T, scale=scale, bias=bias)
    tmp.replace(path)
    return T, scale, bias


@register
class VisualTagsStage(Stage):
    name = "visual_tags"
    version = "1"
    depends_on = ("shots", "shot_embeddings", "refine_scenes")
    resource = "cpu"
    config_model = VisualTagsConfig
    label = "Visual tags"
    description = "SigLIP2 zero-shot tags per shot: location, time, crowd, action, style…"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return {"visual_tags": visual_tags_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from sqlalchemy import select, update

        from amm.db.models import Scene, Shot
        from amm.stages.shot_embeddings import load_shot_embeddings

        cfg: VisualTagsConfig = ctx.config
        bank = load_visual_tags()
        space = vt.TagSpace.of(bank)
        doc = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())
        spans = [(float(s["start_s"]), float(s["end_s"])) for s in doc["shots"]]
        emb = load_shot_embeddings(ctx.path(ctx.upstream["shot_embeddings"]["npz"]))
        model_id = str(emb["model"])
        ctx.path("visual").mkdir(parents=True, exist_ok=True)

        reason = None
        if cfg.backend == "none":
            reason = "backend none"
        elif model_id.startswith("color_hist"):
            reason = f"shot embeddings are {model_id} (no text tower); rerun shot_embeddings"
        if reason:
            ctx.log(f"Visual tags unavailable: {reason}", "warning")
            return self._write_unavailable(ctx, bank.version, reason)

        ctx.progress(0.1, "embedding the tag bank")
        from amm.ml.device import resolve_device

        dev = "cpu" if cfg.device == "cpu" else resolve_device("auto")
        try:
            T, scale, bias = load_tag_vectors(model_id, space.prompts(bank), dev)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            reason = f"could not load the text tower of {model_id} ({exc})"
            ctx.log(f"Visual tags unavailable: {reason}", "warning")
            return self._write_unavailable(ctx, bank.version, reason)
        ctx.check_cancelled()

        ctx.progress(0.5, "scoring shots")
        cos = vt.shot_cosines(emb["emb"], emb["shot_idx"].astype(np.int64), len(spans), T)
        res = vt.score_shots(bank, space, cos, scale, bias)
        records = [vt.shot_record(res, i) for i in range(len(spans))]

        with ctx.db() as s:
            scenes = [
                (r.id, r.idx, float(r.start_s), float(r.end_s))
                for r in s.scalars(
                    select(Scene).where(Scene.movie_id == ctx.movie.id).order_by(Scene.idx)
                )
            ]
        scene_docs = []
        for sid, idx, a, b in scenes:
            sm = vt.scene_summary(bank, res, spans, (a, b))
            scene_docs.append({"id": sid, "idx": idx, "start_s": a, "end_s": b, **sm})

        ctx.progress(0.8, "writing")
        with ctx.atomic(TAGS_NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(
                fh,
                cos=cos,
                tags=np.asarray(space.tags),
                groups=np.asarray(space.groups),
                model=np.asarray(model_id),
                scale=scale,
                bias=bias,
            )
        out_doc = {
            "version": bank.version,
            "model": model_id,
            "available": True,
            "shots": records,
            "scenes": scene_docs,
        }
        with ctx.atomic(TAGS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(out_doc, separators=(",", ":")))
        with ctx.db() as s:
            ids = dict(
                s.execute(select(Shot.idx, Shot.id).where(Shot.movie_id == ctx.movie.id))
                .tuples()
                .all()
            )
            for i, rec in enumerate(records):
                if i in ids:
                    s.execute(
                        update(Shot)
                        .where(Shot.id == ids[i])
                        .values(clip_tags={"v": bank.version, **rec})
                    )
            for sd in scene_docs:
                loc = sd["single"].get("location")
                tod = sd["single"].get("time_of_day")
                s.execute(
                    update(Scene)
                    .where(Scene.id == sd["id"])
                    .values(
                        location=loc["label"] if loc else None,
                        time_of_day=tod["tag"] if tod else None,
                    )
                )

        counts = self._counts(res)
        top_on = sorted(counts["on"].items(), key=lambda x: -x[1])[:8]
        ctx.log(
            f"{len(spans)} shots tagged ({model_id}); most frequent: "
            + ", ".join(f"{bank.label(t)} {n}" for t, n in top_on)
        )
        return {
            "files": [TAGS_NPZ, TAGS_JSON],
            "npz": TAGS_NPZ,
            "json": TAGS_JSON,
            "available": True,
            "model": model_id,
            "bank_version": bank.version,
            "metrics": {
                "shots": len(spans),
                "tags_on": sum(counts["on"].values()),
                "top": dict(top_on),
                "single": counts["single"],
            },
        }

    def _counts(self, res: dict[str, vt.GroupResult]) -> dict[str, Any]:
        on: dict[str, int] = {}
        single: dict[str, dict[str, int]] = {}
        for g, r in res.items():
            if r.mode == "multi":
                assert r.on is not None
                for j, t in enumerate(r.tags):
                    if int(r.on[:, j].sum()):
                        on[t] = int(r.on[:, j].sum())
            else:
                c: dict[str, int] = {}
                for top in r.top:
                    if top is not None:
                        c[top] = c.get(top, 0) + 1
                single[g] = dict(sorted(c.items(), key=lambda x: -x[1])[:5])
        return {"on": on, "single": single}

    def _write_unavailable(self, ctx: StageContext, version: str, reason: str) -> dict[str, Any]:
        from sqlalchemy import update

        from amm.db.models import Shot

        with ctx.atomic(TAGS_JSON) as tmp:
            Path(tmp).write_text(
                json.dumps(
                    {
                        "version": version,
                        "available": False,
                        "reason": reason,
                        "shots": [],
                        "scenes": [],
                    }
                )
            )
        with ctx.db() as s:
            s.execute(update(Shot).where(Shot.movie_id == ctx.movie.id).values(clip_tags={}))
        return {
            "files": [TAGS_JSON],
            "json": TAGS_JSON,
            "npz": None,
            "available": False,
            "reason": reason,
            "bank_version": version,
            "metrics": {"available": False},
        }


def load_tags(ctx: StageContext, upstream: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(tags.json doc, {"cos", "tags", "groups", "scale", "bias"} or {}) for a downstream stage."""
    doc = json.loads(ctx.path(upstream["json"]).read_text())
    arr: dict[str, Any] = {}
    if upstream.get("npz"):
        with np.load(ctx.path(upstream["npz"]), allow_pickle=False) as z:
            arr = {k: z[k] for k in z.files}
    return doc, arr
