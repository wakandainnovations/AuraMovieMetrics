"""AuraPredictor features, "Send to AuraPredictor" and Compare (P19). docs/API.md "Predictor".

* `GET  /api/predictor/schema`: the versioned feature schema (and `?format=jsonschema`).
* `GET  /api/movies/{id}/features`: the feature export (`format` json | csv | parquet, `level`
  movie | scene | song, `pre_release_only`). Served from the `predictor_export` rows; when the
  stage has not run for this schema version yet, computed on request (`stored: false`).
* `GET  /api/movies/{id}/predictor`: the `/v1/predict/upcoming` inputs we derive, where each
  came from, what is still missing, and the last prediction.
* `POST /api/movies/{id}/predictor/predict`: send them (with the release date / budget the user
  entered). Always 200: `status` is ok | unavailable | error, never a 5xx for a down server.
* `GET  /api/predictor/health`: whether AuraPredictor answers.
* `GET  /api/compare?ids=1,2`: 2-4 movies side by side.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.credits import poster_url
from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import (
    Movie,
    PredictorFeatures,
    PredictorSceneFeatures,
    PredictorSongFeatures,
)
from amm.services import aura_predictor as ap
from amm.services import compare as cmp
from amm.services import predictor_export as pe
from amm.services import predictor_features as pf
from amm.stages.predictor_export import validation_report
from amm.taxonomy.predictor import PredictorSchema, load_predictor

router = APIRouter(tags=["predictor"])

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def get_transport() -> Any:
    """The httpx transport for AuraPredictor calls (None = network; tests override it)."""
    return None


def _feature_meta(schema: PredictorSchema, level: str) -> list[dict[str, Any]]:
    return [
        {
            "key": f.key,
            "group": f.group,
            "type": f.type,
            "unit": f.unit,
            "range": list(f.range) if f.range else None,
            "values": list(f.values) if f.values else None,
            "avail": f.avail,
            "source": f.source,
            "aura": f.aura,
            "definition": f.definition,
        }
        for f in schema.features(level)
    ]


@router.get("/predictor/schema")
def get_schema(
    level: Literal["movie", "scene", "song"] = "movie",
    format: Literal["summary", "jsonschema"] = "summary",
) -> dict[str, Any]:
    schema = load_predictor()
    if format == "jsonschema":
        return schema.json_schema(level)
    return {
        "version": schema.version,
        "hash": schema.hash,
        "groups": {k: g.model_dump() for k, g in schema.groups.items()},
        "levels": {lv: _feature_meta(schema, lv) for lv in schema.levels},
    }


def load_features(
    session: Session, settings: Settings, movie: Movie, schema: PredictorSchema
) -> dict[str, Any]:
    """The stored export for this schema version, else one computed now."""
    row = session.scalars(
        select(PredictorFeatures).where(
            PredictorFeatures.movie_id == movie.id,
            PredictorFeatures.schema_version == schema.version,
        )
    ).first()
    if row is not None and row.features:
        scenes = [
            r.features
            for r in session.scalars(
                select(PredictorSceneFeatures)
                .where(
                    PredictorSceneFeatures.movie_id == movie.id,
                    PredictorSceneFeatures.schema_version == schema.version,
                )
                .order_by(PredictorSceneFeatures.scene_idx)
            )
        ]
        songs = [
            r.features
            for r in session.scalars(
                select(PredictorSongFeatures)
                .where(
                    PredictorSongFeatures.movie_id == movie.id,
                    PredictorSongFeatures.schema_version == schema.version,
                )
                .order_by(PredictorSongFeatures.song_idx)
            )
        ]
        at = row.updated_at or row.created_at
        return {
            "stored": True,
            "computed_at": at.isoformat(timespec="seconds") if at else None,
            "features": dict(row.features),
            "provenance": dict(row.provenance or {}),
            "validation": dict(row.validation or {}),
            "prediction": dict(row.prediction or {}),
            "scenes": scenes,
            "songs": songs,
        }
    inp = pf.gather(session, movie.id, movie_dir(settings.amm_data_dir, movie.id))
    feats, prov = pf.movie_features(inp, schema)
    scenes = pf.scene_features(inp, schema)
    songs = pf.song_features(inp, schema)
    return {
        "stored": False,
        "computed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "features": feats,
        "provenance": prov,
        "validation": validation_report(schema, feats, scenes, songs),
        "prediction": dict(row.prediction or {}) if row is not None else {},
        "scenes": scenes,
        "songs": songs,
        "ready": inp.scorecard is not None,
    }


@router.get("/movies/{movie_id}/features", response_model=None)
def get_features(
    movie_id: int,
    format: Literal["json", "csv", "parquet"] = "json",
    level: Literal["movie", "scene", "song"] = "movie",
    pre_release_only: bool = False,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any] | Response:
    m = _get_movie(session, movie_id)
    schema = load_predictor()
    data = load_features(session, settings, m, schema)
    feats = data["features"]
    if pre_release_only:
        feats = schema.pre_release(feats)
    doc = pe.document(
        schema,
        movie_id=m.id,
        title=m.title,
        features=feats,
        provenance=data["provenance"],
        validation=data["validation"],
        scenes=data["scenes"],
        songs=data["songs"],
        computed_at=data["computed_at"],
        pre_release_only=pre_release_only,
    )
    if format == "json" and level == "movie":
        doc["stored"] = data["stored"]
        doc["prediction"] = data["prediction"] or None
        return doc
    movie_row = dict(feats)
    if pre_release_only:  # csv / parquet keep their columns: post-release values are blanked
        movie_row = {k: (v if k in feats else None) for k, v in data["features"].items()}
    body = pe.render(
        schema,
        format,
        level,
        movie_id=m.id,
        title=m.title,
        movie_row=movie_row,
        scenes=data["scenes"],
        songs=data["songs"],
        doc=doc,
    )
    name = {"movie": "features", "scene": "scenes", "song": "songs"}[level]
    suffix = "-pre" if pre_release_only else ""
    return Response(
        content=body,
        media_type=pe.MEDIA_TYPES[format],
        headers={
            "Content-Disposition": (
                f'attachment; filename="movie-{m.id}-{name}{suffix}-v{schema.version}.{format}"'
            )
        },
    )


# -- Send to AuraPredictor ----------------------------------------------------------------------
class PredictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release_date: str | None = None
    budget: float | None = None
    overrides: dict[str, Any] = {}


def _url(settings: Settings, schema: PredictorSchema) -> str:
    return ap.base_url(schema.aura_predictor, settings.aura_predictor_url)


def _inputs(
    data: dict[str, Any], m: Movie, schema: PredictorSchema, user: dict[str, Any] | None
) -> tuple[dict[str, Any], dict[str, str]]:
    return ap.inputs(
        data["features"],
        title=m.title,
        tmdb=dict(m.tmdb or {}),
        cfg=schema.aura_predictor,
        user=user,
    )


@router.get("/movies/{movie_id}/predictor")
def get_predictor(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    schema = load_predictor()
    data = load_features(session, settings, m, schema)
    inp, src = _inputs(data, m, schema, None)
    return {
        "movie_id": m.id,
        "inputs": inp,
        "sources": src,
        "missing": ap.missing(inp, schema.aura_predictor),
        "user_keys": list(ap.USER_KEYS),
        "rating": data["features"].get("va_rating"),
        "verdict": data["features"].get("va_verdict"),
        "request_fields": dict(schema.aura_predictor.request),
        "endpoint": _url(settings, schema) + schema.aura_predictor.path,
        "budget_unit": schema.aura_predictor.budget_unit,
        "required": list(schema.aura_predictor.required),
        "ratings": ap.ratings(data["features"].get("va_rating"), schema.aura_predictor),
        "rating_ceiling": schema.aura_predictor.rating_ceiling,
        "last": data["prediction"] or None,
    }


@router.post("/movies/{movie_id}/predictor/predict")
def post_predict(
    movie_id: int,
    body: PredictIn,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    transport: Any = Depends(get_transport),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    if body.release_date and not _DATE.match(body.release_date):
        raise HTTPException(422, "release_date must be YYYY-MM-DD")
    if body.budget is not None and body.budget <= 0:
        raise HTTPException(422, "budget must be > 0")
    unknown = sorted(set(body.overrides) - set(ap.INPUT_KEYS))
    if unknown:
        raise HTTPException(422, f"unknown inputs {unknown}")
    schema = load_predictor()
    data = load_features(session, settings, m, schema)
    user = {**body.overrides, "release_date": body.release_date, "budget": body.budget}
    inp, src = _inputs(data, m, schema, user)
    gaps = ap.missing(inp, schema.aura_predictor)
    if gaps:
        return {
            "status": "incomplete",
            "message": f"fill in {', '.join(gaps)} first",
            "missing": gaps,
            "request": ap.request_body(
                inp, schema.aura_predictor, data["features"].get("va_rating")
            ),
            "bands": [],
            "chosen": None,
            "rating": data["features"].get("va_rating"),
        }
    out = ap.predict(
        inp,
        rating=data["features"].get("va_rating"),
        cfg=schema.aura_predictor,
        url=_url(settings, schema),
        transport=transport,
    )
    out["sources"] = src
    row = session.scalars(
        select(PredictorFeatures).where(
            PredictorFeatures.movie_id == m.id, PredictorFeatures.schema_version == schema.version
        )
    ).first()
    if row is not None and out["status"] == "ok":
        row.prediction = out
    return out


@router.get("/predictor/health")
def predictor_health(
    settings: Settings = Depends(get_settings), transport: Any = Depends(get_transport)
) -> dict[str, Any]:
    schema = load_predictor()
    return ap.health(schema.aura_predictor, _url(settings, schema), transport)


# -- Compare ------------------------------------------------------------------------------------
@router.get("/compare")
def compare(
    ids: str = Query(..., description="2-4 movie ids, comma separated"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.api.report import _scorecard

    schema = load_predictor()
    try:
        mids = list(dict.fromkeys(int(x) for x in ids.split(",") if x.strip()))
    except ValueError as e:
        raise HTTPException(422, "ids must be comma-separated integers") from e
    if not 2 <= len(mids) <= schema.compare.max_movies:
        raise HTTPException(422, f"pick 2 to {schema.compare.max_movies} movies")
    movies, feats, arcs, songs = [], [], [], []
    for mid in mids:
        m = _get_movie(session, mid)
        sc = _scorecard(session, mid)
        data = load_features(session, settings, m, schema)
        f = data["features"]
        feats.append(f)
        movies.append(
            {
                "id": m.id,
                "title": m.title,
                "year": m.year,
                "poster_url": poster_url(m),
                "ready": sc is not None,
                "rating": f.get("va_rating"),
                "verdict": f.get("va_verdict"),
                "arc_shape": f.get("arc_shape"),
                "runtime_min": f.get("runtime_min"),
            }
        )
        arc = cmp.resample_arc(
            (sc.metrics or {}).get("arc") if sc else None, schema.compare.arc_points
        )
        arcs.append(
            {
                "movie_id": m.id,
                "engagement": arc["engagement"] if arc else None,
                "fortune": arc["fortune"] if arc else None,
            }
        )
        songs.append({"movie_id": m.id, "songs": cmp.song_rows(data["songs"])})
    n = schema.compare.arc_points
    return {
        "schema_version": schema.version,
        "movies": movies,
        "arcs": {"x": [round(i / (n - 1), 4) for i in range(n)], "series": arcs},
        "scorecard": cmp.scorecard_rows(schema, feats),
        "songs": songs,
        "features": cmp.feature_diff(schema, feats),
        "groups": {k: g.label for k, g in schema.groups.items()},
    }
