"""Rating outlook API (P22) on synthetic films: the scorecard stage runs for real, then the
outlook, the real-rating endpoint and calibration (propose → activate → rollback).

AuraPredictor's india_movies table is read (read-only) for the base rate when present; nothing
here calls an external API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import ModelVersion, Movie, MovieScorecard, RatingTruth
from amm.services import rating_outlook as ro
from amm.taxonomy.outlook import load_outlook
from tests.test_report_api import make_film, run_stage


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    with sf.begin() as s:
        s.execute(delete(ModelVersion).where(ModelVersion.kind == ro.KIND))
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    with sf.begin() as s:
        s.execute(delete(ModelVersion).where(ModelVersion.kind == ro.KIND))


def test_outlook_of_a_scored_film(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    mid = make_film(sf, pipe_settings, "Outlook", 0.0)
    run_stage(sf, pipe_settings, mid)
    r = client.get(f"/api/movies/{mid}/outlook")
    assert r.status_code == 200, r.text
    o = r.json()
    est = o["estimate"]
    assert est["status"] == "provisional" and est["model_version"] is None
    assert 1 <= est["low"] <= est["value"] <= est["high"] <= 10
    assert o["va"]["value"] == est["va_rating"]
    assert o["readiness"]["needed"] == load_outlook().calibration.min_films
    for x in o["improvements"]:
        assert x["impact_rating"] > 0 and x["suggestion"] and "{" not in x["suggestion"]
    assert o["potential"]["value"] >= est["value"]
    assert o["expectations"]["items"]
    # make_film's TMDB vote average has too few votes to be a real rating
    assert o["truth"]["best"] is None

    r = client.put(f"/api/movies/{mid}/outlook/truth", json={"imdb_rating": 11})
    assert r.status_code == 422
    r = client.put(
        f"/api/movies/{mid}/outlook/truth",
        json={"imdb_rating": 7.25, "imdb_votes": 4200, "imdb_id": "tt1234567"},
    )
    assert r.status_code == 200
    o = r.json()
    assert o["truth"]["best"]["source"] == "imdb" and o["truth"]["best"]["value"] == 7.2
    assert o["estimate"]["vs_truth"] == pytest.approx(o["estimate"]["value"] - 7.2, abs=0.01)
    assert o["readiness"]["rated_films"] == 1
    r = client.put(f"/api/movies/{mid}/outlook/truth", json={"imdb_rating": None})
    assert r.json()["truth"]["best"] is None
    assert client.get("/api/movies/999999/outlook").status_code == 404


def test_outlook_without_a_scorecard(sf: sessionmaker[Session], client: TestClient) -> None:
    with sf.begin() as s:
        m = Movie(title="Unscored", source_path="/nonexistent/u.mkv", duration_s=10.0)
        s.add(m)
        s.flush()
        mid = m.id
    o = client.get(f"/api/movies/{mid}/outlook").json()
    assert o["estimate"] is None and "movie_scorecard" in o["why"]


def _film(s: Session, i: int, va: float, comps: dict[str, float]) -> int:
    m = Movie(
        title=f"Cal {i}",
        source_path=f"/nonexistent/cal{i}.mkv",
        duration_s=100.0,
        tmdb={"original_language": "ta"},
    )
    s.add(m)
    s.flush()
    s.add(
        MovieScorecard(
            movie_id=m.id,
            version="1",
            metrics={
                "rating": {
                    "value": va,
                    "components": {k: {"value": v, "weight": 0.1} for k, v in comps.items()},
                    "penalties": dict.fromkeys(ro.PENALTIES, 0.0),
                }
            },
        )
    )
    return m.id


def test_calibration_proposes_activates_and_rolls_back(
    sf: sessionmaker[Session], client: TestClient
) -> None:
    cfg = load_outlook()
    n = cfg.calibration.min_films + 4
    with sf.begin() as s:
        base = ro.BaseRates(s, cfg).get("tamil").mean
        # too few rated films first
        ids = [_film(s, i, 3.0 + 5.0 * i / (n - 1), {"engagement": 30 + 5 * i}) for i in range(n)]
    st = client.post("/api/outlook/calibration").json()
    assert st["version"]["status"] == "insufficient" and st["rated_films"] == 0
    vid = st["version"]["id"]
    assert client.post(f"/api/outlook/calibration/{vid}/activate").status_code == 409

    with sf.begin() as s:
        for i, mid in enumerate(ids):
            va = 3.0 + 5.0 * i / (n - 1)
            # real ratings move 1.2 points per VA point: steeper than the provisional 0.5
            s.add(RatingTruth(movie_id=mid, imdb_rating=round(base + 1.2 * (va - 6.0), 1)))
    st = client.post("/api/outlook/calibration").json()
    v = st["version"]
    assert v["status"] == "proposed" and v["n_samples"] == n
    rep: dict[str, Any] = v["report"]
    assert rep["status"] == "improves" and rep["chosen"] == "affine"
    assert rep["loo_mae"]["affine"] < rep["loo_mae"]["provisional"]
    before = client.get(f"/api/movies/{ids[0]}/outlook").json()["estimate"]
    st = client.post(f"/api/outlook/calibration/{v['id']}/activate").json()
    assert st["active"]["id"] == v["id"]
    after = client.get(f"/api/movies/{ids[0]}/outlook").json()["estimate"]
    assert after["status"] == "calibrated" and after["model_version"] == v["version"]
    truth0 = base + 1.2 * (3.0 - 6.0)
    assert abs(after["value"] - truth0) < abs(before["value"] - truth0)
    client.post("/api/outlook/calibration/rollback")
    assert client.get("/api/outlook/calibration").json()["active"] is None


def test_candidates_endpoint(client: TestClient) -> None:
    r = client.get("/api/outlook/candidates", params={"language": "tamil", "per_band": 2})
    assert r.status_code == 200
    films = r.json()["films"]
    assert len(films) <= 8
    for f in films:
        assert f["rating_range"] >= load_outlook().prior.min_rating_range
