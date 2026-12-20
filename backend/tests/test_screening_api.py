"""P16 Screening Room v2 API: the moments feed (thresholds from screening.yaml), scene-emotion
ratings (one per scene, model vs you), and the annotations list + CSV export."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, BgmCue, Movie, Scene, Song, Utterance
from amm.services.moments import Moment, merge_close
from amm.taxonomy.screening import load_screening

pytestmark = pytest.mark.db


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _setup(sf: sessionmaker[Session], st: Settings) -> int:
    with sf.begin() as s:
        m = Movie(title="Moments Test", source_path="/nonexistent/m.mkv", duration_s=300.0, fps=24)
        s.add(m)
        s.flush()
        mid = m.id
        s.add(
            Scene(
                movie_id=mid,
                idx=0,
                start_s=0.0,
                end_s=100.0,
                source="auto",
                scene_types=[{"type": "exposition", "confidence": 0.9}],
                scores={"emotion": {"value": 30.0}, "version": "1"},
                expressed_emotion={"family": "calm", "nuance": "serenity", "intensity": 30},
                audience_emotion={"family": "calm", "nuance": None, "intensity": 25},
            )
        )
        s.add(
            Scene(
                movie_id=mid,
                idx=1,
                start_s=100.0,
                end_s=200.0,
                source="auto",
                scene_types=[{"type": "fight", "confidence": 0.8, "why": "punches"}],
                scores={"emotion": {"value": 85.0}},
                expressed_emotion={"family": "anger", "nuance": "rage", "intensity": 80},
                audience_emotion={"family": "heroism", "nuance": None, "intensity": 82},
            )
        )
        s.add(
            Scene(
                movie_id=mid,
                idx=2,
                start_s=200.0,
                end_s=300.0,
                source="auto",
                scene_types=[{"type": "hero_intro", "confidence": 0.3}],
            )
        )
        for i, (t, kinds) in enumerate(
            [(50.0, {"punch": 0.9}), (60.0, {"punch": 0.3}), (70.0, {"exposition": 0.95})]
        ):
            s.add(
                Utterance(
                    movie_id=mid,
                    idx=i,
                    start_s=t,
                    end_s=t + 2,
                    kind="dialogue",
                    speaker_cluster="S1",
                    text_original=f"line {i}",
                    text_en=f"line {i}",
                    character="Hero",
                    words=[],
                    data={"flags": []},
                    impact={
                        "kinds": kinds,
                        "top": max(kinds, key=lambda k: kinds[k]),
                        "why": "test",
                    },
                )
            )
        s.add(
            BgmCue(
                movie_id=mid,
                start_s=95.0,
                end_s=150.0,
                theme_id=1,
                data={
                    "drops": [
                        {"t": 101.0, "rise": 0.5},
                        {"t": 120.0, "rise": 0.05},
                        {"t": 140.0, "rise": 0.4},
                    ]
                },
            )
        )
        s.add(
            Song(
                movie_id=mid,
                idx=0,
                start_s=220.0,
                end_s=280.0,
                title="Test Song",
                scores={"overall": {"value": 70.0}},
            )
        )
    base = movie_dir(st.amm_data_dir, mid)
    (base / "audience").mkdir(parents=True, exist_ok=True)
    (base / "audience" / "reactions.json").write_text(
        json.dumps(
            {
                "markers": [
                    {"t": 130.0, "kind": "whistle", "p": 0.8},
                    {"t": 132.0, "kind": "whistle", "p": 0.9},
                    {"t": 140.0, "kind": "laugh", "p": 0.2},
                ],
                "drops": [{"start_s": 20.0, "end_s": 60.0, "risk": 0.7, "peak_s": 40.0}],
            }
        )
    )
    return mid


def test_moments_feed_applies_thresholds_and_merges(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid = _setup(sf, pipe_settings)
    r = client.get(f"/api/movies/{mid}/moments")
    assert r.status_code == 200
    d = r.json()
    assert d["version"] == load_screening().version
    items = d["items"]
    got = [(m["category"], m["kind"], m["t"]) for m in items]
    assert got == [
        ("reaction", "drop", 20.0),
        ("line", "punch", 50.0),  # the 0.3 punch and the exposition line are left out
        ("scene", "fight", 100.0),
        # 0.05 is below the floor; 0.4 is cut by the cap (8 per hour of a 5 min film → 1)
        ("bgm_drop", "bgm_drop", 101.0),
        ("reaction", "whistle", 132.0),
        ("song", "song", 220.0),
    ]
    cats = [(m["category"], m["kind"]) for m in items]
    assert ("scene", "fight") in cats and ("scene", "hero_intro") not in cats  # 0.3 < min conf
    assert ("scene", "exposition") not in cats
    whistles = [m for m in items if m["kind"] == "whistle"]
    assert len(whistles) == 1 and whistles[0]["t"] == 132.0  # merged, stronger kept
    assert not [m for m in items if m["kind"] == "laugh"]  # p 0.2 < min_p
    song = next(m for m in items if m["category"] == "song")
    assert song["label"] == "Test Song" and song["scene_idx"] == 2 and song["data"]["idx"] == 0
    line = next(m for m in items if m["category"] == "line")
    assert line["label"] == "Punch line" and line["data"]["speaker"] == "Hero"
    assert [m["t"] for m in items] == sorted(m["t"] for m in items)
    assert d["counts"] == {"reaction": 2, "line": 1, "bgm_drop": 1, "scene": 1, "song": 1}


def test_merge_close_keeps_stronger_per_kind() -> None:
    a = Moment(10, 10, "reaction", "laugh", "Laugh", 0.6, "")
    b = Moment(12, 12, "reaction", "laugh", "Laugh", 0.9, "")
    c = Moment(12, 12, "reaction", "gasp", "Gasp", 0.5, "")
    d = Moment(30, 30, "reaction", "laugh", "Laugh", 0.7, "")
    out = merge_close([a, b, c, d], 4.0)
    assert [(m.kind, m.t) for m in out] == [("laugh", 12), ("gasp", 12), ("laugh", 30)]


def test_rating_bands() -> None:
    r = load_screening().ratings
    assert [r.band(v) for v in (0, 19.9, 20, 55, 80, 100, -3)] == [1, 1, 2, 3, 5, 5, 1]
    assert r.band(None) is None


def test_ratings_crud_model_vs_you_and_export(
    client: TestClient, sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    mid = _setup(sf, pipe_settings)
    url = f"/api/movies/{mid}/ratings"
    assert client.get(url).json()["items"] == []

    r = client.post(url, json={"scene_idx": 1, "intensity": 5, "family": "heroism"})
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["scene_idx"] == 1 and first["at_s"] == 150.0
    assert first["model"]["score"] == 85.0 and first["model"]["band"] == 5
    assert first["agree"] == {"intensity": True, "delta": 0, "family": True}  # induced = heroism

    # a second rating of the same scene replaces the first
    r = client.post(
        url,
        json={
            "scene_idx": 1,
            "intensity": 2,
            "family": "fear",
            "nuance": "dread",
            "note": "felt scary",
        },
    )
    assert r.status_code == 201
    assert r.json()["id"] == first["id"]
    assert r.json()["agree"] == {"intensity": False, "delta": -3, "family": False}

    client.post(url, json={"scene_idx": 0, "intensity": 2, "family": "calm"})
    d = client.get(url).json()
    assert [x["scene_idx"] for x in d["items"]] == [0, 1]
    assert d["summary"]["n"] == 2 and d["summary"]["intensity_mae"] == 1.5
    assert d["summary"]["family_agreement"] == 0.5
    assert d["labels"][0] == "Flat"

    # validation
    assert (
        client.post(url, json={"scene_idx": 1, "intensity": 6, "family": "joy"}).status_code == 422
    )
    assert (
        client.post(url, json={"scene_idx": 1, "intensity": 3, "family": "nope"}).status_code == 422
    )
    bad_nuance = {"scene_idx": 1, "intensity": 3, "family": "joy", "nuance": "rage"}
    assert client.post(url, json=bad_nuance).status_code == 422
    assert (
        client.post(url, json={"scene_idx": 9, "intensity": 3, "family": "joy"}).status_code == 404
    )

    # annotations: every kind, json + csv
    with sf.begin() as s:
        s.add(
            Annotation(
                movie_id=mid,
                target_type="scene_score",
                at_s=50.0,
                field="emotion",
                verdict="confirm",
                old_value={"value": 30},
                new_value={"value": 30},
            )
        )
    a = client.get(f"/api/movies/{mid}/annotations").json()
    assert a["counts"] == {"scene_emotion": 2, "scene_score": 1}
    assert [x["scene_idx"] for x in a["items"]] == [0, 0, 1]
    only = client.get(f"/api/movies/{mid}/annotations", params={"target_type": "scene_emotion"})
    assert len(only.json()["items"]) == 2
    c = client.get(f"/api/movies/{mid}/annotations", params={"format": "csv"})
    assert c.status_code == 200 and c.headers["content-type"].startswith("text/csv")
    assert "attachment" in c.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(c.text)))
    assert len(rows) == 3 and json.loads(rows[2]["new_value"])["family"] == "fear"

    # delete
    assert client.delete(f"{url}/{first['id']}").status_code == 200
    assert client.delete(f"{url}/{first['id']}").status_code == 404
    assert len(client.get(url).json()["items"]) == 1
