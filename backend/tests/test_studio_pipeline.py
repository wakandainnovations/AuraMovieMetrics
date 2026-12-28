"""P27 end to end. A score cue goes through the real worker with weight-free models; a video clip's
declared stages and its review run on the P13 synthetic film's rows, against a second copy of that
film as the reference library. No live API calls."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_pipeline, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import (
    Benchmark,
    Character,
    Credit,
    Job,
    Movie,
    Person,
    Scene,
    StudioClip,
    StudioProject,
)
from amm.pipeline import default_registry
from amm.pipeline.clips import clip_registry
from amm.pipeline.profiles import PipelineConfig, deep_merge
from amm.pipeline.stage import MovieInfo, StageContext
from amm.pipeline.worker import Worker
from amm.services import clip_benchmark as cb
from amm.services import studio as svc
from amm.services.movies import ConflictError
from amm.stages.clips import sync_cast
from tests.test_audience_pipeline import add_signals
from tests.test_story_pipeline import DURATION, make_film

pytestmark = pytest.mark.db


@pytest.fixture
def pconfig(fast_pconfig: PipelineConfig) -> PipelineConfig:
    data = fast_pconfig.data.model_copy(deep=True)
    data.stages["clip_review"] = deep_merge(data.stages["clip_review"], {"provider": "none"})
    data.stages["song_lyrics"] = deep_merge(data.stages["song_lyrics"], {"provider": "none"})
    data.profiles["clip"].stages.pop("asr", None)
    return PipelineConfig(data)


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: pconfig
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    with sf.begin() as s:
        for p in s.scalars(select(StudioProject)):
            s.delete(p)


def field(res: Any) -> str:
    return str(res.json()["detail"][0]["loc"][-1])


def test_projects_and_validation(client: TestClient, clips: Path, tmp_path: Path) -> None:
    p = client.post(
        "/api/studio/projects",
        json={"title": "New film", "language": "ta",
              "cast": [{"name": "Asha Rao", "character": "Meera", "role": "heroine"}]},
    ).json()  # fmt: skip
    assert p["cast"][0]["person_id"] and p["cast"][0]["tagged_faces"] == 0
    url = f"/api/studio/projects/{p['id']}"
    twice = client.patch(url, json={"cast": [{"name": "Asha Rao"}, {"name": "asha rao"}]})
    assert twice.status_code == 422 and field(twice) == "cast"
    assert client.patch(url, json={"title": "Renamed"}).json()["title"] == "Renamed"
    assert client.get("/api/studio/projects").json()["items"][0]["clips"] == 0

    body = {"scene_type": "hero_intro", "scene_name": "Entry"}
    for extra, bad in [
        ({"source_path": "take.mov"}, "source_path"),
        ({"source_path": str(clips / "garbage.mp4")}, "source_path"),
        ({"source_path": str(clips / "tone.wav")}, "content"),  # audio is not a scene
        ({"source_path": str(clips / "soundtrack.mp4"), "scene_type": "x"}, "scene_type"),
    ]:
        res = client.post(f"{url}/clips", json={**body, **extra})
        assert res.status_code == 422 and field(res) == bad, res.text
    up = client.post("/api/studio/uploads", params={"name": "notes.txt"}, content=b"x")
    assert up.status_code == 422
    empty = client.post("/api/studio/uploads", params={"name": "a.wav"}, content=b"")
    assert empty.status_code == 422
    assert client.delete(url).json() == {"deleted": p["id"]}
    assert client.get(url).status_code == 404
    meta = client.get("/api/studio/meta").json()
    assert "song" in meta["song_types"] and meta["limits"]["max_s"] > 60


def test_score_cue_through_the_worker(
    client: TestClient,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    pconfig: PipelineConfig,
    clips: Path,
    tmp_path: Path,
) -> None:
    src = tmp_path / "cue.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(clips / "soundtrack.mp4"), "-t", "24", str(src)],
        check=True,
    )
    before = src.read_bytes()
    pid = client.post("/api/studio/projects", json={"title": "New film"}).json()["id"]
    sent = client.post(
        "/api/studio/uploads", params={"name": "../cue v1.wav"}, content=before
    ).json()
    assert Path(sent["path"]).read_bytes() == before
    body = {"content": "bgm", "scene_type": "hero_intro", "scene_name": "Entry cue"}
    ids = []
    for path in (sent["path"], str(src)):
        res = client.post(f"/api/studio/projects/{pid}/clips", json={**body, "source_path": path})
        assert res.status_code == 201, res.text
        ids.append(res.json()["id"])
    assert res.json()["take"] == 2 and res.json()["media"] == "audio"
    ask = client.get("/api/studio/compare", params={"clips": f"{ids[0]},{ids[1]}"})
    assert ask.status_code == 409  # not reviewed yet

    w = Worker(sf, pipe_settings, default_registry(), pconfig, "test:1")
    for i in ids:
        w.run_once()
        got = client.get(f"/api/studio/clips/{i}").json()
        assert got["status"] == "analyzed", got["job"]
    rv = got["review"]
    assert [g["kind"] for g in rv["groups"]] == ["bgm"] and rv["overall"]["score"] is not None
    assert rv["groups"][0]["refs"]["basis"] == "none" and rv["overall"]["percentile"] is None
    assert rv["feedback"]["source"] == "rules" and rv["feedback"]["items"]
    assert client.get(got["play_url"]).status_code == 200
    assert client.get(f"/api/jobs/{got['job']['id']}").json()["stages"][-1]["name"] == "clip_review"

    # the same cue twice: no winner
    cmp = client.get("/api/studio/compare", params={"clips": f"{ids[0]},{ids[1]}"}).json()
    assert cmp["recommendation"]["clip_id"] is None and cmp["shared"] >= 3
    same = client.get("/api/studio/compare", params={"clips": f"{ids[0]},{ids[0]}"})
    assert same.status_code == 422

    # a clip is never a film
    assert client.get("/api/movies").json()["total"] == 0

    # another declaration re-runs only what depends on it
    out = client.patch(f"/api/studio/clips/{ids[1]}", json={"scene_type": "comedy_track"}).json()
    assert out["status"] == "queued"
    busy = client.patch(f"/api/studio/clips/{ids[1]}", json={"scene_type": "fight"})
    assert busy.status_code == 409
    assert client.get(f"/api/studio/clips/{ids[1]}").json()["scene_type"] == "comedy_track"
    with sf() as s:
        force = s.get(Job, out["job"]["id"]).params["force"]  # type: ignore[union-attr]
    assert "clip_review" in force and "audio_separation" not in force
    w.run_once()
    after = client.get(f"/api/studio/clips/{ids[1]}").json()
    assert after["review"]["scene_type"] == "comedy_track"

    # deleting: our upload goes, the user's own file stays
    with sf() as s:
        dirs = [movie_dir(pipe_settings.amm_data_dir, m) for m in s.scalars(select(Movie.id))]
    assert client.delete(f"/api/studio/projects/{pid}").status_code == 409
    for i in ids:
        assert client.delete(f"/api/studio/clips/{i}").status_code == 200
    assert src.read_bytes() == before and not Path(sent["path"]).exists()
    assert not any(d.exists() for d in dirs)


def _stage(
    sf: sessionmaker[Session], st: Settings, pc: PipelineConfig, mid: int, name: str,
    upstream: dict[str, Any] | None = None,
) -> dict[str, Any]:  # fmt: skip
    reg = clip_registry("video")
    info = MovieInfo(
        mid, "secret title", Path("/nonexistent/x.mkv"), None, DURATION, ("en",), "clip"
    )
    ctx = StageContext(
        info, movie_dir(st.amm_data_dir, mid), pc.stage_config(reg, name, "clip"), upstream or {},
        name, "test", _sessions=sf,
    )  # fmt: skip
    return reg.get(name)().run(ctx)


def test_video_review_against_the_library(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings, pconfig: PipelineConfig
) -> None:
    st = pipe_settings
    film, mid = make_film(sf, st), make_film(sf, st)
    for m in (film, mid):
        add_signals(sf, st, m)
    with sf.begin() as s:
        for sc in s.scalars(select(Scene).where(Scene.movie_id == film)):
            sc.scene_types = [{"type": "hero_intro", "confidence": 0.9}]
            sc.scores = {"emotion": {"value": 50}}
            sc.region = None
        s.add(Benchmark(movie_id=film, label="hit", source="manual", active=True))
        s.get(Movie, mid).kind = "clip"  # type: ignore[union-attr]
        p = StudioProject(title="New film", cast_list=[])
        s.add(p)
        s.flush()
        clip = StudioClip(
            project_id=p.id, movie_id=mid, media="video", content="scene", scene_name="Entry",
            take=1, scene_type="hero_intro", intended_emotion="heroism",
        )  # fmt: skip
        s.add(clip)
        s.flush()
        cid = clip.id
        # nobody tagged: the face on screen longest stands in for the hero
        for c in s.scalars(select(Character).where(Character.movie_id == mid)):
            c.story_role = None

    assert _stage(sf, st, pconfig, mid, "scenes")["count"] == 1
    roles = _stage(sf, st, pconfig, mid, "roles")
    assert roles["roles"][0]["role"] == "hero" and "Tag the faces" in roles["assumptions"][0]
    out = _stage(sf, st, pconfig, mid, "clip_review", {"roles": roles})
    assert out["metrics"]["references"] >= 3

    rv = client.get(f"/api/studio/clips/{cid}").json()["review"]
    g = rv["groups"][0]
    assert g["refs"]["basis"] == "hits" and g["refs"]["thin"]
    assert any(c["percentile"] is not None for c in g["criteria"])
    assert g["closest"] and g["closest"][0]["movie_id"] == film
    assert g["closest"][0]["end_s"] > g["closest"][0]["start_s"]
    assert len(rv["curve"]) == pytest.approx(DURATION, abs=2)
    assert all(0 <= f["t"] <= f["end_s"] <= DURATION + 1 for f in rv["findings"])
    assert rv["assumptions"] == roles["assumptions"]

    # references are cached, and measured the same way again
    with sf() as s:
        from amm.services.clip_run import audience_params

        params, window = audience_params("clip")
        a = cb.scene_pool(s, st.amm_data_dir, mid, "hero_intro", "scene", params, window)
        assert (st.amm_data_dir / "_studio" / "refs" / f"{film}.json").is_file()
        b = cb.scene_pool(s, st.amm_data_dir, mid, "hero_intro", "scene", params, window)
        assert [r.criteria for r in a.refs] == [r.criteria for r in b.refs]
        assert all(r.movie_id != mid for r in a.refs)  # a clip is never a reference


def test_cast_and_tagged_faces(
    sf: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    td = SimpleNamespace(
        index_of={7: 0, 8: 1},
        has_emb=np.array([True, True]),
        quality=np.array([1.0, 1.0]),
        embedding=np.array([[1.0, 0.0], [0.0, 1.0]]),
    )
    monkeypatch.setattr("amm.services.face_identity.load_track_data", lambda base: td)
    with sf.begin() as s:
        people = [Person(name=n, data={}) for n in ("Studio A", "Studio B")]
        s.add_all(people)
        m = Movie(title="c", source_path="/x", kind="clip")
        s.add(m)
        s.flush()
        a, b = (x.id for x in people)
        cast: list[dict[str, Any]] = [
            {"person_id": a, "name": "Studio A", "character": None, "role": "hero", "faces": []},
            {"person_id": b, "name": "Studio B", "character": None, "role": "villain", "faces": []},
        ]
        p = StudioProject(title="t", cast_list=cast)
        key = svc.cast_key(p.cast_list)
        svc.tag_face(p, m.id, tmp_path, [7, 8], a)
        assert np.allclose(p.cast_list[0]["faces"][0]["emb"], [0.70711, 0.70711])
        assert svc.cast_key(p.cast_list) != key
        svc.tag_face(p, m.id, tmp_path, [7], b)  # a correction moves the face
        assert not p.cast_list[0]["faces"] and len(p.cast_list[1]["faces"]) == 1
        sync_cast(s, m.id, [*p.cast_list, {"person_id": 10**9, "name": "gone"}])
        s.flush()
        rows = list(s.scalars(select(Credit).where(Credit.movie_id == m.id)))
        assert [c.person_id for c in rows] == [a, b]
        assert all(c.role == "actor" and c.source == "manual" for c in rows)


def test_faces_can_be_named_one_after_another(sf: sessionmaker[Session]) -> None:
    with sf.begin() as s:
        m = Movie(title="c", source_path="/x", kind="clip")
        p = StudioProject(title="t", cast_list=[])
        s.add_all([m, p])
        s.flush()
        clip = StudioClip(project_id=p.id, movie_id=m.id, media="video", content="scene",
                          scene_name="A", take=1, scene_type="hero_intro")  # fmt: skip
        s.add(clip)
        s.flush()
        first = svc.requeue_cast(s, clip, m)
        assert svc.requeue_cast(s, clip, m).id == first.id  # still queued: it reads both tags
        first.status = "running"
        s.flush()
        follow = svc.requeue_cast(s, clip, m)
        assert follow.id != first.id and "clip_review" in follow.params["force"]
        assert svc.requeue_cast(s, clip, m).id == follow.id
        follow.status = first.status = "done"
        s.flush()
        svc.requeue(s, clip, m, ["face_clusters"])  # face ids are about to change
        with pytest.raises(ConflictError):
            svc.requeue_cast(s, clip, m)
