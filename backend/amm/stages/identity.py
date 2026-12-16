"""identity: match face clusters to the cast (P08) and name the characters.

1. **References**: for the cast (credits `actor`, top `max_people` by billing), up to
   `images_per_person` TMDB profile photos: the cached P08 photo plus `/person/{id}/images`
   (best voted first, `image_size`). The largest confident face in each photo is aligned and
   embedded with the same ArcFace model as the film's faces → `faces/references.npz`.
2. **Matching, edits, names**: `amm/services/face_identity.identify` (scores, greedy assignment
   with must-not-link, human edits, transcript mentions, Unknown #n), stored in
   `face_tracks.person_id` / `cluster_id` and `faces/identity.json`.

`faces/identity_plan.json` keeps the parameters, so a human edit re-derives in the API without
running a model.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from amm.core.config import get_settings
from amm.ml.faces import FaceModelError
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import face_identity as fi
from amm.services.faces_derive import derive_identity


class NamesConfig(StageConfig):
    pad_s: float
    min_mentions: int
    min_share: float
    min_lift: float
    prefix_min_len: int
    mention_confidence: float


class IdentityConfig(StageConfig):
    references: Literal["tmdb", "none"]
    device: Literal["auto", "cpu"]
    max_people: int
    images_per_person: int
    image_size: str
    min_photo_face_score: float
    top_tracks: int
    top_m: int
    accept_sim: float
    strong_sim: float
    margin: float
    min_unknown_s: float
    min_cluster_quality: float = 0.08
    full_confidence_sim: float = 0.6
    recover_sim: float = 0.4
    recover_margin: float = 0.1
    names: NamesConfig


@register
class IdentityStage(Stage):
    name = "identity"
    version = "3"  # 3: unclustered tracks attach to matched people (recover_sim)
    depends_on = ("face_clusters", "tmdb_enrich", "translate")
    resource = "gpu-heavy"
    config_model = IdentityConfig
    label = "Identity"
    description = "Match face clusters to the cast's TMDB photos; character names"

    # tests: a directory of recorded TMDB responses + images (offline client, no live calls)
    fixtures_dir: Path | None = None

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: IdentityConfig = ctx.config
        with ctx.db() as s:
            cast = fi.load_cast(s, ctx.movie.id)[: cfg.max_people]
        t0 = time.monotonic()
        refs_meta = self._references(ctx, cfg, cast)
        ref_s = time.monotonic() - t0

        params = cfg.model_dump(exclude={"references", "device", "max_people",
                                         "images_per_person", "image_size",
                                         "min_photo_face_score"})  # fmt: skip
        film_s = float(ctx.movie.duration_s or 0.0)
        with ctx.atomic(fi.IDENTITY_PLAN) as tmp:
            Path(tmp).write_text(json.dumps({"params": params, "film_s": film_s,
                                             "references": refs_meta}))  # fmt: skip
        ctx.progress(0.85, "matching clusters to the cast")
        with ctx.db() as s:
            res = derive_identity(s, ctx.movie_dir, ctx.movie.id)

        live = [c for c in res.clusters if not c.discarded and not c.extra]
        matched = [c for c in live if c.person_id is not None]
        screen = sum(c.screen_s for c in live) or 1.0
        by_src: dict[str, int] = {}
        for c in matched:
            by_src[c.source] = by_src.get(c.source, 0) + 1
        top = sorted(matched, key=lambda c: -c.screen_s)[:6]
        ctx.log(
            f"{len(matched)} of {len(live)} clusters matched to the cast ({by_src}); "
            f"{sum(c.screen_s for c in matched) / screen:.0%} of character screen time; "
            f"references for {refs_meta['people_with_refs']}/{len(cast)} cast in {ref_s:.0f} s. "
            "Top: " + "; ".join(f"{c.label} {c.screen_s / 60:.1f} min" for c in top)
        )
        stale = [o for o in res.outcomes if not o.applied]
        if stale:
            which = ", ".join(f"#{o.id} {o.op} ({o.reason})" for o in stale)
            ctx.log(f"{len(stale)} cluster edit(s) no longer apply: {which}", "warning")
        return {
            "files": [fi.IDENTITY_PLAN, fi.IDENTITY_JSON],
            "identity_json": fi.IDENTITY_JSON,
            "plan": fi.IDENTITY_PLAN,
            "metrics": {
                "clusters": len(live),
                "matched": len(matched),
                "matched_by_photo": by_src.get("auto", 0),
                "matched_by_mention": by_src.get("mention", 0),
                "manual": by_src.get("manual", 0),
                "matched_screen_share": round(sum(c.screen_s for c in matched) / screen, 3),
                "cast_with_refs": refs_meta["people_with_refs"],
                "reference_faces": refs_meta["faces"],
                "edits": len(res.outcomes),
                "stale_edits": len(stale),
            },
        }

    # -- references ---------------------------------------------------------------------------
    def _client(self, ctx: StageContext) -> Any:
        from amm.services.tmdb import TmdbClient, TmdbUnavailable, image_cache_dir

        settings = get_settings()
        if self.fixtures_dir is not None:
            return TmdbClient(None, self.fixtures_dir, offline=True)
        token = settings.tmdb_api_read_access_token
        try:
            return TmdbClient(token.get_secret_value() if token else None,
                              image_cache_dir(settings.amm_data_dir))  # fmt: skip
        except TmdbUnavailable as exc:
            ctx.log(f"TMDB unavailable ({exc}); using the photos P08 cached", "warning")
            return None

    def _photos(self, ctx: StageContext, cfg: IdentityConfig, client: Any,
                cm: fi.CastMember, tmdb_id: int | None) -> list[Path]:  # fmt: skip
        from amm.services.tmdb import TmdbError, image_cache_dir

        files: list[Path] = []
        if cm.profile_file:
            base = self.fixtures_dir or image_cache_dir(get_settings().amm_data_dir)
            f = base / "images" / cm.profile_file
            if f.is_file():
                files.append(f)
        if client is None or tmdb_id is None:
            return files
        try:
            data = client.get(f"/person/{int(tmdb_id)}/images")
        except TmdbError as exc:
            ctx.log(f"TMDB images for {cm.name}: {exc}", "warning")
            return files
        profiles = sorted(
            data.get("profiles") or [],
            key=lambda x: (-(x.get("vote_count") or 0), -(x.get("vote_average") or 0)),
        )
        for prof in profiles:
            if len(files) >= cfg.images_per_person:
                break
            f = client.image(prof.get("file_path"), cfg.image_size)
            if f is not None and all(f.name != g.name for g in files):
                files.append(f)
        return files[: cfg.images_per_person]

    def _references(
        self, ctx: StageContext, cfg: IdentityConfig, cast: list[fi.CastMember]
    ) -> dict[str, Any]:
        import cv2
        from sqlalchemy import select

        from amm.db.models import Person
        from amm.ml.faces import align, load_engine

        meta: dict[str, Any] = {"people": {}, "people_with_refs": 0, "faces": 0}
        pids: list[int] = []
        embs: list[np.ndarray] = []
        if cfg.references == "none" or not cast:
            self._save_refs(ctx, pids, embs)
            return meta
        with ctx.db() as s:
            q = select(Person.id, Person.tmdb_id).where(Person.id.in_([c.person_id for c in cast]))
            tmdb_ids = dict(s.execute(q).all())
        client = self._client(ctx)
        ctx.progress(0.02, "loading InsightFace for the cast photos")
        try:
            engine = load_engine(get_settings().amm_model_dir, device=cfg.device)
        except FaceModelError as exc:
            raise NonRetryableError(str(exc)) from exc
        try:
            for i, cm in enumerate(cast):
                ctx.check_cancelled()
                photos = self._photos(ctx, cfg, client, cm, tmdb_ids.get(cm.person_id))
                used = []
                for f in photos:
                    bgr = cv2.imread(str(f), cv2.IMREAD_COLOR)
                    if bgr is None:
                        continue
                    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                    faces = [x for x in engine.detect(rgb) if x.score >= cfg.min_photo_face_score]
                    if not faces:
                        continue
                    best = max(faces, key=lambda x: (x.box[2] - x.box[0]) * (x.box[3] - x.box[1]))
                    embs.append(engine.embed_aligned([align(rgb, best.kps)])[0])
                    pids.append(cm.person_id)
                    used.append(f.name)
                meta["people"][str(cm.person_id)] = {"name": cm.name, "photos": len(photos),
                                                     "faces": len(used), "files": used}  # fmt: skip
                if used:
                    meta["people_with_refs"] += 1
                    meta["faces"] += len(used)
                ctx.progress(0.05 + 0.75 * (i + 1) / len(cast), f"cast photos: {cm.name}")
        finally:
            engine.close()
            if client is not None:
                client.close()
        self._save_refs(ctx, pids, embs)
        return meta

    @staticmethod
    def _save_refs(ctx: StageContext, pids: list[int], embs: list[np.ndarray]) -> None:
        emb = np.stack(embs).astype(np.float32) if embs else np.zeros((0, 512), np.float32)
        with ctx.atomic(fi.REFERENCES_NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(fh, person_id=np.asarray(pids, np.int64), emb=emb)
