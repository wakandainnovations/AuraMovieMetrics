"""P12 end to end on the synthetic `cuts.mp4` through the real runner: visual_tags →
cinematography → pose_energy, then the visual API, the series and the shot / scene segment briefs.

Weight-free here: colour-histogram shot embeddings (so the SigLIP tags are reported unavailable,
not guessed), no face detector, the heuristic aesthetic score and no pose model. The SigLIP,
LAION and RTMO paths are exercised on real films (docs/PROGRESS.md, P12 hand-off)."""

from __future__ import annotations

import copy
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Movie, Scene, Shot, StageRun
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig, deep_merge
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc
from amm.stages.cinematography import FLOW_CACHE

pytestmark = pytest.mark.db

P12 = ("visual_tags", "cinematography", "pose_energy")


@pytest.fixture(scope="module")
def p12_pconfig(fast_pconfig: PipelineConfig) -> PipelineConfig:
    cfg = copy.deepcopy(fast_pconfig)
    stages = dict(cfg.data.stages)
    overrides: dict[str, dict[str, Any]] = {
        "shot_embeddings": {"backend": "color_hist"},
        "scenes": {"min_scene_s": 2.5},
        "faces": {"backend": "none"},
        "cinematography": {"aesthetic": {"backend": "heuristic"}},
        "pose_energy": {"backend": "none"},
    }
    for name, override in overrides.items():
        stages[name] = deep_merge(stages[name], override)
    cfg.data.stages = stages
    return cfg


@pytest.fixture
def cuts(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "The.Visual.Reel.2026.mp4"
    dst.parent.mkdir(parents=True)
    shutil.copy2(clips / "cuts.mp4", dst)
    dst.chmod(0o444)
    return dst


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _outputs(sf: sessionmaker[Session], jid: int) -> dict[str, dict[str, Any]]:
    with sf() as s:
        rows = s.scalars(select(StageRun).where(StageRun.job_id == jid))
        return {r.stage: dict(r.outputs) | {"_status": r.status, "_err": r.error} for r in rows}


def test_visual_stages_end_to_end(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    p12_pconfig: PipelineConfig,
    cuts: Path,
    client: TestClient,
) -> None:
    reg = default_registry().subset(P12)
    with sf.begin() as s:
        sub = svc.submit_movie(s, pipe_settings, reg, p12_pconfig, source_path=str(cuts))
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:12") == jid
    status = JobRunner(sf, pipe_settings, reg, p12_pconfig, "test-host:12").run_job(jid)
    outs = _outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in outs.items() if v["_err"]}

    # visual_tags: colour histograms are no CLIP space → reported unavailable, nothing invented
    vt = outs["visual_tags"]
    assert vt["available"] is False and "color_hist" in vt["reason"]

    # cinematography: every shot labelled, with inputs and rationale
    cine = outs["cinematography"]
    assert cine["letterbox"] == [0.0, 1.0]  # full frame: no bars to crop
    assert cine["aesthetic_model"].startswith("heuristic")
    with sf() as s:
        shots = s.scalars(select(Shot).where(Shot.movie_id == mid).order_by(Shot.idx)).all()
        scenes = s.scalars(select(Scene).where(Scene.movie_id == mid)).all()
        assert len(shots) >= 5
        for r in shots:
            c = r.cinematography
            assert {
                "scale",
                "camera",
                "motion",
                "color",
                "lighting",
                "composition",
                "quality",
                "aesthetic",
                "slow_motion",
                "hero",
                "mood",
            } <= set(c), r.idx
            assert c["camera"]["label"] and c["camera"]["rationale"]
            assert r.camera_motion == c["camera"]["label"]
            assert r.color_palette and r.color_palette[0]["hex"].startswith("#")
            assert r.aesthetic_score is not None and 0 < r.aesthetic_score < 10
            assert not c["hero"]["on"]  # no low-angle evidence without SigLIP
        assert all("cut_rate" in sc.visual and "palette" in sc.visual for sc in scenes)

    base = movie_dir(pipe_settings.amm_data_dir, mid)
    assert (base / "visual" / "cinematography.json").is_file()
    assert len(list((base / FLOW_CACHE).iterdir())) == 1  # one keyed decode

    # series: barcode colour, motion, cut rate, aesthetics
    res = client.get(f"/api/movies/{mid}/series", params={"keys": "visual.*", "from": 0, "to": 28})
    assert res.status_code == 200
    got = {w["key"]: w for w in res.json()["series"]}
    for key, col in (
        ("visual.color", "r"),
        ("visual.motion", "energy"),
        ("visual.cut_rate", "cuts_per_min"),
        ("visual.aesthetic", "aesthetic"),
    ):
        assert key in got and col in got[key]["columns"] and got[key]["t"], key
    assert max(v for v in got["visual.cut_rate"]["values"]["cuts_per_min"]["max"] if v) > 0

    # pose: with no pose model, spans are listed (the heuristic segmenter calls the reel's tone
    # a song) but not measured; nothing is invented
    pose = outs["pose_energy"]
    assert pose["_status"] == "done" and pose["available"] is False

    # API
    summ = client.get(f"/api/movies/{mid}/visual/summary").json()
    assert summ["status"] == "ok" and summ["tags"]["available"] is False
    assert summ["hero_shots"] == []
    assert all(sp["samples"] == 0 and sp.get("energy") is None for sp in summ["pose"]["spans"])
    assert any(g["id"] == "location" for g in summ["catalog"]["groups"])
    one = client.get(f"/api/movies/{mid}/visual/shots/0").json()
    assert one["idx"] == 0 and one["cinematography"]["scale"] is not None
    assert client.get(f"/api/movies/{mid}/visual/shots/999").status_code == 404
    segs = client.get(
        f"/api/movies/{mid}/segments", params={"kinds": "shot,scene", "from": 0, "to": 28}
    ).json()
    shot_seg = segs["kinds"]["shot"]["items"][0]
    assert shot_seg["data"]["visual"]["camera"] is not None
    assert shot_seg["data"]["visual"]["palette"]
    assert "cut_rate" in segs["kinds"]["scene"]["items"][0]["data"]["visual"]

    # idempotent: a re-run reuses the keyed flow decode (no second cache entry)
    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        jid2 = svc.rerun_stage(s, reg, movie, "cinematography").id
    assert claim_next_job(sf, "test-host:12") == jid2
    assert JobRunner(sf, pipe_settings, reg, p12_pconfig, "test-host:12").run_job(jid2) == "done"
    assert len(list((base / FLOW_CACHE).iterdir())) == 1
    with sf() as s:
        again = s.scalars(select(Shot).where(Shot.movie_id == mid).order_by(Shot.idx)).all()
        assert [r.camera_motion for r in again] == [r.camera_motion for r in shots]
