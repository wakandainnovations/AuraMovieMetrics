"""P11 emotion → API on synthetic fused files (no models): the columnar window, the summary with
per-scene readings, the transcript line emotion and the per-sample face-box emotion. The files
are written with the same table builders the `emotion_fusion` stage uses."""

from __future__ import annotations

import json
from collections.abc import Iterator

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Movie, Scene, StageRun, Utterance
from amm.services import emotion_fusion as ef
from amm.services import emotion_math as em
from tests.test_emotion_units import _faces, params

pytestmark = pytest.mark.db


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _setup(sf: sessionmaker[Session], st: Settings, *, fused: bool = True) -> int:
    space = em.get_space()
    with sf.begin() as s:
        m = Movie(title="Emotion Test", source_path="/nonexistent/e.mkv", duration_s=8.0, fps=24)
        s.add(m)
        s.flush()
        mid = m.id
        s.add(Scene(movie_id=mid, idx=0, start_s=0.0, end_s=8.0, source="auto",
                    expressed_emotion={}))  # fmt: skip
        s.add(Utterance(movie_id=mid, idx=0, start_s=2.0, end_s=4.0, kind="dialogue",
                        speaker_cluster="S1", text_original="Get out!", words=[],
                        data={"flags": []}))  # fmt: skip
        if not fused:
            return mid
        faces = _faces(space, [0.1, 0.6, 1.1, 1.6], "happiness", track=7)
        line = ef.Line(1, 2.0, 4.0, None, None)
        line.voice = ef.voice_reading(space, {"angry": 0.97, "neutral": 0.03}, None, 1.0, "en")
        line.text = ef.text_reading(space, {"anger": 0.8, "neutral": 0.2}, None, "en", 1.0)
        steps = ef.fuse_steps(space, 8.0, faces, [line], [], [], params())
        base = movie_dir(st.amm_data_dir, mid)
        (base / "emotion").mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(ef.steps_columns(space, steps)), base / ef.STEPS_PARQUET)
        pq.write_table(ef.faces_table(space, faces), base / ef.FACES_PARQUET)
        fl = ef.fuse_line(space, line, None, em.Context())
        fs = em.fuse(space, [r for r in (line.voice, line.text) if r is not None])
        assert fl is not None and fs is not None
        lv, scene = em.fused_view(space, fl), em.fused_view(space, fs)
        (base / ef.SUMMARY_JSON).write_text(json.dumps({"mapping_version": "test", "film": {}}))
        s.query(Utterance).filter_by(movie_id=mid).update({"data": {"flags": [], "emotion": lv}})
        s.query(Scene).filter_by(movie_id=mid).update({"expressed_emotion": scene})
        outs = {"step_s": 0.5, "mapping_version": "test"}
        s.add(StageRun(movie_id=mid, stage="emotion_fusion", stage_version="1", config_hash="x",
                       status="done", outputs=outs))  # fmt: skip
    return mid


def test_emotion_window_is_columnar_with_sources(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid = _setup(sf, pipe_settings)
    r = client.get(f"/api/movies/{mid}/emotion", params={"from": 0, "to": 8})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["step_s"] == 0.5 and len(d["t"]) == 16
    fams = d["families"]
    assert fams[-1] == "neutral" and len(d["probs"][0]) == len(fams)
    assert len(d["nuance_shares"][0]) == len(d["nuances"]) == len(d["nuance_family"])
    assert fams[d["family"][1]] == "joy"  # 0.5 s: the smiling face
    assert fams[d["family"][5]] == "anger"  # 2.5 s: the angry line
    assert d["family"][14] is None and d["intensity"][14] is None  # 7 s: no evidence
    by = d["by_source"]
    assert by["face"]["share"][1] == pytest.approx(1.0, abs=1e-3)
    assert by["voice"]["share"][5] > 0 and fams[by["voice"]["family"][5]] == "anger"
    assert by["face"]["family"][5] is None  # no face at 2.5 s
    assert set(d["sources"]) == set(ef.STEP_SOURCES)
    # a window inside the film, and a cached repeat
    r2 = client.get(f"/api/movies/{mid}/emotion", params={"from": 2, "to": 3})
    assert r2.json()["t"] == [2.0, 2.5]
    etag = r2.headers.get("etag")
    if etag:
        again = client.get(f"/api/movies/{mid}/emotion", params={"from": 2, "to": 3},
                           headers={"If-None-Match": etag})  # fmt: skip
        assert again.status_code == 304
    assert (
        client.get(f"/api/movies/{mid}/emotion", params={"from": 0, "to": 900}).status_code == 422
    )


def test_emotion_missing_before_the_stage_runs(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid = _setup(sf, pipe_settings, fused=False)
    d = client.get(f"/api/movies/{mid}/emotion", params={"from": 0, "to": 8}).json()
    assert d["status"] == "missing" and d["t"] == [] and "neutral" in d["families"]
    sm = client.get(f"/api/movies/{mid}/emotion/summary").json()
    assert sm["status"] == "missing" and sm["scenes"][0]["emotion"] is None
    assert client.get("/api/movies/999999/emotion", params={"to": 1}).status_code == 404


def test_summary_transcript_and_boxes_carry_emotion(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid = _setup(sf, pipe_settings)
    sm = client.get(f"/api/movies/{mid}/emotion/summary").json()
    assert sm["status"] == "ok" and sm["summary"]["mapping_version"] == "test"
    sc = sm["scenes"][0]["emotion"]
    assert sc["family"] == "anger" and set(sc["sources"]) == {"voice", "text"}
    assert 0 <= sc["intensity"] <= 100 and sc["rationale"]

    t = client.get(f"/api/movies/{mid}/transcript").json()
    line = t["items"][0]["emotion"]
    assert line["family"] == "anger" and "voice" in line["sources"]
    assert line["sources"]["voice"]["share"] > 0

    from amm.api.emotion import face_emotions

    base = movie_dir(pipe_settings.amm_data_dir, mid)
    got = face_emotions(base, np.asarray([0.6, 0.62, 5.0, 0.6]), np.asarray([7, 7, 7, 8]))
    assert got[0] is not None and got[0]["family"] == "joy" and got[1] == got[0]
    assert got[2] is None  # no reading within 0.75 s
    assert got[3] is None  # another track
