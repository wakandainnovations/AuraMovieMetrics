"""P12 visual summary on synthetic rows: hero shots carry who is on screen and whether the lead
is (read from P09 face tracks at request time), because "hero shot" alone is camera treatment."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import Character, FaceTrack, Movie, Shot, StageRun

pytestmark = pytest.mark.db


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _hero(on: bool) -> dict[str, object]:
    return {"hero": {"on": on, "score": 0.7 if on else 0.1, "rationale": "low angle"},
            "slow_motion": {"score": 0.6}}  # fmt: skip


def test_hero_shots_name_who_is_on_screen(client: TestClient, sf: sessionmaker[Session]) -> None:
    with sf.begin() as s:
        m = Movie(title="Hero Test", source_path="/nonexistent/h.mkv", duration_s=30.0, fps=24)
        s.add(m)
        s.flush()
        mid = m.id
        for i, (a, b, on) in enumerate([(0, 10, True), (10, 20, False), (20, 30, True)]):
            s.add(Shot(movie_id=mid, idx=i, start_s=a, end_s=b, cinematography=_hero(on)))
        lead = Character(movie_id=mid, character_name="Varun", lead_rank=1, is_lead=True)
        villain = Character(movie_id=mid, character_name="Henchman", lead_rank=3)
        s.add_all([lead, villain])
        s.flush()
        s.add(FaceTrack(movie_id=mid, track_id=1, start_s=1, end_s=8, character_id=lead.id))
        s.add(FaceTrack(movie_id=mid, track_id=2, start_s=5, end_s=6, character_id=villain.id))
        s.add(FaceTrack(movie_id=mid, track_id=3, start_s=21, end_s=29, character_id=villain.id))
        s.add(StageRun(movie_id=mid, stage="cinematography", stage_version="1", config_hash="x",
                       status="done", outputs={"metrics": {}}))  # fmt: skip
    body = client.get(f"/api/movies/{mid}/visual/summary").json()
    hero = body["hero_shots"]
    assert [h["idx"] for h in hero] == [0, 2]
    assert hero[0]["on_screen"] == ["Varun", "Henchman"] and hero[0]["lead_on_screen"] is True
    assert hero[1]["on_screen"] == ["Henchman"] and hero[1]["lead_on_screen"] is False
