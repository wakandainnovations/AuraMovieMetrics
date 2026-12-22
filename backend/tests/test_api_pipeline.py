"""API contract (docs/API.md): movies, jobs, media (HTTP Range, path safety) and the SSE stream."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_pipeline, get_registry, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import Job, Movie
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from tests.conftest import INGEST_STAGES

pytestmark = pytest.mark.db
REG = default_registry().subset(INGEST_STAGES)  # the ML stages are tested in test_shots_scenes


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: fast_pconfig
    app.dependency_overrides[get_registry] = lambda: REG
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def clip(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "Neelakasham.2024.1080p.mkv"
    dst.parent.mkdir()
    shutil.copy2(clips / "bars.mkv", dst)
    return dst


def run_worker(sf: sessionmaker[Session], s: Settings, pc: PipelineConfig) -> None:
    while (jid := claim_next_job(sf, "test-host:9")) is not None:
        JobRunner(sf, s, REG, pc, "test-host:9").run_job(jid)


def loc_msgs(res: Any) -> dict[str, str]:
    return {e["loc"][-1]: e["msg"] for e in res.json()["detail"]}


def test_post_movie_validation(client: TestClient, clips: Path) -> None:
    cases = [
        ({"source_path": "rel/x.mkv"}, "source_path", "absolute"),
        ({"source_path": "/does/not/exist.mkv"}, "source_path", "not found"),
        ({"source_path": str(clips / "tone.wav")}, "source_path", "not a video"),
        ({"source_path": str(clips / "bars.mkv"), "profile": "turbo"}, "profile", ""),
        ({"source_path": str(clips / "bars.mkv"), "tmdb_id": -3}, "tmdb_id", ""),
    ]
    for body, field, msg in cases:
        res = client.post("/api/movies", json=body)
        assert res.status_code == 422, body
        errs = loc_msgs(res)
        assert field in errs and msg in errs[field].lower()


def test_analyze_flow_list_detail_dedup(
    client: TestClient,
    clip: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    res = client.post(
        "/api/movies",
        json={"source_path": str(clip), "profile": "fast", "language_hint": "ml", "tmdb_id": 5},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    movie, job = body["movie"], body["job"]
    assert movie["title"] == "Neelakasham" and movie["year"] == 2024
    assert movie["status"] == "queued" and movie["languages"] == ["ml"]
    assert movie["analysis_profile"] == "fast" and movie["tmdb_id"] == 5
    assert job["status"] == "queued" and job["kind"] == "analyze"
    assert set(job) == {"id", "movie_id", "movie_title", "kind", "status", "progress", "stage",
                        "eta_s", "error", "created_at", "label"}  # fmt: skip

    active = client.get("/api/jobs", params={"status": "active"}).json()["items"]
    assert [j["id"] for j in active] == [job["id"]]

    # duplicate → 409 with the existing movie id
    dup = client.post("/api/movies", json={"source_path": str(clip)})
    assert dup.status_code == 409
    assert (
        dup.json()["movie_id"] == movie["id"] and "Already in the library" in dup.json()["detail"]
    )

    run_worker(sf, pipe_settings, fast_pconfig)

    lst = client.get("/api/movies").json()
    assert lst["total"] == 1 and lst["facets"] == {"languages": ["ml"], "years": [2024]}
    m = lst["items"][0]
    assert m["status"] == "analyzed" and m["duration_s"] == pytest.approx(6, abs=0.2)
    assert m["progress"] is None
    cases: list[tuple[dict[str, str | int], int]] = [
        ({"q": "neela"}, 1), ({"q": "zzz"}, 0), ({"language": "ml"}, 1), ({"language": "te"}, 0),
        ({"status": "analyzed"}, 1), ({"year": 2023}, 0), ({"sort": "title", "order": "asc"}, 1),
    ]  # fmt: skip
    for params, n in cases:
        assert client.get("/api/movies", params=params).json()["total"] == n, params

    detail = client.get(f"/api/movies/{movie['id']}").json()
    media = detail["media"]
    assert media["proxy"] == f"/api/movies/{movie['id']}/media/proxy.mp4"
    assert media["thumbnails_vtt"].endswith("sprites/thumbs.vtt")
    assert media["audio"]["mono_16k"].endswith("audio/mix_16k.wav")
    assert [w["file"] for w in media["waveform"]] == ["waveform.json", "waveform_overview.json"]
    assert media["subtitles"][0]["language"] == "eng" and media["subtitles"][0]["url"]
    assert [c["title"] for c in media["chapters"]] == ["Opening", "Ending"]
    assert detail["codec_info"]["video"]["codec"] == "h264"
    assert detail["latest_job_id"] == job["id"] and detail["source_available"]

    jd = client.get(f"/api/jobs/{job['id']}").json()
    assert jd["status"] == "done" and jd["progress"] == 1.0
    assert [s["name"] for s in jd["stages"]] == REG.names
    assert all(s["status"] == "done" and s["runtime_s"] is not None for s in jd["stages"])
    assert ["ingest", "proxy"] in jd["edges"]
    assert client.get("/api/movies/999999").status_code == 404


def test_media_range_and_path_safety(
    client: TestClient,
    clip: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    mid = client.post("/api/movies", json={"source_path": str(clip)}).json()["movie"]["id"]
    run_worker(sf, pipe_settings, fast_pconfig)
    url = f"/api/movies/{mid}/media/proxy.mp4"
    full = client.get(url)
    assert full.status_code == 200 and full.headers["content-type"] == "video/mp4"
    assert full.headers["accept-ranges"] == "bytes"
    size = len(full.content)

    part = client.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 100-199/{size}"
    assert part.content == full.content[100:200]
    tail = client.get(url, headers={"Range": "bytes=-50"})
    assert tail.status_code == 206 and tail.content == full.content[-50:]
    assert client.get(url, headers={"Range": f"bytes={size + 10}-"}).status_code == 416
    assert client.head(url).status_code == 200

    vtt = client.get(f"/api/movies/{mid}/media/sprites/thumbs.vtt")
    assert vtt.headers["content-type"].startswith("text/vtt")
    assert client.get(f"/api/movies/{mid}/media/waveform.json").json()["version"] == 2

    # escapes, dotfiles and other movies' dirs are all 404
    (pipe_settings.amm_data_dir / "secret.txt").write_text("nope")
    for bad in [
        f"/api/movies/{mid}/media/../secret.txt",
        f"/api/movies/{mid}/media/%2e%2e/secret.txt",
        f"/api/movies/{mid}/media/..%2Fsecret.txt",
        f"/api/movies/{mid}/media/.checkpoints/ingest.json",
        f"/api/movies/{mid}/media/missing.mp4",
        f"/api/movies/{mid}/media/" + str(clip),
        "/api/movies/424242/media/proxy.mp4",
    ]:
        assert client.get(bad).status_code == 404, bad


def test_cancel_retry_rerun_endpoints(
    client: TestClient,
    clip: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    body = client.post("/api/movies", json={"source_path": str(clip)}).json()
    mid, jid = body["movie"]["id"], body["job"]["id"]

    # rerun refused while a job is active
    r = client.post(f"/api/movies/{mid}/rerun", json={"stage": "proxy"})
    assert r.status_code == 409 and r.json()["job_id"] == jid

    c = client.post(f"/api/jobs/{jid}/cancel").json()
    assert c["status"] == "cancelled"
    assert client.get(f"/api/movies/{mid}").json()["status"] == "new"

    rt = client.post(f"/api/jobs/{jid}/retry")
    assert rt.status_code == 201 and rt.json()["status"] == "queued"
    assert client.post(f"/api/jobs/{rt.json()['id']}/retry").status_code == 409
    run_worker(sf, pipe_settings, fast_pconfig)

    bad = client.post(f"/api/movies/{mid}/rerun", json={"stage": "nope"})
    assert bad.status_code == 422
    rr = client.post(f"/api/movies/{mid}/rerun", json={"stage": "audio", "downstream": True})
    assert rr.status_code == 201 and rr.json()["kind"] == "rerun_stage"
    run_worker(sf, pipe_settings, fast_pconfig)
    jd = client.get(f"/api/jobs/{rr.json()['id']}").json()
    status = {s["name"]: (s["status"], s["forced"]) for s in jd["stages"]}
    assert status == {
        "ingest": ("skipped", False),
        "audio": ("done", True),
        "waveform": ("done", True),
    }

    pipeline = client.get("/api/pipeline").json()
    assert [s["name"] for s in pipeline["stages"]] == REG.names
    assert set(pipeline["profiles"]) == {"fast", "standard", "deep"}


def _sse(text: str) -> list[tuple[str, dict[str, Any], str | None]]:
    out = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        event, data, eid = "message", "", None
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
            elif line.startswith("id:"):
                eid = line[3:].strip()
        if data:
            out.append((event, json.loads(data), eid))
    return out


def test_sse_stream_and_logs(
    client: TestClient,
    clip: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    jid = client.post("/api/movies", json={"source_path": str(clip)}).json()["job"]["id"]
    run_worker(sf, pipe_settings, fast_pconfig)

    with client.stream("GET", f"/api/jobs/{jid}/events") as res:
        assert res.headers["content-type"].startswith("text/event-stream")
        events = _sse(res.read().decode())
    kinds = [e[0] for e in events]
    assert kinds[-1] == "end" and "snapshot" in kinds
    snap = next(e[1] for e in events if e[0] == "snapshot")
    assert snap["status"] == "done" and len(snap["stages"]) == 5
    logs = [e for e in events if e[0] == "log"]
    assert any("Job complete" in e[1]["message"] for e in logs)
    ids = [int(e[2] or 0) for e in logs]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)

    # resume after a Last-Event-ID: only later lines are sent
    with client.stream(
        "GET", f"/api/jobs/{jid}/events", headers={"Last-Event-ID": str(ids[-3])}
    ) as res:
        later = [e for e in _sse(res.read().decode()) if e[0] == "log"]
    assert [int(e[2] or 0) for e in later] == ids[-2:]

    page = client.get(f"/api/jobs/{jid}/logs", params={"after": 0, "limit": 3}).json()
    assert len(page["items"]) == 3 and page["last_id"] == page["items"][-1]["id"]
    assert client.get("/api/jobs/999999/events").status_code == 404


def test_job_eta_while_running(client: TestClient, clip: Path, sf: sessionmaker[Session]) -> None:
    jid = client.post("/api/movies", json={"source_path": str(clip)}).json()["job"]["id"]
    claim_next_job(sf, "test-host:1")
    from datetime import timedelta

    from amm.db.models import StageRun
    from amm.pipeline.queue import now

    with sf.begin() as s:
        s.execute(update(Movie).values(duration_s=600.0))
        s.execute(update(Job).where(Job.id == jid).values(progress=0.05))
        s.execute(
            update(StageRun)
            .where(StageRun.job_id == jid, StageRun.stage == "ingest")
            .values(status="done", metrics={"runtime_s": 2.0})
        )
        s.execute(
            update(StageRun)
            .where(StageRun.job_id == jid, StageRun.stage == "proxy")
            .values(status="running", progress=0.25, started_at=now() - timedelta(seconds=30))
        )
    j = next(x for x in client.get("/api/jobs").json()["items"] if x["id"] == jid)
    assert j["status"] == "running" and j["stage"] == "proxy"
    assert j["eta_s"] is not None and j["eta_s"] >= 90  # proxy alone: 30 s * 0.75 / 0.25
    detail = client.get(f"/api/jobs/{jid}").json()
    proxy = next(s for s in detail["stages"] if s["name"] == "proxy")
    assert proxy["eta_s"] == pytest.approx(90, abs=3)
