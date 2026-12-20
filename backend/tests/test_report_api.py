"""P17 end to end: the `movie_scorecard` stage on two synthetic films in the DB, then the Movie
Report (with comparables), Scenes Explorer and People endpoints. No models, no LLM calls."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import (
    Character,
    Credit,
    FaceTrack,
    Movie,
    MovieScorecard,
    Person,
    Scene,
    Song,
    Utterance,
)
from amm.pipeline import default_registry
from amm.pipeline.profiles import load_pipeline_config
from amm.pipeline.stage import MovieInfo, StageContext
from amm.taxonomy.loader import load_emotions

pytestmark = pytest.mark.db

DUR = 2400.0
FAMS = [f.id for f in load_emotions().families]


def _write_steps(base: Path, lift: float) -> None:
    t = np.arange(int(DUR), dtype=float)
    eng = np.full_like(t, 50.0 + lift)
    eng[2000:2300] = 80.0 + lift  # climax
    cols: dict[str, Any] = {
        "t": t,
        "scene": (t // 300).astype(np.int32),
        "engagement": eng,
        "risk": np.zeros_like(t),
    }
    x = t / DUR
    for f in FAMS:
        cols[f"i_{f}"] = np.full_like(t, 0.01)
    cols["i_sadness"] = 0.5 * (1 - x)
    cols["i_joy"] = 0.5 * x
    for r in ("laugh", "whistle", "applause", "gasp", "tears", "cringe", "boredom"):
        cols[f"r_{r}"] = np.zeros_like(t)
    (base / "audience").mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(cols), base / "audience" / "steps.parquet")
    (base / "audience" / "reactions.json").write_text(
        json.dumps({"markers": [{"t": 2100.0, "kind": "whistle", "p": 0.7, "scene": 7}]})
    )
    (base / "audience" / "summary.json").write_text(
        json.dumps({"film": {"interval_reset_s": 1200}})
    )
    (base / "faces").mkdir(parents=True, exist_ok=True)


def make_film(sf: sessionmaker[Session], st: Settings, title: str, lift: float) -> int:
    with sf.begin() as s:
        m = Movie(
            title=title,
            source_path=f"/nonexistent/{title}.mkv",
            duration_s=DUR,
            fps=24,
            year=2024,
            tmdb={
                "poster_file": "w342/p.jpg",
                "backdrop_file": "w780/b.jpg",
                "genres": ["Action"],
                "vote_average": 7.1,
            },
        )
        s.add(m)
        s.flush()
        mid = m.id
        for i in range(8):
            types = (
                [{"type": "climax", "confidence": 0.9}, {"type": "fight", "confidence": 0.8}]
                if i == 7
                else (
                    [{"type": "song", "confidence": 0.8}]
                    if i == 3
                    else [{"type": "exposition", "confidence": 0.5}]
                )
            )
            s.add(
                Scene(
                    movie_id=mid,
                    idx=i,
                    start_s=i * 300.0,
                    end_s=(i + 1) * 300.0,
                    source="auto",
                    scene_types=types,
                    summary=f"scene {i + 1}",
                    expressed_emotion={
                        "family": "anger" if i == 7 else "calm",
                        "nuance": "rage" if i == 7 else "serenity",
                    },
                    audience_emotion={"family": "heroism" if i == 7 else "calm", "nuance": None},
                    engagement={"mean": 80.0 if i == 7 else 50.0},
                    scores={
                        "emotion": {"value": 70.0 if i == 7 else 40.0},
                        "craft_overall": {"value": 60.0},
                        "craft": {"pacing": {"value": 60.0}},
                        "memorability": {"value": 70.0 if i == 7 else 30.0},
                        "rubric": {"id": "climax", "label": "Climax", "value": 77.0}
                        if i == 7
                        else {},
                        "rubrics": [{"id": "climax", "value": 77.0, "criteria": []}]
                        if i == 7
                        else [],
                        "drag": {"flag": i == 2},
                        "skippable": {"value": 10.0},
                        "novelty": {"value": 50.0},
                    },
                )
            )
        p = Person(name=f"Actor {title}", tmdb_id=None, data={"profile_file": "w185/a.jpg"})
        s.add(p)
        s.flush()
        hero = Character(
            movie_id=mid,
            person_id=p.id,
            character_name="Hero",
            screen_time_s=600.0,
            is_lead=True,
            lead_rank=1,
            first_appearance_s=30.0,
            story_role="hero",
            stats={"dialogue_s": 120.0, "scenes": [0, 7]},
        )
        vil = Character(
            movie_id=mid,
            character_name="Villain",
            screen_time_s=300.0,
            is_lead=True,
            lead_rank=2,
            first_appearance_s=600.0,
            story_role="villain",
        )
        s.add_all([hero, vil])
        s.flush()
        s.add(FaceTrack(movie_id=mid, track_id=1, start_s=30.0, end_s=630.0, character_id=hero.id))
        s.add(FaceTrack(movie_id=mid, track_id=2, start_s=600.0, end_s=900.0, character_id=vil.id))
        s.add(
            Credit(
                movie_id=mid,
                person_id=p.id,
                role="actor",
                character="Hero",
                source="tmdb",
                billing_order=1,
                data={
                    "track_record": {
                        "before": "2024-01-01",
                        "acting": {"prior": {"films": 12, "lead_films": 5, "mean_rating": 6.8}},
                    }
                },
            )
        )
        s.add(
            Credit(
                movie_id=mid,
                raw_name="Dir Ector",
                role="director",
                source="ocr",
                data={"name": "Dir Ector"},
            )
        )
        s.add(
            Song(
                movie_id=mid,
                idx=0,
                start_s=900.0,
                end_s=1100.0,
                presentation="performance",
                scores={"overall": {"value": 66.0}, "virality": {"value": 55.0}},
                placement={"speed_breaker_risk": 0.1},
            )
        )
        s.add(
            Utterance(
                movie_id=mid,
                idx=0,
                start_s=2100.0,
                end_s=2103.0,
                kind="dialogue",
                text_original="this ends now",
                text_en="this ends now",
                language="en",
                impact={"kinds": {"quotable": 0.9}},
            )
        )
    base = movie_dir(st.amm_data_dir, mid)
    _write_steps(base, lift)
    (base / "faces" / "characters.json").write_text(
        json.dumps(
            {
                "scenes": [
                    {
                        "idx": 7,
                        "characters": [
                            {"id": hero.id, "screen_s": 200.0},
                            {"id": vil.id, "screen_s": 90.0},
                        ],
                    }
                ]
            }
        )
    )
    return mid


def run_stage(sf: sessionmaker[Session], st: Settings, mid: int) -> dict[str, Any]:
    reg = default_registry()
    cfg = reg.get("movie_scorecard").config_model.model_validate(
        load_pipeline_config().raw_stage_config("movie_scorecard", "standard")
    )
    info = MovieInfo(mid, "t", Path("/nonexistent/x.mkv"), None, DUR, ("en",), "standard")
    ctx = StageContext(
        info, movie_dir(st.amm_data_dir, mid), cfg, {}, "movie_scorecard", "test", _sessions=sf
    )
    out: dict[str, Any] = reg.get("movie_scorecard")().run(ctx)
    return out


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_scorecard_stage_and_report(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    a = make_film(sf, pipe_settings, "Strong", 8.0)
    b = make_film(sf, pipe_settings, "Weak", -12.0)

    before = client.get(f"/api/movies/{a}/report").json()
    assert before["ready"] is False and before["scorecard"] is None
    assert before["comparables"]["ready"] is False

    out = run_stage(sf, pipe_settings, a)
    assert out["metrics"]["arc_shape"] == "rags_to_riches" and out["metrics"]["rating"] is not None
    assert (movie_dir(pipe_settings.amm_data_dir, a) / "scorecard" / "scorecard.json").is_file()
    run_stage(sf, pipe_settings, a)  # idempotent: one row per version
    run_stage(sf, pipe_settings, b)
    with sf() as s:
        rows = list(s.scalars(select(MovieScorecard).where(MovieScorecard.movie_id == a)))
        assert len(rows) == 1 and rows[0].rationale and rows[0].segment_rubrics["segments"]

    r = client.get(f"/api/movies/{a}/report").json()
    sc = r["scorecard"]
    assert r["ready"] and "features" not in sc
    assert r["movie"]["backdrop_url"].endswith("w780/b.jpg")
    assert sc["metrics"]["climax_payoff"]["inputs"]["basis"] == "climax-typed scenes"
    assert sc["metrics"]["interval_hook"]["inputs"]["interval_s"] == 1200
    assert sc["metrics"]["hero_villain_balance"]["value"] == 0.5
    assert sc["metrics"]["songs"]["count"] == 1
    hero = next(c for c in r["cast"] if c["character"] == "Hero")
    assert hero["actor"]["track_record"]["films"] == 12 and hero["role"] == "hero"
    assert r["crew"][0]["role"] == "director" and r["crew"][0]["name"] == "Dir Ector"
    comp = r["comparables"]
    assert comp["ready"] and comp["items"][0]["movie_id"] == b
    assert comp["items"][0]["rating"] < sc["rating"]["value"]
    assert 0 < comp["items"][0]["similarity"] <= 1 and comp["items"][0]["closest_on"]

    lib = {m["id"]: m for m in client.get("/api/movies").json()["items"]}
    assert lib[a]["overall_rating"] == sc["rating"]["value"]
    assert lib[a]["verdict"] == sc["verdict"] and lib[a]["top_emotions"]


def test_scenes_table_and_people(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    mid = make_film(sf, pipe_settings, "Table", 0.0)
    run_stage(sf, pipe_settings, mid)
    t = client.get(f"/api/movies/{mid}/scenes/table").json()
    assert len(t["rows"]) == 8
    last = t["rows"][7]
    assert last["flags"] == {"song": False, "fight": True, "comedy": False}
    assert last["scores"]["rubric"] == 77.0 and last["scores"]["rubric_label"] == "Climax"
    assert [c["name"] for c in last["characters"]] == ["Hero", "Villain"]
    assert t["rows"][3]["flags"]["song"] and t["rows"][3]["song_idx"] == 0
    assert t["rows"][2]["scores"]["drag"] is True
    assert {"type": "climax", "label": "Climax"} in t["facets"]["types"]
    assert "anger" in t["facets"]["families"] and t["facets"]["nuances"]["anger"] == ["rage"]
    assert t["facets"]["characters"][0]["name"] == "Hero"

    p = client.get(f"/api/movies/{mid}/people").json()
    assert p["scorecard"] is True
    hero = next(c for c in p["characters"] if c["name"] == "Hero")
    assert hero["story_role"] == "hero" and hero["credit"]["track_record"]["films"] == 12
    assert len(hero["presence"]) == 160 and max(hero["presence"]) > 0.9
    assert hero["emotional_range"]["readings"] == 0

    assert client.get("/api/movies/999999/report").status_code == 404
    assert client.get("/api/movies/999999/scenes/table").status_code == 404
