"""P05 end to end on the synthetic `cuts.mp4` (known boundaries, title card, end credits):
shots → shot_embeddings → credit_regions → scenes through the real runner, then the timeline and
scene-edit APIs. Embeddings use the weight-free colour-histogram backend here (no model download);
the SigLIP path is covered by `test_siglip_embedder` when the weights are cached."""

from __future__ import annotations

import copy
import itertools
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_pipeline, get_registry, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import Annotation, Movie, Region, Scene, Shot, StageRun
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig, deep_merge
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc
from amm.services.evaluation import LabelRegion, evaluate, load_labels
from tests.fixtures.make_clips import CUTS_TRUTH

pytestmark = pytest.mark.db

LABELS = Path(__file__).parent / "fixtures" / "labels" / "cuts.boundaries.yaml"
P05 = ("shots", "shot_embeddings", "credit_regions", "scenes")


@pytest.fixture(scope="module")
def p05_pconfig(fast_pconfig: PipelineConfig) -> PipelineConfig:
    """Real profiles with colour-histogram embeddings and a min scene length for a 28 s clip."""
    cfg = copy.deepcopy(fast_pconfig)
    stages = dict(cfg.data.stages)
    stages["shot_embeddings"] = deep_merge(stages["shot_embeddings"], {"backend": "color_hist"})
    stages["scenes"] = deep_merge(stages["scenes"], {"min_scene_s": 2.5})
    cfg.data.stages = stages
    return cfg


def _run(sf: sessionmaker[Session], settings: Settings, pc: PipelineConfig, path: Path,
         profile: str = "standard") -> tuple[int, int, str]:  # fmt: skip
    reg = default_registry().subset(P05)
    with sf.begin() as s:
        sub = svc.submit_movie(s, settings, reg, pc, source_path=str(path), profile=profile)
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:5") == jid
    return mid, jid, JobRunner(sf, settings, reg, pc, "test-host:5").run_job(jid)


def _outputs(sf: sessionmaker[Session], jid: int) -> dict[str, dict[str, Any]]:
    with sf() as s:
        rows = s.scalars(select(StageRun).where(StageRun.job_id == jid))
        return {r.stage: dict(r.outputs) | {"_status": r.status, "_err": r.error} for r in rows}


@pytest.fixture
def cuts(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "The.Test.Reel.2026.mp4"
    dst.parent.mkdir(parents=True)
    shutil.copy2(clips / "cuts.mp4", dst)
    dst.chmod(0o444)
    return dst


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, p05_pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: p05_pconfig
    app.dependency_overrides[get_registry] = lambda: default_registry().subset(P05)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_p05_pipeline_on_the_cuts_clip(
    cuts: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    p05_pconfig: PipelineConfig,
    client: TestClient,
) -> None:
    mid, jid, status = _run(sf, pipe_settings, p05_pconfig, cuts)
    outs = _outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in outs.items() if v["_err"]}

    # -- shots: every true boundary found, nothing extra (±0.5 s), transitions typed ----------
    sh = outs["shots"]
    assert sh["detector"] == "transnetv2" and sh["fps"] == 25
    with sf() as s:
        shots = list(s.scalars(select(Shot).where(Shot.movie_id == mid).order_by(Shot.idx)))
    starts = [x.start_s for x in shots]
    assert starts[0] == 0.0 and abs(shots[-1].end_s - 28.0) < 0.05
    assert all(a.end_s == b.start_s for a, b in itertools.pairwise(shots))
    labels = load_labels(LABELS)
    report = evaluate(labels, starts[1:], None, None, tolerance_s=0.5)
    assert report["shots"]["precision"] == 1.0 and report["shots"]["recall"] == 1.0, (
        report["shots"],
        [(x.start_s, x.transition_in, x.boundary_confidence) for x in shots],
    )
    kinds = {round(x.start_s * 2) / 2: x.transition_in for x in shots}
    assert kinds[11.5] == "dissolve" and kinds[14.5] == "fade"
    assert kinds[3.0] == kinds[7.0] == kinds[18.0] == kinds[21.0] == "cut"

    # keyframes: three per shot (start ≤ mid), files on disk, inside the shot
    data = pipe_settings.amm_data_dir / str(mid)
    for x in shots:
        kf = {k["kind"]: k for k in x.keyframe_files}
        assert set(kf) == {"start", "mid", "sharpest"}, x.keyframe_files
        assert x.start_s <= kf["start"]["t"] <= kf["mid"]["t"] < x.end_s
        for k in kf.values():
            assert (data / k["jpg"]).is_file() and (data / k["webp"]).is_file()
        assert x.stats["samples"] >= 1 and x.brightness is not None
    assert (data / "series" / "visual.basic.parquet").is_file()

    # -- embeddings -----------------------------------------------------------------------------
    emb = outs["shot_embeddings"]
    assert emb["backend"] == "color_hist" and emb["shots"] == len(shots)
    with np.load(data / emb["npz"]) as z:
        assert z["shot_mean"].shape[0] == len(shots)
        assert np.allclose(np.linalg.norm(z["emb"].astype(np.float32), axis=1), 1.0, atol=1e-2)

    # -- credits regions: title card at the start, end credits at the end -----------------------
    with sf() as s:
        regions = list(s.scalars(select(Region).where(Region.movie_id == mid)))
    by_kind = {r.kind: r for r in regions}
    assert set(by_kind) == {"title_card", "end_credits"}, [
        (r.kind, r.start_s, r.end_s) for r in regions
    ]
    rep = evaluate(labels, None, None, [LabelRegion(r.kind, r.start_s, r.end_s) for r in regions])
    assert all(v["iou"] >= 0.8 for k, v in rep["regions"].items() if "@" in k), rep["regions"]
    assert by_kind["end_credits"].data["rolling_share"] > 0.5

    # -- scenes: contiguous, credits are their own scenes, every boundary explained ------------
    with sf() as s:
        scenes = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
    assert scenes[0].start_s == 0.0 and abs(scenes[-1].end_s - 28.0) < 0.05
    assert all(a.end_s == b.start_s for a, b in itertools.pairwise(scenes))
    assert scenes[0].region == "title_card" and scenes[-1].region == "end_credits"
    for sc in scenes[1:]:
        assert sc.boundary["rationale"] and sc.confidence is not None
    shot_ids = {x.id for x in shots}
    assert all(set(sc.shot_ids) <= shot_ids and sc.shot_ids for sc in scenes)
    plan = json.loads((data / "scenes" / "plan.json").read_text())
    assert set(plan["unavailable"]) == set()  # audio arrived with P06, the transcript with P07
    assert set(plan["weights"]) == {"visual", "transition", "audio", "transcript"}
    rep = evaluate(labels, None, [sc.start_s for sc in scenes[1:]], None, tolerance_s=1.0)
    assert rep["scenes"]["recall"] == 1.0, rep["scenes"]

    # -- API: segments carry keyframes, regions and scene detail --------------------------------
    seg = client.get(f"/api/movies/{mid}/segments?kinds=shot,scene,region").json()["kinds"]
    assert seg["shot"]["count"] == len(shots)
    assert seg["shot"]["items"][1]["data"]["keyframes"][0]["webp"].startswith("keyframes/")
    assert {r["label"] for r in seg["region"]["items"]} == {"Title card", "End credits"}
    assert seg["scene"]["items"][-1]["label"] == "End credits"
    webp = seg["shot"]["items"][0]["data"]["keyframes"][0]["webp"]
    img = client.get(f"/api/movies/{mid}/media/{webp}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/webp"

    # -- human split / merge / undo -------------------------------------------------------------
    n0 = len(scenes)
    inner = next(sc for sc in scenes if sc.region is None and len(sc.shot_ids) >= 2)
    with sf() as s:
        cut = next(x.start_s for x in s.scalars(select(Shot).where(Shot.id.in_(inner.shot_ids)))
                   if x.start_s > inner.start_s)  # fmt: skip
    r = client.post(f"/api/movies/{mid}/scenes/edits", json={"op": "split", "at_s": cut + 0.3})
    assert r.status_code == 201, r.text
    split = r.json()
    assert split["edit"]["applied_s"] == pytest.approx(cut, abs=1e-3) and split["edit"]["snapped"]
    assert split["scenes"] == n0 + 1 and split["scene"]["start_s"] == pytest.approx(cut, abs=1e-3)
    assert split["scene"]["source"] == "human"
    with sf() as s:
        ann = s.scalars(select(Annotation).where(Annotation.movie_id == mid)).one()
        assert ann.new_value == {"op": "split", "at_s": pytest.approx(cut + 0.3)}
        assert ann.old_value and ann.old_value["scene_idx"] == inner.idx

    r = client.post(f"/api/movies/{mid}/scenes/edits", json={"op": "merge", "at_s": cut})
    assert r.status_code == 201 and r.json()["scenes"] == n0
    r = client.post(f"/api/movies/{mid}/scenes/edits", json={"op": "merge", "at_s": 0.0})
    assert r.status_code == 422  # nothing to merge at the very start
    edits = client.get(f"/api/movies/{mid}/scenes/edits").json()["items"]
    assert [e["op"] for e in edits] == ["split", "merge"]

    # undo the merge → the split is back
    r = client.delete(f"/api/movies/{mid}/scenes/edits/{edits[1]['id']}")
    assert r.status_code == 200 and len(r.json()["items"]) == 1
    with sf() as s:
        n = len(list(s.scalars(select(Scene.id).where(Scene.movie_id == mid))))
    assert n == n0 + 1

    # a rerun of the scenes stage keeps the human edit
    from amm.services.movies import rerun_stage

    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        job = rerun_stage(s, default_registry().subset(P05), movie, "scenes")
        jid2 = job.id
    assert claim_next_job(sf, "test-host:5") == jid2
    reg = default_registry().subset(P05)
    assert JobRunner(sf, pipe_settings, reg, p05_pconfig, "test-host:5").run_job(jid2) == "done"
    status2 = {k: v["_status"] for k, v in _outputs(sf, jid2).items()}
    assert status2["shots"] == "skipped" and status2["scenes"] == "done"
    with sf() as s:
        again = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
    assert len(again) == n0 + 1
    assert any(sc.source == "human" and sc.start_s == pytest.approx(cut, abs=1e-3) for sc in again)

    assert truth_matches_labels()


def truth_matches_labels() -> bool:
    """The committed label file and the generator's ground truth must agree."""
    lab = load_labels(LABELS)
    assert lab.shots is not None and lab.scenes is not None and lab.regions is not None
    assert [p.t for p in lab.shots] == CUTS_TRUTH["shots"]
    assert [p.t for p in lab.scenes] == CUTS_TRUTH["scenes"]
    regions: list[dict[str, Any]] = CUTS_TRUTH["regions"]  # type: ignore[assignment]
    assert [(r.kind, r.start_s, r.end_s) for r in lab.regions] == [
        (r["kind"], r["start_s"], r["end_s"]) for r in regions
    ]
    return True


def test_fast_profile_uses_pyscenedetect(
    cuts: Path, sf: sessionmaker[Session], pipe_settings: Settings, p05_pconfig: PipelineConfig
) -> None:
    mid, jid, status = _run(sf, pipe_settings, p05_pconfig, cuts, profile="fast")
    outs = _outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in outs.items() if v["_err"]}
    assert outs["shots"]["detector"] == "pyscenedetect-adaptive"
    with sf() as s:
        starts = list(
            s.scalars(select(Shot.start_s).where(Shot.movie_id == mid).order_by(Shot.idx))
        )
    # hard cuts are found by the fallback too (it cannot type dissolves/fades)
    rep = evaluate(load_labels(LABELS), starts[1:], None, None, tolerance_s=1.0)
    hard = {3.0, 7.0, 18.0, 21.0}
    assert hard <= {t for _, t in rep["shots"]["matches"]}, rep["shots"]
