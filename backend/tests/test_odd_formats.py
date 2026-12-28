"""Real files with odd formats through ingest → proxy / audio (see fixtures/odd_clips.py)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Movie
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import formats
from amm.services import movies as svc
from amm.services.media import ffprobe, pick_audio_stream, probe_duration, video_streams
from tests.conftest import INGEST_STAGES
from tests.fixtures import odd_clips as odd
from tests.test_ingest import outputs

needs_db = pytest.mark.db


def run(
    sf: sessionmaker[Session], settings: Settings, pconfig: PipelineConfig, path: Path, **kw: Any
) -> tuple[Path, dict[str, dict[str, Any]], Movie]:
    reg = default_registry().subset(INGEST_STAGES)
    with sf.begin() as s:
        sub = svc.submit_movie(
            s, settings, reg, pconfig, source_path=str(path), profile="fast", **kw
        )
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:1") == jid
    status = JobRunner(sf, settings, reg, pconfig, "test-host:1").run_job(jid)
    out = outputs(sf, jid)
    assert status == "done", {k: v["_err"] for k, v in out.items()}
    with sf() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        s.expunge(movie)
    return settings.amm_data_dir / str(mid), out, movie


def grey(path: Path, at: float, w: int, h: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path), "-frames:v", "1",
         "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(h, w).astype(float)


def tone_hz(x: np.ndarray, sr: int) -> float:
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.fft.rfftfreq(len(x), 1 / sr)[int(spec.argmax())])


def sound(d: Path, name: str = "audio/mix_16k.wav") -> tuple[np.ndarray, int]:
    import soundfile as sf_

    x, sr = sf_.read(str(d / name), dtype="float32")
    return x, sr


@needs_db
def test_hdr_is_tone_mapped(sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path) -> None:
    d, out, _ = run(sf, pipe_settings, fast_pconfig, odd.hdr10(tmp_path / "hdr.mkv"))
    assert out["proxy"]["tone_mapped"] == "HDR10 (PQ)"
    v = video_streams(ffprobe(d / "proxy.mp4"))[0]
    assert v["pix_fmt"] == "yuv420p"
    img = grey(d / "proxy.mp4", 1.0, 384, 216)
    patch = [img[108, int((i + 0.5) * 64)] for i in range(len(odd.NITS))]
    assert patch == sorted(patch)
    assert patch[0] < 12  # black is black (untreated PQ: 5 nits already at 63 of 255)
    assert 130 <= patch[4] <= 200  # diffuse white (203 nits) is bright, not clipped
    assert patch[5] - patch[4] > 25  # and highlights are still told apart from it


@needs_db
def test_variable_rate_becomes_constant(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    src = odd.vfr(tmp_path / "vfr.mp4")
    assert formats.is_vfr(video_streams(ffprobe(src))[0])
    d, _, movie = run(sf, pipe_settings, fast_pconfig, src)
    probe = ffprobe(d / "proxy.mp4")
    v = video_streams(probe)[0]
    assert not formats.is_vfr(v)
    assert probe_duration(probe) == pytest.approx(6.0, abs=0.2)
    fps = int(v["avg_frame_rate"].split("/")[0]) / int(v["avg_frame_rate"].split("/")[1])
    assert fps == pytest.approx(movie.fps, rel=0.01)
    assert int(v["nb_frames"]) == pytest.approx(6.0 * fps, abs=3)  # frame k is at k / fps


def comb(img: np.ndarray) -> float:
    """Row-to-row zigzag, the signature of two moments woven into one frame."""
    return float(np.abs(img[:-2] - 2 * img[1:-1] + img[2:]).mean())


@needs_db
@pytest.mark.parametrize("flagged", [True, False])
def test_interlaced_is_deinterlaced(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path, flagged: bool
) -> None:
    src = odd.interlaced(tmp_path / "tv.mkv", flagged=flagged)
    d, out, _ = run(sf, pipe_settings, fast_pconfig, src)
    assert out["ingest"]["field_order"] in (formats.INTERLACED if flagged else {"unmarked"})
    a = np.mean([comb(grey(src, t, 320, 240)) for t in (1.0, 2.0, 3.0)])
    b = np.mean([comb(grey(d / "proxy.mp4", t, 320, 240)) for t in (1.0, 2.0, 3.0)])
    assert b < 0.75 * a


@needs_db
def test_track_choice(sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path) -> None:
    src = odd.two_languages(tmp_path / "multi.mkv")
    info = svc.inspect_source(pipe_settings, fast_pconfig, str(src), "en")
    assert [t["commentary"] for t in info["audio"]] == [True, False, False]
    assert info["picked_audio"] == info["audio"][2]["index"]
    # nothing asked: the commentary is skipped although it is the default track
    d, _, _ = run(sf, pipe_settings, fast_pconfig, src)
    assert tone_hz(*sound(d)) == pytest.approx(440, abs=5)


@needs_db
@pytest.mark.parametrize(("choice", "hz"), [(1, 220), (3, 880)])
def test_chosen_track_wins(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path, choice: int, hz: int
) -> None:
    src = odd.two_languages(tmp_path / "multi.mkv")
    d, _, movie = run(sf, pipe_settings, fast_pconfig, src, audio_stream=choice, language_hint="ta")
    assert tone_hz(*sound(d)) == pytest.approx(hz, abs=5)
    assert (movie.codec_info or {})["audio_choice"] == choice


@needs_db
def test_a_missing_track_is_refused(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    src = odd.two_languages(tmp_path / "multi.mkv")
    with sf() as s, pytest.raises(svc.SubmitError, match="no audio track 9"):
        svc.submit_movie(s, pipe_settings, default_registry(), fast_pconfig,
                         source_path=str(src), audio_stream=9)  # fmt: skip


@needs_db
def test_centre_dialogue_survives_the_downmix(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    d, _, _ = run(sf, pipe_settings, fast_pconfig, odd.surround(tmp_path / "dts.mkv"))
    x, sr = sound(d)
    assert tone_hz(x, sr) == pytest.approx(1000, abs=5)
    level = float(np.sqrt(np.mean(x[sr : 3 * sr] ** 2)))
    assert level > 0.3 / np.sqrt(2) * 0.25  # at most 12 dB below the centre channel


@needs_db
def test_late_sound_keeps_its_place(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    d, _, _ = run(sf, pipe_settings, fast_pconfig, odd.late_audio(tmp_path / "late.mkv"))
    x, sr = sound(d)
    first = int(np.argmax(np.abs(x) > 0.02)) / sr
    assert first == pytest.approx(1.5, abs=0.1)


@needs_db
def test_damaged_stretch_does_not_shift_the_rest(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    d, out, movie = run(sf, pipe_settings, fast_pconfig, odd.damaged(tmp_path / "bad.ts"))
    assert out["proxy"]["decode_errors"] > 0
    probe = ffprobe(d / "proxy.mp4")
    assert probe_duration(probe) == pytest.approx(10.0, abs=0.6)
    x, sr = sound(d)
    assert len(x) / sr == pytest.approx(10.0, abs=0.6)
    assert movie.duration_s == pytest.approx(10.0, abs=0.6)


@needs_db
def test_cut_off_file_is_analysed_as_far_as_it_goes(
    sf: Any, pipe_settings: Any, fast_pconfig: Any, tmp_path: Path
) -> None:
    d, _, movie = run(sf, pipe_settings, fast_pconfig, odd.cut_off(tmp_path / "short.mkv"))
    got = probe_duration(ffprobe(d / "proxy.mp4")) or 0.0
    assert 2.0 < got < 9.0
    assert movie.duration_s == pytest.approx(got, abs=0.3)


# --- rules --------------------------------------------------------------------------------
def test_ordinary_sources_keep_the_original_filter_chain() -> None:
    """Existing films must not change: this is the chain every version so far has used."""
    assert formats.video_filters(
        out_h=720, fps_out=None, deinterlace=None, tone_map=False, hold_first_frame=False
    ) == ("scale=trunc(720*dar/2)*2:720:flags=bicubic:out_range=tv,setsar=1,format=yuv420p")


def test_rates() -> None:
    assert formats.snap_rate(23.97) == pytest.approx(24000 / 1001)
    assert formats.snap_rate(29.7) == pytest.approx(30000 / 1001)
    assert formats.snap_rate(16.7) == 16.7
    assert not formats.is_vfr({"r_frame_rate": "24000/1001", "avg_frame_rate": "24000/1001"})
    assert not formats.is_vfr({"r_frame_rate": "24/1", "avg_frame_rate": "0/0"})
    assert "fps=24000/1001" in formats.video_filters(
        out_h=720, fps_out=24000 / 1001, deinterlace=None, tone_map=False, hold_first_frame=False
    )


def test_audio_pick_order() -> None:
    def a(i: int, lang: str, title: str = "", default: int = 0) -> dict[str, Any]:
        return {"index": i, "codec_type": "audio", "tags": {"language": lang, "title": title},
                "disposition": {"default": default}}  # fmt: skip

    probe = {"streams": [a(1, "eng", "Audio Description", 1), a(2, "tel"), a(3, "hin", "", 1)]}

    def pick(hint: str | None, chosen: int | None = None) -> int | None:
        return (pick_audio_stream(probe, hint, chosen) or {}).get("index")

    assert pick("te") == 2
    assert pick(None) == 3
    assert pick("en") == 3  # the only English track is a description track
    assert pick("te", 1) == 1
    only = {"streams": [a(1, "eng", "Commentary")]}
    assert (pick_audio_stream(only, None) or {}).get("index") == 1


def test_long_films_are_segmented_in_pieces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import soundfile as sf_

    from amm.ml import ina

    wav = tmp_path / "mix.wav"
    sf_.write(str(wav), np.zeros(16000 * 10, np.float32), 16000, subtype="PCM_16")
    lengths: list[float] = []

    def fake(p: Path, **_: Any) -> list[tuple[str, float, float]]:
        d = sf_.info(str(p)).duration
        lengths.append(d)
        return [("speech", 0.0, d / 2), ("music", d / 2, d)] if len(lengths) < 3 else [
            ("music", 0.0, d)]  # fmt: skip

    monkeypatch.setattr(ina, "segment", fake)
    got = ina.segment_long(wav, 4.0, tmp_path / "w", lambda f: None)
    assert sum(lengths) == pytest.approx(10.0) and len(lengths) == 3
    assert got[0][:2] == ("speech", 0.0) and got[0][2] == pytest.approx(5 / 3, abs=0.001)
    assert got[-1][0] == "music" and got[-1][2] == pytest.approx(10.0)
    assert len(got) == 4  # music on both sides of the last cut is one segment
    assert not (tmp_path / "w" / "ina_piece.wav").exists()
