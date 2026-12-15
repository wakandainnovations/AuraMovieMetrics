"""The real ingest family (ingest → proxy/audio → thumbnails/waveform) on every synthetic format,
plus the real CC-BY clip when downloaded. Also: rejection of non-videos, dedup, read-only source."""

from __future__ import annotations

import itertools
import json
import os
import shutil
import stat
import subprocess
import wave
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Movie, StageRun
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc
from amm.services.media import fast_hash, ffprobe
from tests.conftest import INGEST_STAGES

pytestmark = pytest.mark.db

FORMATS = ["bars.mkv", "bars.avi", "bars.mov", "bars.webm", "silent.mp4"]
TRAILER = Path(__file__).parent / "fixtures" / "downloaded" / "sintel_trailer-480p.mp4"


def _readonly_copy(src: Path, tmp_path: Path) -> Path:
    """Sources are read-only on disk in these tests: any write attempt would fail loudly."""
    dst = tmp_path / "src" / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    dst.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    return dst


def analyze(
    sf: sessionmaker[Session],
    settings: Settings,
    pconfig: PipelineConfig,
    path: Path,
    profile: str = "fast",
) -> tuple[int, int, str]:
    reg = default_registry().subset(INGEST_STAGES)
    with sf.begin() as s:
        sub = svc.submit_movie(s, settings, reg, pconfig, source_path=str(path), profile=profile)
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:1") == jid
    status = JobRunner(sf, settings, reg, pconfig, "test-host:1").run_job(jid)
    return mid, jid, status


def outputs(sf: sessionmaker[Session], jid: int) -> dict[str, dict[str, Any]]:
    with sf() as s:
        rows = s.scalars(select(StageRun).where(StageRun.job_id == jid))
        return {r.stage: dict(r.outputs) | {"_status": r.status, "_err": r.error} for r in rows}


def keyframe_times(path: Path) -> list[float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
         "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return [float(x) for x in out.split() if x.strip()]


@pytest.mark.parametrize("name", FORMATS)
def test_ingest_family_on_each_format(
    name: str,
    clips: Path,
    tmp_path: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    src = _readonly_copy(clips / name, tmp_path)
    before = (fast_hash(src), src.stat().st_mtime_ns)
    mid, jid, status = analyze(sf, pipe_settings, fast_pconfig, src)
    outs = outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in outs.items()}
    assert (fast_hash(src), src.stat().st_mtime_ns) == before  # source untouched
    d = pipe_settings.amm_data_dir / str(mid)

    # ingest: probe + movie row
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None
        assert m.duration_s == pytest.approx(6.0, abs=0.2)
        assert m.width == 320 and m.height == 240
        assert m.codec_info["video"]["codec"]
        assert m.file_hash == before[0]
    assert json.loads((d / "probe.json").read_text())["streams"]

    # proxy: browser-safe H.264 (+ AAC), keyframe every second, faststart
    proxy = d / "proxy.mp4"
    probe = ffprobe(proxy)
    codecs = {s["codec_type"]: s["codec_name"] for s in probe["streams"]}
    assert codecs["video"] == "h264"
    assert codecs.get("audio") == (None if name == "silent.mp4" else "aac")
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert v["pix_fmt"] == "yuv420p" and v["height"] == 240
    kf = keyframe_times(proxy)
    assert len(kf) >= 6 and max(b - a for a, b in itertools.pairwise(kf)) <= 1.05
    head = proxy.read_bytes()[:4096]
    assert head.find(b"moov") != -1 and head.find(b"moov") < max(head.find(b"mdat"), 4096)

    # thumbnails: 1 per 2 s, WebVTT cues pointing into sprite sheets
    vtt = (d / "sprites" / "thumbs.vtt").read_text()
    assert vtt.startswith("WEBVTT")
    assert vtt.count("-->") == 3
    assert "sprite_001.jpg#xywh=0,0,160,120" in vtt
    assert (d / "sprites" / "sprite_001.jpg").stat().st_size > 1000

    # audio + waveform
    if name == "silent.mp4":
        assert outs["audio"]["has_audio"] is False
        wf = json.loads((d / "waveform.json").read_text())
        assert wf["length"] == 0
    else:
        with wave.open(str(d / "audio" / "mix_16k.wav")) as w:
            assert (w.getframerate(), w.getnchannels()) == (16000, 1)
            assert w.getnframes() / 16000 == pytest.approx(6.0, abs=0.1)
        with wave.open(str(d / "audio" / "mix_44k_stereo.wav")) as w:
            assert (w.getframerate(), w.getnchannels()) == (44100, 2)
        wf = json.loads((d / "waveform.json").read_text())
        assert wf["version"] == 2 and wf["bits"] == 8 and wf["sample_rate"] == 16000
        assert wf["length"] == pytest.approx(6 * 50, abs=2)
        peaks = wf["data"]
        # 1 kHz beeps (0.5 amplitude) for the first 100 ms of each second, quieter bed elsewhere
        beep = max(peaks[1:10:2])
        bed = max(peaks[31:90:2])
        assert beep > bed > 0
        ov = json.loads((d / "waveform_overview.json").read_text())
        assert ov["length"] == pytest.approx(12, abs=1)

    # every stage recorded runtime + peak memory
    with sf() as s:
        for r in s.scalars(select(StageRun).where(StageRun.job_id == jid)):
            assert r.metrics["runtime_s"] >= 0 and r.metrics["peak_rss_mb"] > 0


def test_mkv_subtitles_and_chapters_are_kept(
    clips: Path,
    tmp_path: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    src = _readonly_copy(clips / "bars.mkv", tmp_path)
    mid, jid, status = analyze(sf, pipe_settings, fast_pconfig, src)
    assert status == "done"
    ing = outputs(sf, jid)["ingest"]
    (sub,) = ing["subtitles"]
    assert sub["language"] == "eng" and sub["kind"] == "text"
    d = pipe_settings.amm_data_dir / str(mid)
    vtt = (d / sub["vtt"]).read_text()
    assert vtt.startswith("WEBVTT") and "Colour bars, take one." in vtt
    assert "00:00.500 --> 00:02.000" in vtt  # WebVTT short (mm:ss.ttt) timestamps
    assert "Beep every second." in (d / sub["original"]).read_text()
    assert [c["title"] for c in ing["chapters"]] == ["Opening", "Ending"]


def test_mov_ntsc_rate_and_profiles(
    clips: Path,
    tmp_path: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    src = _readonly_copy(clips / "bars.mov", tmp_path)
    mid, jid, _ = analyze(sf, pipe_settings, fast_pconfig, src, profile="deep")
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None and m.fps == pytest.approx(29.97, abs=0.01)
        assert m.analysis_profile == "deep"
    assert outputs(sf, jid)["proxy"]["height"] == 240  # never upscaled, even on deep (1080p)


@pytest.mark.parametrize(
    ("name", "msg"),
    [
        ("tone.wav", "no video stream"),
        ("still.png", "still image"),
        ("garbage.mp4", "Not a video"),
    ],
)
def test_non_videos_are_rejected(
    name: str,
    msg: str,
    clips: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    with sf.begin() as s, pytest.raises(svc.SubmitError) as err:
        svc.submit_movie(
            s, pipe_settings, default_registry(), fast_pconfig, source_path=str(clips / name)
        )
    assert err.value.field == "source_path"
    assert msg.lower() in err.value.message.lower()


@pytest.mark.parametrize(
    ("path", "msg"),
    [("relative/film.mkv", "absolute"), ("/no/such/film.mkv", "not found"), ("/tmp", "folder")],
)
def test_bad_paths_are_rejected(
    path: str, msg: str, sf: sessionmaker[Session], pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:  # fmt: skip
    with sf.begin() as s, pytest.raises(svc.SubmitError) as err:
        svc.submit_movie(s, pipe_settings, default_registry(), fast_pconfig, source_path=path)
    assert msg in err.value.message.lower()


def test_resubmitting_the_same_file_dedups(
    clips: Path,
    tmp_path: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    reg = default_registry()
    src = _readonly_copy(clips / "bars.webm", tmp_path)
    renamed = tmp_path / "elsewhere" / "Totally.Different.Name.2024.webm"
    renamed.parent.mkdir()
    shutil.copy2(src, renamed)
    with sf.begin() as s:
        first = svc.submit_movie(s, pipe_settings, reg, fast_pconfig, source_path=str(src))
        assert first.movie.title == "Bars"
    for p in (src, renamed):
        with sf.begin() as s, pytest.raises(svc.DuplicateMovieError) as dup:
            svc.submit_movie(s, pipe_settings, reg, fast_pconfig, source_path=str(p))
        assert dup.value.movie_id == first.movie.id


def test_source_changed_after_submit_fails_cleanly(
    clips: Path,
    tmp_path: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    src = tmp_path / "film.mkv"
    shutil.copy2(clips / "bars.mkv", src)
    reg = default_registry().subset(INGEST_STAGES)
    with sf.begin() as s:
        jid = svc.submit_movie(s, pipe_settings, reg, fast_pconfig, source_path=str(src)).job.id
    shutil.copy2(clips / "bars.avi", src)  # swapped under us
    claim_next_job(sf, "test-host:1")
    status = JobRunner(sf, pipe_settings, reg, fast_pconfig, "test-host:1").run_job(jid)
    assert status == "failed"
    ing = outputs(sf, jid)["ingest"]
    assert "hash mismatch" in ing["_err"]


@pytest.mark.skipif(not TRAILER.is_file(), reason="run scripts/fetch_test_media.sh")
def test_real_cc_by_clip(
    tmp_path: Path, sf: sessionmaker[Session], pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:  # fmt: skip
    """Sintel trailer (CC BY 3.0, Blender Foundation): 52 s, 854x480, H.264/AAC."""
    src = _readonly_copy(TRAILER, tmp_path)
    mid, jid, status = analyze(sf, pipe_settings, fast_pconfig, src, profile="standard")
    assert status == "done"
    d = pipe_settings.amm_data_dir / str(mid)
    p = ffprobe(d / "proxy.mp4")
    v = next(s for s in p["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (854, 480)  # 480p source is not upscaled to 720p
    thumbs = outputs(sf, jid)["thumbnails"]
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None and m.duration_s == pytest.approx(52.2, abs=0.1)
    assert thumbs["count"] == 27  # t = 0, 2, …, 52 s
    assert os.path.getsize(d / "audio" / "mix_16k.wav") > 1_000_000
