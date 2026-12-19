"""P14 end to end on the P13 synthetic film ("Village Hero"): the LLM stages replay their
recorded answers (no live calls), synthetic P06/P11 series are added, then `audience_model` and
`scene_scores` run, and the API serves the curve, reaction markers, the per-scene breakdown,
feedback (annotations) and the benchmark library."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Scene
from amm.pipeline import default_registry
from amm.pipeline.profiles import load_pipeline_config
from amm.pipeline.stage import MovieInfo, StageContext
from amm.services import benchmarks as bm
from amm.services.series import write_series
from tests.test_story_pipeline import DURATION, _ctx, _run, make_film

pytestmark = pytest.mark.db


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _plain(sf: sessionmaker[Session], st: Settings, mid: int, stage: str) -> StageContext:
    cls = default_registry().get(stage)
    cfg = cls.config_model.model_validate(
        load_pipeline_config().raw_stage_config(stage, "standard")
    )
    info = MovieInfo(
        mid,
        "Village Hero (test)",
        Path("/nonexistent/test.mkv"),
        None,
        DURATION,
        ("en",),
        "standard",
    )
    return StageContext(info, movie_dir(st.amm_data_dir, mid), cfg, {}, stage, "test", _sessions=sf)


def add_signals(sf: sessionmaker[Session], st: Settings, mid: int) -> None:
    """Expressed emotion + audio: a calm temple talk (200-360 s) and a loud, cheering climax."""
    t = np.arange(0, 600, 0.5)
    climax = t >= 470
    temple = (t >= 200) & (t < 360)
    arousal = np.where(climax, 0.85, np.where(temple, 0.2, 0.5))
    inten = np.where(climax, 80.0, np.where(temple, 8.0, 40.0))
    fams = {
        f: np.full(t.size, 0.02)
        for f in ("joy", "sadness", "fear", "anger", "heroism", "tension", "calm")
    }
    fams["heroism"] = np.where(climax, 0.6, 0.05)
    fams["calm"] = np.where(temple, 0.5, 0.05)
    t1 = np.arange(0, 600, 1.0)
    cheer = np.where((t1 >= 580) & (t1 < 595), 0.7, 0.0)
    loud = np.where(t1 >= 470, -14.0, np.where((t1 >= 200) & (t1 < 360), -30.0, -22.0))
    base = movie_dir(st.amm_data_dir, mid)
    with sf.begin() as s:
        write_series(
            s,
            base,
            mid,
            "emotion.affect",
            t,
            {"arousal": arousal, "intensity": inten, "valence": np.zeros(t.size)},
            2.0,
        )
        write_series(s, base, mid, "emotion.expressed", t, fams, 2.0)
        write_series(s, base, mid, "audio.events", t1, {"cheering": cheer}, 1.0)
        write_series(s, base, mid, "audio.loudness", t1, {"short_term": loud}, 1.0)


def test_audience_and_scores_end_to_end(
    sf: sessionmaker[Session], pipe_settings: Settings, client: TestClient
) -> None:
    st = pipe_settings
    mid = make_film(sf, st)
    _run("refine_scenes", _ctx(sf, st, mid, "refine_scenes", split_above_s=200.0))
    _run("scene_understanding", _ctx(sf, st, mid, "scene_understanding"))
    _run("roles", _ctx(sf, st, mid, "roles"))
    add_signals(sf, st, mid)

    out = _run("audience_model", _plain(sf, st, mid, "audience_model"))
    assert out["metrics"]["scenes"] == 5
    with sf() as s:
        rows = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
    eng = [r.engagement for r in rows]
    assert all(e.get("rationale") and e.get("reactions") for e in eng)
    # the calm temple talk is the low point, the climax fight the high point
    means = [e["mean"] for e in eng]
    assert means[2] == min(means) and means[4] == max(means), means
    assert rows[4].audience_emotion["family"] in ("heroism", "tension")
    assert rows[4].audience_emotion["sources"]["llm"]["why"]

    out = _run("scene_scores", _plain(sf, st, mid, "scene_scores"))
    assert out["metrics"]["scenes"] == 5
    with sf() as s:
        rows = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
    sc = [r.scores for r in rows]
    for x in sc:
        for k in ("emotion", "memorability", "skippable", "drag", "novelty"):
            assert x[k]["rationale"], k
        assert set(x["craft"]) == {
            "pacing",
            "cinematography",
            "bgm_fit",
            "sound",
            "performance",
            "dialogue",
        }
    assert sc[4]["emotion"]["value"] > sc[2]["emotion"]["value"]
    hero = next(r for r in sc[0]["rubrics"] if r["id"] == "hero_intro")
    assert hero["criteria"] and 0 <= hero["value"] <= 100
    assert sc[0]["novelty"]["basis"] in ("film", "none")

    # --- API -----------------------------------------------------------------------------
    r = client.get(f"/api/movies/{mid}/audience").json()
    assert r["available"] and r["summary"]["film"]["mean"] > 0 and r["scores"]["scenes"] == 5
    seg = client.get(f"/api/movies/{mid}/segments", params={"kinds": "scene,reaction"}).json()
    scene0 = seg["kinds"]["scene"]["items"][0]["data"]
    assert scene0["scores"]["emotion"] is not None and scene0["audience"]["family"]
    assert scene0["engagement"]["mean"] is not None
    rx = seg["kinds"]["reaction"]["items"]
    assert all(
        x["group"] in ("laugh", "whistle", "applause", "gasp", "tears", "cringe", "boredom", "drop")
        for x in rx
    )
    ser = client.get(f"/api/movies/{mid}/series", params={"keys": "audience.engagement"}).json()
    assert [x["key"] for x in ser["series"]] == ["audience.engagement"]

    full = client.get(f"/api/movies/{mid}/scenes/4/scores").json()
    assert full["available"] and full["scores"]["craft"]["pacing"]["inputs"]
    assert full["engagement"]["contrib"] and full["feedback"] == []

    # feedback: 👍 and ✏️ become annotations; a correction needs a value; undo deletes
    bad = client.post(
        f"/api/movies/{mid}/scores/feedback",
        json={"scene_idx": 4, "score": "emotion", "verdict": "correct"},
    )
    assert bad.status_code == 422
    assert (
        client.post(
            f"/api/movies/{mid}/scores/feedback",
            json={"scene_idx": 4, "score": "bogus", "verdict": "confirm"},
        ).status_code
        == 422
    )
    ok = client.post(
        f"/api/movies/{mid}/scores/feedback",
        json={"scene_idx": 4, "score": "emotion", "verdict": "confirm"},
    )
    assert ok.status_code == 201 and ok.json()["model_value"] == sc[4]["emotion"]["value"]
    fix = client.post(
        f"/api/movies/{mid}/scores/feedback",
        json={
            "scene_idx": 4,
            "score": "craft.pacing",
            "verdict": "correct",
            "value": 20,
            "note": "drags",
        },
    ).json()
    assert fix["value"] == 20 and fix["scene_idx"] == 4
    rub = client.post(
        f"/api/movies/{mid}/scores/feedback",
        json={"scene_idx": 0, "score": "rubric:hero_intro", "verdict": "confirm"},
    )
    assert rub.status_code == 201
    lst = client.get(f"/api/movies/{mid}/scores/feedback", params={"scene_idx": 4}).json()
    assert {x["score"] for x in lst["items"]} == {"emotion", "craft.pacing"}
    assert len(client.get(f"/api/movies/{mid}/scenes/4/scores").json()["feedback"]) == 2
    assert client.delete(f"/api/movies/{mid}/scores/feedback/{fix['id']}").status_code == 200
    with sf() as s:
        n = len(
            list(
                s.scalars(
                    select(Annotation).where(
                        Annotation.movie_id == mid, Annotation.target_type == "scene_score"
                    )
                )
            )
        )
    assert n == 2

    # --- benchmark library: a second analysed film becomes the novelty reference ------------
    with sf.begin() as s:
        b = bm.add(s, mid, label="hit", note="test", lookup=False)
        assert b.label == "hit" and b.source == "manual"
        with pytest.raises(bm.BenchmarkError):
            bm.add(s, mid, label="smash")
    assert client.get("/api/benchmarks").json()["items"][0]["label"] == "hit"
    with sf() as s:
        assert bm.reference_scenes(s, st.amm_data_dir, mid, "any") == []  # itself excluded
    with sf.begin() as s:
        assert bm.remove(s, mid) and not bm.remove(s, mid)
