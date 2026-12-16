"""P08 end to end on the synthetic `cuts.mp4` (a title card and scrolling end credits with known
names) through the real runner: credits_ocr (Apple Vision; skipped elsewhere) → credits_parse
(rules) → tmdb_enrich with recorded TMDB responses (offline: no live calls), then the credits
API: list, confirm, reject, edit, add, and human decisions surviving a re-run."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_pipeline, get_registry, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import Annotation, Credit, StageRun
from amm.ml.ocr import vision_available
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc
from amm.stages.tmdb_enrich import TmdbEnrichStage

P08 = ("credits_ocr", "credits_parse", "tmdb_enrich")
TMDB_FIX = Path(__file__).parent / "fixtures" / "tmdb"

pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not vision_available(), reason="Apple Vision OCR is not available"),
]


@pytest.fixture
def cuts(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "The.Test.Reel.2026.mp4"
    dst.parent.mkdir(parents=True)
    shutil.copy2(clips / "cuts.mp4", dst)
    dst.chmod(0o444)
    return dst


@pytest.fixture
def offline_tmdb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TmdbEnrichStage, "fixtures_dir", TMDB_FIX)


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: fast_pconfig
    app.dependency_overrides[get_registry] = lambda: default_registry().subset(P08)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _run_job(sf: sessionmaker[Session], st: Settings, pc: PipelineConfig, jid: int) -> str:
    reg = default_registry().subset(P08)
    assert claim_next_job(sf, "test-host:8") == jid
    return JobRunner(sf, st, reg, pc, "test-host:8").run_job(jid)


def _outputs(sf: sessionmaker[Session], jid: int) -> dict[str, dict[str, Any]]:
    with sf() as s:
        rows = s.scalars(select(StageRun).where(StageRun.job_id == jid))
        return {
            r.stage: dict(r.outputs) | {"metrics": dict(r.metrics), "_err": r.error} for r in rows
        }


def test_p08_pipeline_and_credits_api(
    cuts: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    client: TestClient,
    offline_tmdb: None,
) -> None:
    reg = default_registry().subset(P08)
    with sf.begin() as s:
        # a known TMDB id (recorded): the fictional names on the cards disagree with it
        sub = svc.submit_movie(
            s,
            pipe_settings,
            reg,
            fast_pconfig,
            source_path=str(cuts),
            profile="standard",
            tmdb_id=906223,
        )
        mid, jid = sub.movie.id, sub.job.id
    assert _run_job(sf, pipe_settings, fast_pconfig, jid) == "done", _outputs(sf, jid)
    outs = _outputs(sf, jid)
    assert outs["credits_ocr"]["metrics"]["cards"] >= 2
    assert outs["tmdb_enrich"]["tmdb"]["method"] == "given"

    r = client.get(f"/api/movies/{mid}/credits")
    assert r.status_code == 200
    body = r.json()
    assert body["movie"]["tmdb_id"] == 906223 and "Drama" in body["movie"]["genres"]
    flat = {(c["role"], c["name"]): c for g in body["groups"] for c in g["credits"]}
    # read from the crawl: every key role on the card
    for role, name in [
        ("director", "A. N. Example"),
        ("music_director", "C. Synthesizer"),
        ("cinematographer", "D. Lens"),
        ("editor", "E. Splice"),
    ]:
        c = flat.get((role, name))
        assert c is not None, (role, name, sorted(flat))
        assert "ocr" in c["sources"] and c["ocr"]["evidence"][0]["frame_url"]
    # TMDB names someone else: both sides flagged for review
    assert flat[("director", "A. N. Example")]["status"] == "conflict"
    assert flat[("director", "Mari Selvaraj")]["status"] == "conflict"
    assert flat[("director", "Mari Selvaraj")]["sources"] == ["tmdb"]
    # TMDB cast arrives with billing order; poster is null offline (no image download)
    cast = next(g for g in body["groups"] if g["id"] == "cast")["credits"]
    assert cast[0]["name"] == "Vadivelu" and cast[0]["billing_order"] == 0
    assert body["counts"]["conflict"] >= 2

    # -- human decisions --------------------------------------------------------------------
    ocr_dir = flat[("director", "A. N. Example")]["id"]
    tm_dir = flat[("director", "Mari Selvaraj")]["id"]
    r = client.patch(f"/api/movies/{mid}/credits/{ocr_dir}", json={"action": "confirm"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    r = client.patch(f"/api/movies/{mid}/credits/{tm_dir}", json={"action": "reject"})
    assert r.json()["status"] == "rejected"
    ed = flat[("editor", "E. Splice")]["id"]
    r = client.patch(
        f"/api/movies/{mid}/credits/{ed}", json={"action": "edit", "name": "E. SPLICE-CUTTER"}
    )
    assert r.json()["name"] == "E. Splice-Cutter" and "manual" in r.json()["sources"]
    r = client.post(
        f"/api/movies/{mid}/credits", json={"name": "Z. Gaffer", "role": "cinematographer"}
    )
    assert r.status_code == 201 and r.json()["source"] == "manual"
    assert (
        client.post(
            f"/api/movies/{mid}/credits", json={"name": "Q", "role": "astronaut"}
        ).status_code
        == 422
    )
    assert (
        client.patch(f"/api/movies/{mid}/credits/999999", json={"action": "confirm"}).status_code
        == 404
    )
    with sf() as s:
        notes = list(s.scalars(select(Annotation).where(Annotation.target_type == "credit")))
        assert len(notes) == 4 and {n.verdict for n in notes} == {"confirm", "correct"}

    # -- re-run tmdb_enrich: human decisions survive ----------------------------------------
    r = client.post(f"/api/movies/{mid}/rerun", json={"stage": "tmdb_enrich"})
    assert r.status_code == 201, r.text
    assert _run_job(sf, pipe_settings, fast_pconfig, r.json()["id"]) == "done"
    with sf() as s:
        rows = {c.id: c for c in s.scalars(select(Credit).where(Credit.movie_id == mid))}
    assert rows[ocr_dir].status == "confirmed"
    assert rows[tm_dir].status == "rejected"
    assert any(c.raw_name == "E. Splice-Cutter" and c.source == "manual" for c in rows.values())
    assert any(c.raw_name == "Z. Gaffer" for c in rows.values())
    # the edit stands in for the OCR reading it corrected: that is not added back
    assert [c.raw_name for c in rows.values() if c.role == "editor" and c.source != "tmdb"] == [
        "E. Splice-Cutter"
    ]

    # -- images: only cached files, no traversal --------------------------------------------
    assert client.get("/api/images/tmdb/w185/missing.jpg").status_code == 404
    assert client.get("/api/images/tmdb/w185/..%2F..%2Fsecrets").status_code == 404
