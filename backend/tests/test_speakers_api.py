"""P10 speaker identity → API on synthetic files (no models), on top of the P09 faces setup:
voice clusters are named from active-speaker evidence (Hungarian), an off-screen voice by voice
similarity, a mis-clustered line is fixed by the picture, and an unknown voice stays unresolved.
Then "who said what", per-person metrics and the characters' dialogue time; a reassignment
propagates to the cluster (or one line), survives a re-diarization that renumbers the clusters
and gives new utterance ids, and can be undone."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Utterance
from amm.services import speaker_identity as si
from amm.services.active_speaker import ASD_PARQUET
from amm.services.speaker_derive import rederive_after_speaker_edit
from tests.test_faces_api import TRACKS, _setup

pytestmark = pytest.mark.db

# (start, end, cluster, true speaking track or None (off screen), voice)
LINES: list[tuple[float, float, str, int | None, str]] = [
    (2, 8, "S1", 0, "leela"),
    (13, 16, "S2", 2, "ratnavel"),
    (16.5, 19, "S1", 1, "leela"),
    (24, 29, "S1", 3, "leela"),
    (31, 37, "S2", 4, "ratnavel"),
    (41, 43, "S2", 5, "ratnavel"),
    (45, 49, "S3", 6, "guard"),
    (62, 64, "S2", 9, "ratnavel"),  # diarization error: Leela is seen saying it
    (90, 95, "S4", None, "leela"),  # Leela off screen (a voice-over)
    (96, 99, "S5", None, "stranger"),
    (100, 104, "S4", None, "leela"),
    (105, 108, "S5", None, "stranger"),
]
VOICES = {k: np.eye(8, dtype=np.float32)[i] for i, k in
          enumerate(["leela", "ratnavel", "guard", "stranger"])}  # fmt: skip


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _utterances(s: Session, mid: int, rename: dict[str, str] | None = None) -> None:
    s.execute(delete(Utterance).where(Utterance.movie_id == mid))
    for i, (a, b, c, _, _) in enumerate(LINES):
        s.add(Utterance(movie_id=mid, idx=i, start_s=a, end_s=b, kind="dialogue",
                        speaker_cluster=(rename or {}).get(c, c), text_original=f"line {i}",
                        words=[[a, a + 0.5, "w", 0.9]] * 4, data={"flags": []}))  # fmt: skip
    s.flush()


def _speaker_files(base: Any) -> None:
    (base / "speaker").mkdir(parents=True, exist_ok=True)
    rows: dict[str, list[Any]] = {"track": [], "t": [], "p": []}
    for tid, (_, a, b) in enumerate(TRACKS):
        for k in range(int(a * 25), int(b * 25)):
            t = k / 25
            p = 0.08
            for la, lb, _, who, _ in LINES:
                if la <= t < lb and who == tid:
                    p = 0.92
            rows["track"].append(tid)
            rows["t"].append(t)
            rows["p"].append(p)
    tb = pa.table({"track": pa.array(rows["track"], pa.int32()), "t": rows["t"],
                   "p": pa.array(rows["p"], pa.float32())})  # fmt: skip
    pq.write_table(tb, base / ASD_PARQUET)
    np.savez(base / si.VOICES_NPZ, emb=np.stack([VOICES[v] for *_, v in LINES]),
             start_s=np.array([x[0] for x in LINES], float),
             end_s=np.array([x[1] for x in LINES], float))  # fmt: skip
    (base / si.SPEAKER_PLAN).write_text(json.dumps({"params": {}, "asd_method": "light_asd"}))


def _setup_speakers(sf: sessionmaker[Session], st: Settings) -> tuple[int, dict[str, int]]:
    mid, people = _setup(sf, st)
    base = movie_dir(st.amm_data_dir, mid)
    _speaker_files(base)
    with sf.begin() as s:
        _utterances(s, mid)
        rederive_after_speaker_edit(s, base, mid)
    return mid, people


def _line(client: TestClient, mid: int, i: int) -> dict[str, Any]:
    items = client.get(f"/api/movies/{mid}/transcript").json()["items"]
    return next(x for x in items if x["start_s"] == LINES[i][0])


def test_who_said_what(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid, people = _setup_speakers(sf, pipe_settings)
    sp = client.get(f"/api/movies/{mid}/speakers").json()
    assert sp["ready"] and sp["method"] == "light_asd"
    by = {c["id"]: c for c in sp["clusters"]}
    assert by["S1"]["assigned"]["key"] == f"person:{people['Leela']}"
    assert by["S1"]["source"] == "visual" and by["S1"]["confidence"] >= 0.9
    assert by["S2"]["assigned"]["key"] == f"person:{people['Ratnavel']}"
    assert by["S3"]["assigned"]["label"].startswith("Unknown")  # the guard has no photo
    assert by["S4"]["assigned"]["key"] == f"person:{people['Leela']}"
    assert by["S4"]["source"] == "voice" and by["S4"]["voice"]["sim"] > 0.9
    assert by["S5"]["unresolved"] and by["S5"]["offscreen"]
    assert "Voice-over" in by["S5"]["rationale"]
    assert by["S1"]["rationale"] and by["S1"]["candidates"][0]["rate"] > 0.8

    # the picture fixes the mis-clustered line
    fixed = _line(client, mid, 7)
    assert fixed["speaker"] == "S2" and fixed["speaker_source"] == "line"
    assert fixed["speaker_key"] == f"person:{people['Leela']}" and fixed["character"] == "Leela"
    assert fixed["character_id"] and "seen speaking" in fixed["speaker_rationale"]

    # who said what + per-person metrics
    leela_key = f"person:{people['Leela']}"
    r = client.get(f"/api/movies/{mid}/transcript", params={"who": leela_key}).json()
    assert [x["start_s"] for x in r["items"]] == [2, 16.5, 24, 62, 90, 100]
    assert r["people"][0]["key"] == leela_key and r["people"][0]["thumb_url"] is None
    leela = r["people"][0]
    assert leela["dialogue_s"] == pytest.approx(6 + 2.5 + 5 + 2 + 5 + 4)
    assert leela["lines"] == 6 and leela["words"] == 24
    assert leela["wpm"] == pytest.approx(24 / (24.5 / 60), rel=1e-3)
    # 90-95 and 100-104 are not one monologue: a gap > 2 s and the S5 stranger in between
    assert leela["longest_monologue"] == {"start_s": 2.0, "end_s": 8.0, "duration_s": 6.0,
                                          "talk_s": 6.0, "lines": 1}  # fmt: skip
    unresolved = client.get(f"/api/movies/{mid}/transcript", params={"who": "unresolved"})
    assert [x["start_s"] for x in unresolved.json()["items"]] == [96, 105]
    by_id = client.get(f"/api/movies/{mid}/transcript", params={"who": str(leela["character_id"])})
    assert by_id.json()["count"] == 6

    ch = client.get(f"/api/movies/{mid}/characters").json()
    assert ch["dialogue_source"] == "speaker_identity"
    lc = next(c for c in ch["characters"] if c["name"] == "Leela")
    assert lc["dialogue_s"] == pytest.approx(24.5) and lc["dialogue"]["lines"] == 6

    # the overlay's speaking pulse: Ratnavel's box during his line
    box = client.get(f"/api/movies/{mid}/faces/boxes", params={"from": 13, "to": 14}).json()
    sp_by_track = {t: p for t, p in zip(box["track"], box["speaking"], strict=True)}
    assert sp_by_track[2] > 0.8 and sp_by_track[1] < 0.2


def test_reassign_propagates_and_survives(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid, _ = _setup_speakers(sf, pipe_settings)
    stranger = _line(client, mid, 9)
    r = client.post(f"/api/movies/{mid}/speakers/edits",
                    json={"utterance_id": stranger["id"], "name": "Narrator"})  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["edit"]["applied"] and r.json()["edit"]["lines"] == 2
    for i in (9, 11):  # every line of S5
        x = _line(client, mid, i)
        assert x["character"] == "Narrator" and x["speaker_source"] == "manual"
        assert x["speaker_confidence"] == 1.0

    # one line only: line 1 (S2) is Leela
    leela = next(c for c in client.get(f"/api/movies/{mid}/characters").json()["characters"]
                 if c["name"] == "Leela")  # fmt: skip
    r = client.post(f"/api/movies/{mid}/speakers/edits",
                    json={"utterance_id": _line(client, mid, 1)["id"], "scope": "line",
                          "character_id": leela["id"]})  # fmt: skip
    assert r.status_code == 201, r.text
    assert _line(client, mid, 1)["character"] == "Leela"
    assert _line(client, mid, 4)["character"] == "Ratnavel"  # the rest of S2 unchanged
    people_after = client.get(f"/api/movies/{mid}/speakers").json()["people"]
    assert any(p["label"] == "Narrator" and p["lines"] == 2 for p in people_after)

    # re-diarization: new utterance ids, clusters renumbered; the edits follow the lines' times
    base = movie_dir(pipe_settings.amm_data_dir, mid)
    with sf.begin() as s:
        _utterances(s, mid, rename={"S5": "S9", "S2": "S7"})
        rederive_after_speaker_edit(s, base, mid)
    assert _line(client, mid, 11)["character"] == "Narrator"
    assert _line(client, mid, 1)["character"] == "Leela"
    edits = client.get(f"/api/movies/{mid}/speakers/edits").json()["edits"]
    assert [e["applied"] for e in edits] == [True, True]

    # undo the narrator: S9 is unresolved again
    r = client.delete(f"/api/movies/{mid}/speakers/edits/{edits[0]['id']}")
    assert r.status_code == 200
    x = _line(client, mid, 11)
    assert x["character"] is None and x["speaker_key"] is None

    # bad input
    assert client.post(f"/api/movies/{mid}/speakers/edits",
                       json={"utterance_id": x["id"]}).status_code == 422  # fmt: skip
    assert client.post(f"/api/movies/{mid}/speakers/edits",
                       json={"utterance_id": 10**9, "name": "X"}).status_code == 404  # fmt: skip


def test_speakers_not_ready(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid, _ = _setup(sf, pipe_settings)
    r = client.get(f"/api/movies/{mid}/speakers")
    assert r.status_code == 200 and r.json()["ready"] is False
    with sf.begin() as s:
        _utterances(s, mid)
        uid = s.query(Utterance.id).filter(Utterance.movie_id == mid).first()[0]  # type: ignore[index]
    r = client.post(f"/api/movies/{mid}/speakers/edits", json={"utterance_id": uid, "name": "X"})
    assert r.status_code == 409
    ch = client.get(f"/api/movies/{mid}/characters").json()
    assert ch["dialogue_source"] == "provisional"
