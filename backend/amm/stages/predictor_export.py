"""predictor_export: the AuraPredictor feature record (P19, PLAN.md §8).

Reads what the earlier stages stored (scorecard, scenes, songs, characters, credits with track
records, BGM, shots, social validation) and writes, for the schema version in
`taxonomy/predictor.yaml`:

* one `predictor_features` row (flat features, provenance, schema validation), one
  `predictor_scene_features` row per scene and one `predictor_song_features` row per song;
* the feature catalog rows the `predictor_features_flat` view joins;
* `predictor/features.json` (everything), `predictor/{movie,scenes,songs}.{csv,parquet}`.

No models and no network: it takes well under a second. A record that does not validate is still
written (with its errors) and logged as a warning, so one odd value never blocks the export.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select

from amm.db.models import (
    PredictorFeatureCatalog,
    PredictorFeatures,
    PredictorSceneFeatures,
    PredictorSongFeatures,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import predictor_export as pe
from amm.services import predictor_features as pf

STAGE_VERSION = "1"
DIR = "predictor"
FEATURES_JSON = f"{DIR}/features.json"


def sync_catalog(s: Any, schema: Any) -> None:
    """predictor.yaml → `predictor_feature_catalog` for this schema version (replaced whole)."""
    s.execute(
        delete(PredictorFeatureCatalog).where(
            PredictorFeatureCatalog.schema_version == schema.version
        )
    )
    for level, feats in schema.levels.items():
        for f in feats:
            s.add(
                PredictorFeatureCatalog(
                    schema_version=schema.version,
                    level=level,
                    key=f.key,
                    feature_group=f.group,
                    type=f.type,
                    unit=f.unit or None,
                    range_min=f.range[0] if f.range else None,
                    range_max=f.range[1] if f.range else None,
                    availability=f.avail,
                    source_stage=f.source,
                    aura_name=f.aura,
                    definition=f.definition,
                )
            )


def validation_report(
    schema: Any, movie: dict[str, Any], scenes: list[dict[str, Any]], songs: list[dict[str, Any]]
) -> dict[str, Any]:
    errs = schema.validate_values(movie, "movie")
    scene_errs = [
        {"idx": r.get("idx"), **e} for r in scenes for e in schema.validate_values(r, "scene")
    ]
    song_errs = [
        {"idx": r.get("idx"), **e} for r in songs for e in schema.validate_values(r, "song")
    ]
    feats = schema.features("movie")
    filled = sum(1 for f in feats if movie.get(f.key) is not None)
    return {
        "valid": not (errs or scene_errs or song_errs),
        "schema_version": schema.version,
        "errors": errs,
        "scene_errors": scene_errs[:50],
        "song_errors": song_errs[:50],
        "coverage": {
            "filled": filled,
            "total": len(feats),
            "by_group": {
                g: {
                    "filled": sum(
                        1 for f in feats if f.group == g and movie.get(f.key) is not None
                    ),
                    "total": sum(1 for f in feats if f.group == g),
                }
                for g in schema.groups
            },
        },
    }


@register
class PredictorExportStage(Stage):
    name = "predictor_export"
    version = STAGE_VERSION
    depends_on = ("movie_scorecard", "social_validation")
    resource = "cpu"
    label = "AuraPredictor features"
    description = "Versioned movie, scene and song features for AuraPredictor (JSON, CSV, parquet)"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.predictor import predictor_hash

        return {"predictor": predictor_hash()}

    @staticmethod
    def _keep_for_training(ctx: StageContext) -> None:
        """Freeze what was measured (P26d). The export does not depend on it."""
        from amm.services.training_data import snapshot

        if ctx._sessions is None:
            return
        try:
            sid, new = snapshot(ctx._sessions, ctx.movie.id, ctx.movie_dir.parent)
            ctx.log(f"training sample #{sid} {'stored' if new else 'unchanged'}")
        except Exception as exc:
            ctx.log(f"no training sample: {type(exc).__name__}: {exc}", "warning")

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.taxonomy.predictor import load_predictor

        schema = load_predictor()
        mid = ctx.movie.id
        ctx.progress(0.1, "gathering")
        with ctx.db() as s:
            inp = pf.gather(s, mid, ctx.movie_dir)
        movie, prov = pf.movie_features(inp, schema)
        scenes = pf.scene_features(inp, schema)
        songs = pf.song_features(inp, schema)
        report = validation_report(schema, movie, scenes, songs)
        ctx.progress(0.5, "writing")
        with ctx.db() as s:
            sync_catalog(s, schema)
            row = s.scalars(
                select(PredictorFeatures).where(
                    PredictorFeatures.movie_id == mid,
                    PredictorFeatures.schema_version == schema.version,
                )
            ).first()
            if row is None:
                row = PredictorFeatures(movie_id=mid, schema_version=schema.version)
                s.add(row)
            # the last AuraPredictor call (`prediction`) is kept across re-runs
            row.features = movie
            row.provenance = prov
            row.validation = report
            row.stage_version = STAGE_VERSION
            row.updated_at = datetime.now(UTC)
            for model in (PredictorSceneFeatures, PredictorSongFeatures):
                s.execute(
                    delete(model).where(
                        model.movie_id == mid, model.schema_version == schema.version
                    )
                )
            s.add_all(
                PredictorSceneFeatures(
                    movie_id=mid, schema_version=schema.version, scene_idx=int(r["idx"]), features=r
                )
                for r in scenes
            )
            s.add_all(
                PredictorSongFeatures(
                    movie_id=mid, schema_version=schema.version, song_idx=int(r["idx"]), features=r
                )
                for r in songs
            )
        doc = pe.document(
            schema,
            movie_id=mid,
            title=inp.title,
            features=movie,
            provenance=prov,
            validation=report,
            scenes=scenes,
            songs=songs,
            computed_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        files = [FEATURES_JSON]
        with ctx.atomic(FEATURES_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        lead = {"movie_id": mid, "movie_title": inp.title, "schema_version": schema.version}
        for level, name, rows in (
            ("movie", "movie", [movie]),
            ("scene", "scenes", scenes),
            ("song", "songs", songs),
        ):
            for fmt, fn in (("csv", pe.to_csv), ("parquet", pe.to_parquet)):
                rel = f"{DIR}/{name}.{fmt}"
                with ctx.atomic(rel) as tmp:
                    Path(tmp).write_bytes(fn(schema, level, rows, lead))
                files.append(rel)
        self._keep_for_training(ctx)
        cov = report["coverage"]
        msg = (
            f"schema {schema.version}: {cov['filled']}/{cov['total']} movie features, "
            f"{len(scenes)} scenes, {len(songs)} songs"
        )
        if report["valid"]:
            ctx.log(msg + "; valid")
        else:
            errs = report["errors"] + report["scene_errors"] + report["song_errors"]
            n, first = len(errs), errs[0]
            ctx.log(
                f"{msg}; {n} schema errors (first: {first})",
                "warning",
            )
        return {
            "files": files,
            "features_json": FEATURES_JSON,
            "metrics": {
                "schema_version": schema.version,
                "valid": report["valid"],
                "filled": cov["filled"],
                "total": cov["total"],
                "scenes": len(scenes),
                "songs": len(songs),
            },
        }
