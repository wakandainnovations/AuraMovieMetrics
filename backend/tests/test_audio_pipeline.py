"""P06 end to end on the synthetic `soundtrack.mp4` (known sections: music with a 120 BPM kick,
an explosion burst, silence, a voice, the music again, voice over music) through the real runner:
audio_separation → audio_segmentation → audio_events → audio_features → bgm_cues, then the
segments/series/media APIs. Uses the weight-free backends (hpss stems, heuristic tagger, chroma
embeddings, no inaSpeechSegmenter): the real models are covered in test_audio_models.py."""

from __future__ import annotations

import itertools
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
from amm.db.models import AudioEvent, AudioSegment, BgmCue, StageRun
from amm.ml import audio_io
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc
from amm.services.series import read_series
from tests.fixtures.make_clips import SOUNDTRACK_TRUTH as TRUTH

pytestmark = pytest.mark.db

P06 = ("audio_separation", "audio_segmentation", "audio_events", "audio_features", "bgm_cues")


def _overlap(a: float, b: float, c: float, d: float) -> float:
    return max(0.0, min(b, d) - max(a, c))


@pytest.fixture
def soundtrack(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "Sound.Check.2026.mp4"
    dst.parent.mkdir(parents=True)
    shutil.copy2(clips / "soundtrack.mp4", dst)
    dst.chmod(0o444)
    return dst


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: fast_pconfig
    app.dependency_overrides[get_registry] = lambda: default_registry().subset(P06)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _run(
    sf: sessionmaker[Session], settings: Settings, pc: PipelineConfig, path: Path
) -> tuple[int, int, str]:
    reg = default_registry().subset(P06)
    with sf.begin() as s:
        sub = svc.submit_movie(s, settings, reg, pc, source_path=str(path), profile="standard")
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:6") == jid
    return mid, jid, JobRunner(sf, settings, reg, pc, "test-host:6").run_job(jid)


def _outputs(sf: sessionmaker[Session], jid: int) -> dict[str, dict[str, Any]]:
    with sf() as s:
        rows = s.scalars(select(StageRun).where(StageRun.job_id == jid))
        return {r.stage: dict(r.outputs) | {"_status": r.status, "_err": r.error} for r in rows}


def test_p06_pipeline_on_the_soundtrack_clip(
    soundtrack: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    client: TestClient,
) -> None:
    mid, jid, status = _run(sf, pipe_settings, fast_pconfig, soundtrack)
    outs = _outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in outs.items() if v["_err"]}
    data = pipe_settings.amm_data_dir / str(mid)

    # -- stems: every file the full length; the 4 sources add back up to the mix -------------
    sep = outs["audio_separation"]
    assert sep["approximate"] is True and sep["model"] == "hpss_v1"
    mix = audio_io.read(data / "audio/mix_44k_stereo.wav")
    stems = {n: audio_io.read(data / rel) for n, rel in sep["stems"].items()}
    assert set(stems) == {"vocals", "drums", "bass", "other", "music"}
    assert all(x.shape == mix.shape for x in stems.values())
    total = stems["vocals"] + stems["drums"] + stems["bass"] + stems["other"]
    err_db = 10 * np.log10(np.mean((total - mix) ** 2) / np.mean(mix**2))
    assert err_db < -25, err_db  # chunked (4 s) + crossfaded: no seams
    summed = stems["drums"] + stems["bass"] + stems["other"]
    ok = np.abs(summed) < 0.999  # PCM FLAC clips at full scale
    assert ok.mean() > 0.99
    np.testing.assert_allclose(stems["music"][ok], summed[ok], atol=2e-4)
    assert not (data / "audio/stems/.parts").exists()
    # approximate stems muffle voices, so speech is read from the mix, less the sung stretches
    seg = outs["audio_segmentation"]
    assert seg["lyrics_audio"] == "audio/mix_44k_stereo.wav"
    dialogue = audio_io.read(data / seg["stems"]["dialogue"])
    unsung = np.ones(len(mix), bool)
    for a, b in seg["song_regions"]:
        unsung[int((a - 1) * 44100) if a > 1 else 0 : int((b + 1) * 44100)] = False
    assert unsung.any()
    np.testing.assert_allclose(dialogue[unsung], np.clip(mix[unsung], -1, 1), atol=2e-4)

    # -- classes: contiguous cover, and the known sections ------------------------------------
    with sf() as s:
        segs = list(
            s.scalars(
                select(AudioSegment)
                .where(AudioSegment.movie_id == mid)
                .order_by(AudioSegment.start_s)
            )
        )
        events = list(s.scalars(select(AudioEvent).where(AudioEvent.movie_id == mid)))
        cues = list(
            s.scalars(select(BgmCue).where(BgmCue.movie_id == mid).order_by(BgmCue.start_s))
        )
    assert segs[0].start_s == 0 and segs[-1].end_s == pytest.approx(30, abs=0.15)
    assert all(abs(a.end_s - b.start_s) < 1e-6 for a, b in itertools.pairwise(segs))
    assert all(sg.data.get("rationale") and 0 <= sg.confidence <= 1 for sg in segs)

    def share(labels: set[str], a: float, b: float) -> float:
        return sum(_overlap(sg.start_s, sg.end_s, a, b) for sg in segs if sg.label in labels) / (
            b - a
        )

    sa, sb = TRUTH["silence"]
    assert share({"silence"}, sa + 0.3, sb - 0.3) > 0.9, [
        (x.label, x.start_s, x.end_s) for x in segs
    ]
    for a, b in TRUTH["music"]:
        assert share({"music", "speech_over_music"}, a + 0.5, b - 0.5) > 0.8
    va, vb = TRUTH["speech"]
    assert share({"speech", "speech_over_music"}, va + 0.5, vb - 0.5) > 0.6
    assert (data / "audio/stems/dialogue.flac").is_file()
    assert outs["audio_segmentation"]["stems"] == {"dialogue": "audio/stems/dialogue.flac"}

    # -- events: the burst --------------------------------------------------------------------
    ea, eb = TRUTH["explosion"]
    boom = [e for e in events if e.label == "explosion"]
    assert boom and any(_overlap(e.start_s, e.end_s, ea, eb) > 0 for e in boom), [
        (e.label, e.start_s) for e in events
    ]
    assert boom[0].data["icon"] == "bomb" and boom[0].source in ("mix", "music", "both")
    assert outs["audio_events"]["sources"] == ["mix", "music"]

    # -- features -----------------------------------------------------------------------------
    pyln = pytest.importorskip("pyloudnorm")
    ref = pyln.Meter(44100).integrated_loudness(mix.astype(np.float64))
    summ = outs["audio_features"]["summary"]
    assert abs(summ["integrated_lufs"] - ref) < 0.3
    rhythm = read_series(data / "series/audio.rhythm.parquet")
    tempo = rhythm.columns["tempo"][(rhythm.t > 1.5) & (rhythm.t < 4.5)]
    assert np.all(np.abs(tempo - TRUTH["tempo_bpm"]) < 4), tempo
    sil = read_series(data / "series/audio.silence.parquet")
    assert sil.columns["value"][int(8.5)] > 0.5 and sil.columns["value"][int(2.5)] < 0.1
    energy = read_series(data / "series/audio.music_energy.parquet")
    e = energy.columns["value"]
    assert (
        e[(energy.t > 1) & (energy.t < 5)].mean()
        > e[(energy.t > 7.5) & (energy.t < 9.5)].mean() + 0.3
    )
    snr = read_series(data / "series/audio.intelligibility.parquet").columns["snr_db"]
    assert np.isnan(snr[8]) and np.isfinite(snr[12:16]).any()
    assert (data / "audio/scene_features.parquet").is_file()
    assert outs["audio_features"]["scene_features"] == {"audio": "audio/scene_features.parquet"}

    # -- BGM: the two copies of the loop are one recurring theme ------------------------------
    assert len(cues) >= 2, [(c.start_s, c.end_s) for c in cues]
    first = next(c for c in cues if c.start_s < 2)
    again = next(c for c in cues if 16 <= c.start_s <= 20)
    assert first.theme_id == again.theme_id and first.data["recurring"]
    assert all(c.data.get("rationale") for c in cues)

    # -- API ----------------------------------------------------------------------------------
    r = client.get(
        f"/api/movies/{mid}/segments", params={"kinds": "audio_class,audio_event,bgm_cue,bgm_drop"}
    )
    assert r.status_code == 200, r.text
    kinds = r.json()["kinds"]
    assert kinds["audio_class"]["count"] == len(segs)
    item = kinds["audio_class"]["items"][0]
    assert item["group"] in {
        "speech",
        "speech_over_music",
        "singing",
        "music",
        "effects",
        "silence",
    }
    assert "scores" in item["data"] and item["data"]["rationale"]
    ev = next(x for x in kinds["audio_event"]["items"] if x["group"] == "explosion")
    assert ev["label"] == "Explosion" and ev["data"]["icon"] == "bomb"
    assert kinds["bgm_cue"]["count"] == len(cues)
    assert kinds["bgm_drop"]["count"] == sum(len(c.data["drops"]) for c in cues)
    cat = client.get(f"/api/movies/{mid}/series/catalog").json()
    keys = {x["key"] for x in cat["items"]} if isinstance(cat, dict) else {x["key"] for x in cat}
    assert {"audio.loudness", "audio.music_energy", "audio.class", "audio.events"} <= keys
    media = client.get(f"/api/movies/{mid}").json()["media"]
    stems_view = media["stems"]
    assert [x["name"] for x in stems_view["items"]] == [
        "dialogue",
        "music",
        "vocals",
        "drums",
        "bass",
        "other",
    ]
    assert stems_view["approximate"] is True
    flac = client.get(stems_view["items"][0]["url"], headers={"Range": "bytes=0-99"})
    assert flac.status_code == 206 and flac.headers["content-type"] == "audio/flac"
    assert flac.content[:4] == b"fLaC"


def test_separation_resumes_from_its_checkpoint(
    soundtrack: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """A worker dying mid-separation resumes at the next chunk and still yields seamless stems."""
    from amm.ml.separation import HpssSeparator

    calls: list[int] = []
    real = HpssSeparator.separate

    def flaky(self: HpssSeparator, audio: np.ndarray) -> np.ndarray:
        calls.append(len(audio))
        if len(calls) == 4:
            raise RuntimeError("worker died")
        return real(self, audio)

    monkeypatch.setattr(HpssSeparator, "separate", flaky)
    mid, _jid, status = _run(sf, pipe_settings, fast_pconfig, soundtrack)
    assert status == "done"
    n_chunks = 8  # 30 s in 4 s chunks (the 2 s tail joins the last chunk)
    # chunks 1-3 were not redone; chunk 4 was, with at most the 2 worked on beside it
    assert n_chunks + 1 <= len(calls) <= n_chunks + 3, calls
    data = pipe_settings.amm_data_dir / str(mid)
    mix = audio_io.read(data / "audio/mix_44k_stereo.wav")
    st = {
        n: audio_io.read(data / f"audio/stems/{n}.flac")
        for n in ("vocals", "drums", "bass", "other")
    }
    total = sum(st.values())
    assert 10 * np.log10(np.mean((total - mix) ** 2) / np.mean(mix**2)) < -25


def test_skipped_separation_discards_a_stale_checkpoint_and_parts(
    soundtrack: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
) -> None:
    """An interrupted attempt's part files and checkpoint must not outlive a later job that
    reuses the earlier complete run (or be resumed by a run with other settings)."""
    from amm.db.models import Movie

    mid, _, status = _run(sf, pipe_settings, fast_pconfig, soundtrack)
    assert status == "done"
    data = pipe_settings.amm_data_dir / str(mid)
    parts = data / "audio/stems/.parts"
    parts.mkdir()
    (parts / "vocals.00000.flac").write_bytes(b"stale")
    ckpt = data / ".checkpoints/audio_separation.json"
    ckpt.parent.mkdir(exist_ok=True)
    ckpt.write_text('{"next": 3, "model": "hpss_v1", "fp": "old", "chunks": 8}')

    reg = default_registry().subset(P06)
    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        jid = svc.rerun_stage(s, reg, movie, "audio_events").id
    assert claim_next_job(sf, "test-host:6") == jid
    assert JobRunner(sf, pipe_settings, reg, fast_pconfig, "test-host:6").run_job(jid) == "done"
    outs = _outputs(sf, jid)
    assert outs["audio_separation"]["_status"] == "skipped"
    assert outs["audio_events"]["_status"] == "done"
    assert not parts.exists() and not ckpt.exists()
