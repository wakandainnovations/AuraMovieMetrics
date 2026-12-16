"""P09 identity → characters → API on synthetic face files (no models): three cast members, two
of them with reference photos, one actor split over two clusters. Checks matching, characters and
leads, face boxes, and that cluster corrections (merge, rename, assign) apply at once, survive a
`face_clusters` re-run that renumbers every cluster, and can be undone."""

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
from amm.db.models import Character, Credit, FaceTrack, Movie, Person
from amm.services import face_identity as fi
from amm.services.faces_derive import CHARACTERS_PLAN, rederive

pytestmark = pytest.mark.db

FPS = 4.0
FILM_S = 120.0
# track → (identity, start, end); identity 0 = Leela, 1 = Ratnavel, 2 = a guard (no photo).
# Leela's last two tracks are a separate cluster (a makeup variant the clusterer missed).
TRACKS = [
    (0, 0, 10),
    (0, 12, 20),
    (1, 12, 20),
    (0, 22, 30),
    (1, 30, 38),
    (1, 40, 44),
    (2, 44, 50),
    (2, 50, 53),
    (2, 55, 58),
    (0, 60, 70),
    (0, 72, 80),
    (1, 80, 84),
]
LABELS = [0, 0, 1, 0, 1, 1, 2, 2, 2, 3, 3, 1]


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _write_clusters(base: Path, labels: list[int]) -> None:
    doc = {
        "labels": labels,
        "track_ids": list(range(len(TRACKS))),
        "cannot_link": [[1, 2]],
        "params": {},
        "stats": {},
        "merges": [],
        "clusters": [],
    }
    (base / fi.CLUSTERS_JSON).write_text(json.dumps(doc))


def _setup(sf: sessionmaker[Session], st: Settings) -> tuple[int, dict[str, int]]:
    rng = np.random.default_rng(3)
    ident = rng.normal(size=(3, 512)).astype(np.float32)
    ident /= np.linalg.norm(ident, axis=1, keepdims=True)

    def near(k: int) -> np.ndarray:
        v = ident[k] + rng.normal(scale=0.02, size=512).astype(np.float32)
        out: np.ndarray = v / np.linalg.norm(v)
        return out

    with sf.begin() as s:
        m = Movie(title="Faces Test", source_path="/nonexistent/f.mkv", duration_s=FILM_S, fps=24)
        s.add(m)
        s.flush()
        people = {}
        for i, (name, char, g) in enumerate(
            [
                ("Keerthy Suresh", "Leela", 1),
                ("Fahadh Faasil", "Ratnavel", 2),
                ("Some Actor", "Guard", 2),
            ]
        ):
            p = Person(name=name, data={"gender": g})
            s.add(p)
            s.flush()
            people[char] = p.id
            s.add(
                Credit(
                    movie_id=m.id,
                    person_id=p.id,
                    raw_name=name,
                    role="actor",
                    character=char,
                    billing_order=i,
                    source="tmdb",
                    sources=["tmdb"],
                )
            )
        mid = m.id
        base = movie_dir(st.amm_data_dir, mid)
        (base / "faces").mkdir(parents=True, exist_ok=True)
        emb = np.stack([near(k) for k, _, _ in TRACKS])
        np.savez(
            base / fi.TRACKS_NPZ,
            track_id=np.arange(len(TRACKS)),
            embedding=emb,
            has_emb=np.ones(len(TRACKS), bool),
            quality=np.full(len(TRACKS), 0.8),
            start_s=np.array([a for _, a, _ in TRACKS], float),
            end_s=np.array([b for _, _, b in TRACKS], float),
            shot=np.arange(len(TRACKS)),
            n=np.full(len(TRACKS), 8),
        )
        _write_clusters(base, LABELS)
        refs = np.stack([near(0), near(0), near(1)])
        np.savez(
            base / fi.REFERENCES_NPZ,
            person_id=np.array([people["Leela"], people["Leela"], people["Ratnavel"]]),
            emb=refs,
        )
        rows: dict[str, list[Any]] = {
            k: [] for k in ["t", "frame", "track", "x0", "y0", "x1", "y1", "score", "quality"]
        }
        for tid, (k, a, b) in enumerate(TRACKS):
            for f in range(int(a * FPS), int(b * FPS)):
                x = 0.1 + 0.3 * k
                for key, val in zip(
                    rows, [f / FPS, f, tid, x, 0.2, x + 0.1, 0.4, 0.9, 0.8], strict=True
                ):
                    rows[key].append(val)
        pq.write_table(pa.table(rows), base / "faces/tracks.parquet")
        frames = np.arange(int(FILM_S * FPS))
        pq.write_table(
            pa.table({"t": frames / FPS, "frame": frames}), base / "faces/detections.parquet"
        )
        (base / fi.IDENTITY_PLAN).write_text(json.dumps({"params": {}, "film_s": FILM_S}))
        (base / CHARACTERS_PLAN).write_text(
            json.dumps({"params": {}, "fps": FPS, "n_frames": int(FILM_S * FPS)})
        )
        for tid, (_, a, b) in enumerate(TRACKS):
            s.add(
                FaceTrack(
                    movie_id=mid,
                    track_id=tid,
                    start_s=a,
                    end_s=b,
                    quality=0.8,
                    shot_idx=tid,
                    n_dets=int((b - a) * FPS),
                    data={},
                )
            )
        s.flush()
        rederive(s, base, mid)
    return mid, people


def _clusters(client: TestClient, mid: int) -> list[dict[str, Any]]:
    r = client.get(f"/api/movies/{mid}/faces/clusters", params={"extras": True})
    assert r.status_code == 200, r.text
    return list(r.json()["clusters"])


def test_identity_characters_and_corrections(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid, people = _setup(sf, pipe_settings)

    cl = _clusters(client, mid)
    by_person: dict[int | None, list[dict[str, Any]]] = {}
    for c in cl:
        by_person.setdefault((c["person"] or {}).get("id"), []).append(c)
    assert len(by_person[people["Leela"]]) == 2  # both Leela clusters match her photos
    assert by_person[people["Ratnavel"]][0]["character"] == "Ratnavel"
    guard = next(c for c in cl if c["person"] is None)
    assert guard["label"].startswith("Unknown")

    ch = client.get(f"/api/movies/{mid}/characters").json()["characters"]
    leela = next(c for c in ch if c["name"] == "Leela")
    assert leela["screen_time_s"] == pytest.approx(44.0)  # two clusters, one person
    assert leela["is_lead"] and leela["lead_role"] == "heroine"
    assert ch[0]["lead_rank"] == 1 and ch[0]["rationale"]

    box = client.get(f"/api/movies/{mid}/faces/boxes", params={"from": 12, "to": 13}).json()
    assert len(box["t"]) == 8 and set(box["track"]) == {1, 2}  # two faces, 4 samples/s
    assert all(box["tracks"][str(t)]["character_id"] for t in (1, 2))

    # corrections: merge Leela's clusters, name and assign the guard
    a, b = by_person[people["Leela"]]
    r = client.post(
        f"/api/movies/{mid}/faces/edits",
        json={"op": "merge", "cluster": a["id"], "clusters": [b["id"]]},
    )
    assert r.status_code == 201, r.text
    assert r.json()["edit"]["applied"] is True
    guard = next(c for c in _clusters(client, mid) if c["person"] is None)
    r = client.post(
        f"/api/movies/{mid}/faces/edits",
        json={"op": "rename", "cluster": guard["id"], "name": "Head Guard"},
    )
    assert r.status_code == 201, r.text
    guard = next(c for c in _clusters(client, mid) if c["character"] == "Head Guard")
    r = client.post(
        f"/api/movies/{mid}/faces/edits",
        json={"op": "assign", "cluster": guard["id"], "person_id": people["Guard"]},
    )
    assert r.status_code == 201, r.text

    def check() -> None:
        cl = _clusters(client, mid)
        leela = [c for c in cl if (c["person"] or {}).get("id") == people["Leela"]]
        assert len(leela) == 1 and leela[0]["n_tracks"] == 5
        g = next(c for c in cl if c["character"] == "Head Guard")
        assert g["person"]["id"] == people["Guard"] and g["source"] == "manual"
        with sf() as s:
            names = set(
                s.scalars(select(Character.character_name).where(Character.movie_id == mid))
            )
            assert "Head Guard" in names
            assert (
                s.scalar(
                    select(FaceTrack.person_id).where(
                        FaceTrack.movie_id == mid, FaceTrack.track_id == 6
                    )
                )
                == people["Guard"]
            )

    check()
    edits = client.get(f"/api/movies/{mid}/faces/edits").json()["edits"]
    assert [e["applied"] for e in edits] == [True, True, True]

    # face_clusters re-runs and renumbers every cluster: the corrections follow their tracks
    base = movie_dir(pipe_settings.amm_data_dir, mid)
    _write_clusters(base, [{0: 7, 1: 4, 2: 9, 3: 5}[x] for x in LABELS])
    with sf.begin() as s:
        rederive(s, base, mid)
    check()

    # undo the assignment: the guard is a named unknown again
    r = client.delete(f"/api/movies/{mid}/faces/edits/{edits[-1]['id']}")
    assert r.status_code == 200, r.text
    g = next(c for c in _clusters(client, mid) if c["character"] == "Head Guard")
    assert g["person"] is None


def test_not_ready_is_409(client: TestClient, sf: sessionmaker[Session]) -> None:
    with sf.begin() as s:
        m = Movie(title="No Faces", source_path="/nonexistent/n.mkv", duration_s=10.0)
        s.add(m)
        s.flush()
        mid = m.id
    assert client.get(f"/api/movies/{mid}/faces/clusters").status_code == 409
    assert (
        client.post(
            f"/api/movies/{mid}/faces/edits", json={"op": "discard", "cluster": 0}
        ).status_code
        == 409
    )
    r = client.get(f"/api/movies/{mid}/characters")
    assert r.status_code == 200 and r.json()["characters"] == []
