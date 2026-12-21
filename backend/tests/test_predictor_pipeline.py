"""P19 end to end on synthetic films (the P17 report fixtures): the `predictor_export` stage, its
rows, files and flat view; the features API in every format; "Send to AuraPredictor" with a mock
transport (up, down, incomplete); and Compare. No models, no network."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import jsonschema  # type: ignore[import-untyped]
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from amm.api import predictor as predictor_api
from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import (
    Credit,
    Movie,
    PredictorFeatures,
    PredictorSceneFeatures,
    PredictorSongFeatures,
    ValidationResult,
)
from amm.pipeline import default_registry
from amm.pipeline.stage import MovieInfo, StageContext
from amm.taxonomy.predictor import load_predictor
from tests.test_report_api import DUR, make_film, run_stage

pytestmark = pytest.mark.db
SCHEMA = load_predictor()


def export(sf: sessionmaker[Session], st: Settings, mid: int) -> dict[str, Any]:
    reg = default_registry()
    stage = reg.get("predictor_export")
    info = MovieInfo(mid, "t", Path("/nonexistent/x.mkv"), None, DUR, ("en",), "standard")
    ctx = StageContext(
        info,
        movie_dir(st.amm_data_dir, mid),
        stage.config_model(),
        {},
        "predictor_export",
        "test",
        _sessions=sf,
    )
    out: dict[str, Any] = stage().run(ctx)
    return out


def add_track_and_social(sf: sessionmaker[Session], mid: int) -> None:
    with sf.begin() as s:
        c = s.scalars(select(Credit).where(Credit.movie_id == mid, Credit.role == "actor")).one()
        tr = dict((c.data or {}).get("track_record") or {})
        tr["as_lead"] = {
            "prior": {
                "films": 7,
                "hit_rate": 0.43,
                "recent": [
                    {"verdict": "hit"},
                    {"verdict": "flop"},
                    {"verdict": "hit"},
                    {"verdict": "flop"},
                ],
            }
        }
        c.data = {**(c.data or {}), "track_record": tr}
        m = s.get(Movie, mid)
        assert m is not None
        m.tmdb = {**(m.tmdb or {}), "release_date": "2026-11-20"}  # the "prior" cut-off
        for key, metric, obs, n in (
            ("film", "approval", 74.0, 120),
            ("film", "readme_score", 60.0, 120),
        ):
            s.add(
                ValidationResult(
                    movie_id=mid,
                    target_type="movie",
                    target_key=key,
                    metric=metric,
                    predicted=55.0,
                    observed=obs,
                    n_posts=n,
                )
            )
        s.add(
            ValidationResult(
                movie_id=mid,
                target_type="segment",
                target_key="climax",
                metric="approval",
                predicted=60.0,
                observed=88.0,
                n_posts=9,
            )
        )


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_export_stage_rows_files_and_view(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    mid = make_film(sf, pipe_settings, "Exported", 5.0)
    run_stage(sf, pipe_settings, mid)
    add_track_and_social(sf, mid)

    # before the stage runs the API computes the record on request
    live = client.get(f"/api/movies/{mid}/features").json()
    assert live["stored"] is False and live["validation"]["valid"]

    out = export(sf, pipe_settings, mid)
    export(sf, pipe_settings, mid)  # idempotent
    assert (
        out["metrics"]["valid"] and out["metrics"]["scenes"] == 8 and out["metrics"]["songs"] == 1
    )
    with sf() as s:
        rows = list(s.scalars(select(PredictorFeatures).where(PredictorFeatures.movie_id == mid)))
        assert len(rows) == 1 and rows[0].schema_version == SCHEMA.version
        f = rows[0].features
        prov = rows[0].provenance
        assert rows[0].validation["valid"] and rows[0].provenance["va_rating"]["rationale"]
        n_scenes = s.scalar(
            text("SELECT count(*) FROM predictor_scene_features WHERE movie_id = :m"), {"m": mid}
        )
        assert n_scenes == 8
        assert (
            len(
                list(
                    s.scalars(
                        select(PredictorSongFeatures).where(PredictorSongFeatures.movie_id == mid)
                    )
                )
            )
            == 1
        )
        assert (
            s.scalars(select(PredictorSceneFeatures).where(PredictorSceneFeatures.scene_idx == 7))
            .one()
            .features["primary_type"]
            == "climax"
        )
        flat = {
            r.feature: r
            for r in s.execute(
                text("SELECT * FROM predictor_features_flat WHERE movie_id = :m"), {"m": mid}
            )
        }
    # the values
    assert f["lead_actor_name"] == "Actor Exported" and f["director_name"] == "Dir Ector"
    # AuraPredictor's history comes from its own (real, read-only) tables, which do not have
    # these synthetic people: like AuraPredictor, they are debuts (0 prior films, no ratio)
    assert f["track_record_as_of"] == "2026-11-20" and f["lead_actor_aura_name"] is None
    assert (
        f["lead_actor_prior_films_count"],
        f["lead_actor_hits_last3"],
        f["lead_actor_flops_last3"],
        f["lead_actor_hit_flop_ratio_last3"],
        f["lead_actor_movie_count"],
    ) == (0, 0, 0, None, None)
    assert "treats them as unknown" in prov["lead_actor_aura_name"]["rationale"]
    # our verdict-based hit rate still comes from the stored track record
    assert f["lead_actor_prior_hit_rate"] == 0.43 and f["lead_actor_career_films"] == 12
    assert f["song_count"] == 1 and f["song_max_overall"] == 66.0 and f["genres"] == ["Action"]
    assert f["social_approval"] == 74.0 and f["social_approval_gap"] == 19.0
    assert f["social_approval_climax"] == 88.0 and f["runtime_min"] == 40.0
    assert f["va_rating"] is not None and f["arc_shape"] == "rags_to_riches"
    # the flat view: one row per feature, typed, with group and availability from the catalog
    assert len(flat) == len(SCHEMA.keys())
    assert (
        flat["va_rating"].value_num == f["va_rating"]
        and flat["va_rating"].feature_group == "audience"
    )
    assert (
        flat["social_approval"].availability == "post"
        and flat["lead_actor_name"].value_text == "Actor Exported"
    )
    assert json.loads(flat["genres"].value_text) == ["Action"]

    # files on disk
    base = movie_dir(pipe_settings.amm_data_dir, mid) / "predictor"
    doc = json.loads((base / "features.json").read_text())
    assert doc["schema_version"] == SCHEMA.version and len(doc["scenes"]) == 8
    tab = pq.read_table(base / "scenes.parquet")
    assert (
        tab.num_rows == 8 and tab.schema.metadata[b"amm_schema_version"] == SCHEMA.version.encode()
    )
    assert (
        (base / "movie.csv")
        .read_text()
        .splitlines()[0]
        .startswith("movie_id,movie_title,schema_version,runtime_min")
    )

    # the acceptance check: the export validates against the published JSON Schema
    r = client.get(f"/api/movies/{mid}/features").json()
    assert r["stored"] is True
    js = client.get("/api/predictor/schema", params={"format": "jsonschema"}).json()
    jsonschema.Draft202012Validator(js).validate(r["features"])
    scene_js = client.get(
        "/api/predictor/schema", params={"format": "jsonschema", "level": "scene"}
    ).json()
    for row in r["scenes"]:
        jsonschema.Draft202012Validator(scene_js).validate(row)

    pre = client.get(f"/api/movies/{mid}/features", params={"pre_release_only": True}).json()
    assert "social_approval" not in pre["features"] and "va_rating" in pre["features"]
    res = client.get(f"/api/movies/{mid}/features", params={"format": "parquet", "level": "song"})
    assert res.status_code == 200 and "songs" in res.headers["content-disposition"]
    assert pq.read_table(io.BytesIO(res.content)).num_rows == 1
    res = client.get(
        f"/api/movies/{mid}/features", params={"format": "csv", "pre_release_only": True}
    )
    header, row = res.text.splitlines()[:2]
    cols = dict(zip(header.split(","), row.split(","), strict=False))
    assert cols["social_approval"] == "" and cols["va_rating"] != ""
    summary = client.get("/api/predictor/schema").json()
    assert summary["version"] == SCHEMA.version and "social" in summary["groups"]
    assert client.get("/api/movies/999999/features").status_code == 404


def test_send_to_aurapredictor(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    mid = make_film(sf, pipe_settings, "Sent", 0.0)
    run_stage(sf, pipe_settings, mid)
    export(sf, pipe_settings, mid)
    g = client.get(f"/api/movies/{mid}/predictor").json()
    assert g["inputs"]["lead_actor"] == "Actor Sent" and g["inputs"]["genre"] == "Action"
    assert "release_date" in g["missing"] and g["rating"] is not None and g["last"] is None

    assert "budget" in g["missing"] and g["required"][:2] == ["title", "release_date"]
    assert g["ratings"] == sorted({4.0, 6.0, 8.0, round(g["rating"], 1)})
    r = client.post(f"/api/movies/{mid}/predictor/predict", json={"budget": 30}).json()
    assert r["status"] == "incomplete" and r["missing"] == ["release_date"]
    assert (
        client.post(f"/api/movies/{mid}/predictor/predict", json={"budget": 0}).status_code == 422
    )
    assert (
        client.post(
            f"/api/movies/{mid}/predictor/predict", json={"release_date": "soon"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/movies/{mid}/predictor/predict",
            json={"release_date": "2027-01-14", "overrides": {"x": 1}},
        ).status_code
        == 422
    )

    sent: list[dict[str, Any]] = []

    def ok(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        req_body = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "movieName": req_body["movieName"],
                "releaseDate": req_body["releaseDate"],
                "language": req_body["language"],
                "modelVersion": "2026-11-14",
                "predictions": [
                    {"rating": r, "revenue": r * 1e6, "low": r * 6e5, "high": r * 1.7e6}
                    for r in req_body["ratings"]
                ],
                "notes": ["'Someone' has no earlier films in the data"],
            },
        )

    app.dependency_overrides[predictor_api.get_transport] = lambda: httpx.MockTransport(ok)
    body = {"release_date": "2027-01-14", "budget": 30, "overrides": {"director": "Someone"}}
    r = client.post(f"/api/movies/{mid}/predictor/predict", json=body).json()
    assert r["status"] == "ok", r
    band = r["bands"][r["chosen"]]
    assert band["rating"] == round(r["rating"], 1) and "scored our virtual-audience" in r["why"]
    assert r["model_version"] == "2026-11-14" and r["notes"] and band["currency"] == "USD"
    assert sent[0]["releaseDate"] == "2027-01-14" and sent[0]["director"] == "Someone"
    assert sent[0]["budget"] == 30 and sent[0]["leadActor"] == "Actor Sent"
    assert client.get(f"/api/movies/{mid}/predictor").json()["last"]["status"] == "ok"
    # a stage re-run keeps the last prediction
    export(sf, pipe_settings, mid)
    assert client.get(f"/api/movies/{mid}/features").json()["prediction"]["status"] == "ok"

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    app.dependency_overrides[predictor_api.get_transport] = lambda: httpx.MockTransport(down)
    r = client.post(f"/api/movies/{mid}/predictor/predict", json=body)
    assert r.status_code == 200 and r.json()["status"] == "unavailable"
    assert client.get("/api/predictor/health").json()["reachable"] is False
    # an unavailable call does not overwrite the last good prediction
    assert client.get(f"/api/movies/{mid}/predictor").json()["last"]["status"] == "ok"


def test_compare(sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient) -> None:
    a = make_film(sf, pipe_settings, "Alpha", 8.0)
    b = make_film(sf, pipe_settings, "Beta", -12.0)
    c = make_film(sf, pipe_settings, "Gamma", 0.0)
    for m in (a, b):
        run_stage(sf, pipe_settings, m)
    export(sf, pipe_settings, a)  # b and c are computed on request; c has no scorecard
    r = client.get("/api/compare", params={"ids": f"{a},{b},{c}"})
    assert r.status_code == 200
    d = r.json()
    assert [m["id"] for m in d["movies"]] == [a, b, c]
    assert [m["ready"] for m in d["movies"]] == [True, True, False]
    n = SCHEMA.compare.arc_points
    assert len(d["arcs"]["x"]) == n and d["arcs"]["x"][0] == 0 and d["arcs"]["x"][-1] == 1
    s0 = d["arcs"]["series"][0]
    assert len(s0["engagement"]) == n and s0["engagement"][-1] is not None
    assert d["arcs"]["series"][2]["engagement"] is None
    rating = next(r for r in d["scorecard"] if r["key"] == "va_rating")
    assert rating["deltas"][0] is None and rating["deltas"][1] < 0 and rating["values"][2] is None
    assert d["songs"][0]["songs"][0]["overall"] == 66.0
    keys = [f["key"] for f in d["features"]]
    assert len(keys) == len(SCHEMA.keys()) and d["features"][0]["spread"] is not None
    for bad in (f"{a}", f"{a},{b},{c},{a + 100},{a + 200}", "x,y"):
        assert client.get("/api/compare", params={"ids": bad}).status_code == 422
    assert client.get("/api/compare", params={"ids": f"{a},999999"}).status_code == 404
