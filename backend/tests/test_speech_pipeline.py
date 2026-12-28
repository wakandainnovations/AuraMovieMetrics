"""P07 end to end through the real runner on `bars.mkv` (an English SRT track): asr (subtitles
backend) → diarization (MFCC lines) → scenes → translate (passthrough) → transcript_qc, then the
transcript and segments APIs. Weight-free; the real Whisper + WeSpeaker path is
`test_whisper_wespeaker_on_two_voices`, skipped when the weights (or macOS `say`) are missing."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_pipeline, get_registry, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.db.models import StageRun, Utterance
from amm.ml.diarize import ClusterConfig, cluster_lines
from amm.pipeline import default_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import claim_next_job
from amm.pipeline.runner import JobRunner
from amm.services import movies as svc

P07 = ("asr", "diarization", "translate", "transcript_qc")


@pytest.fixture
def bars(clips: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "src" / "Bars.2026.mkv"
    dst.parent.mkdir(parents=True)
    shutil.copy2(clips / "bars.mkv", dst)
    dst.chmod(0o444)
    return dst


@pytest.fixture
def client(
    sf: sessionmaker[Session], pipe_settings: Settings, fast_pconfig: PipelineConfig
) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    app.dependency_overrides[get_pipeline] = lambda: fast_pconfig
    app.dependency_overrides[get_registry] = lambda: default_registry().subset(P07)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.mark.db
def test_p07_pipeline_on_the_bars_clip(
    bars: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    client: TestClient,
) -> None:
    reg = default_registry().subset(P07)
    assert {"shots", "scenes", "audio_segmentation"} <= set(reg.names)
    with sf.begin() as s:
        sub = svc.submit_movie(s, pipe_settings, reg, fast_pconfig, source_path=str(bars),
                               profile="standard")  # fmt: skip
        mid, jid = sub.movie.id, sub.job.id
    assert claim_next_job(sf, "test-host:7") == jid
    assert JobRunner(sf, pipe_settings, reg, fast_pconfig, "test-host:7").run_job(jid) == "done"

    with sf() as s:
        outs = {
            r.stage: dict(r.outputs)
            for r in s.scalars(select(StageRun).where(StageRun.job_id == jid))
        }
        rows = list(
            s.scalars(select(Utterance).where(Utterance.movie_id == mid).order_by(Utterance.idx))
        )

    asr = outs["asr"]
    assert asr["backend"] == "subtitles" and asr["film_language"] == "en"
    assert [(r.start_s, r.end_s, r.text_original) for r in rows] == [
        (0.5, 2.0, "Colour bars, take one."),
        (2.5, 4.5, "Beep every second."),
    ]
    assert all(r.source == "subtitle" and r.kind == "dialogue" for r in rows)
    assert [r.idx for r in rows] == [0, 1]
    # English lines are their own translation; every row says where it came from
    assert all(r.text_en == r.text_original and r.language == "en" for r in rows)
    assert all(r.speaker_cluster and r.speaker_cluster.startswith("S") for r in rows)
    assert rows[0].data["diarization"]["backend"] == "mfcc"
    assert outs["diarization"]["scene_features"] == {"transcript": "speech/scene_features.parquet"}
    assert outs["translate"]["provider"] in ("passthrough", "none")

    # the transcript *is* the subtitle track here, so QC has nothing independent to compare
    qc = outs["transcript_qc"]
    assert qc["tracks"] == [] and "ASR fallback" in qc["note"]

    # API: time window, pagination, search, speakers
    r = client.get(f"/api/movies/{mid}/transcript")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 2 and body["film_language"] == "en" and body["next_cursor"] is None
    assert body["speakers"] and body["speakers"][0]["id"] == "S1"
    assert body["subtitle_check"] == [] and body["asr_backend"] == "subtitles"
    first = client.get(f"/api/movies/{mid}/transcript", params={"limit": 1}).json()
    assert first["count"] == 1 and first["next_cursor"] == 1 and first["next_from_s"] == 2.5
    rest = client.get(f"/api/movies/{mid}/transcript",
                      params={"limit": 1, "cursor": first["next_cursor"]}).json()  # fmt: skip
    assert [u["text_original"] for u in rest["items"]] == ["Beep every second."]
    win = client.get(f"/api/movies/{mid}/transcript", params={"from": 2.2, "to": 9}).json()
    assert [u["idx"] for u in win["items"]] == [1]
    hit = client.get(f"/api/movies/{mid}/transcript", params={"q": "COLOUR"}).json()
    assert hit["count"] == 1 and "text_original" in hit["items"][0]["match"]
    assert (
        client.get(f"/api/movies/{mid}/transcript", params={"kind": "lyrics"}).json()["count"] == 0
    )
    assert (
        client.get(f"/api/movies/{mid}/transcript", params={"from": 5, "to": 1}).status_code == 422
    )
    assert client.get("/api/movies/99999/transcript").status_code == 404
    etag = r.headers["etag"]
    assert (
        client.get(f"/api/movies/{mid}/transcript", headers={"If-None-Match": etag}).status_code
        == 304
    )

    # the timeline's utterance segments group by speaker (the speaker lanes)
    seg = client.get(f"/api/movies/{mid}/segments", params={"kinds": "utterance"}).json()
    items = seg["kinds"]["utterance"]["items"]
    assert [i["label"] for i in items] == ["Colour bars, take one.", "Beep every second."]
    assert all(i["group"] == i["data"]["speaker_cluster"] for i in items)

    # resumable: a rerun of diarization replaces (not duplicates) the utterance rows
    from amm.db.models import Movie
    from amm.services.movies import rerun_stage

    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        job = rerun_stage(s, reg, movie, "diarization")
        jid2 = job.id
    assert claim_next_job(sf, "test-host:7") == jid2
    assert JobRunner(sf, pipe_settings, reg, fast_pconfig, "test-host:7").run_job(jid2) == "done"
    with sf() as s:
        assert len(list(s.scalars(select(Utterance).where(Utterance.movie_id == mid)))) == 2


def test_cluster_lines_groups_voices_and_assigns_short_lines() -> None:
    rng = np.random.default_rng(0)
    a, b, c = (rng.normal(size=16) for _ in range(3))
    emb = np.stack([a + rng.normal(scale=0.1, size=16) for _ in range(5)]
                   + [b + rng.normal(scale=0.1, size=16) for _ in range(4)]
                   + [c + rng.normal(scale=0.1, size=16)]  # a one-line 1.5 s "speaker"
                   + [a + rng.normal(scale=0.3, size=16)])  # a short line by A  # fmt: skip
    dur = np.array([2.0] * 9 + [1.5, 0.6])
    cfg = ClusterConfig(threshold=0.5, line_min_s=1.2, max_embed_s=10.0, min_speaker_s=2.0,
                        max_speakers=None, window_s=1.5, hop_s=0.5, split_check_s=4.0,
                        split_min_s=2.0, split_margin=0.15)  # fmt: skip
    labels, cents, own, margin = cluster_lines(emb, dur, cfg)
    assert len(set(labels[:5])) == 1 and len(set(labels[5:9])) == 1 and labels[0] != labels[5]
    assert len(cents) == 2  # the 1.5 s cluster was folded into its nearest voice
    assert labels[10] == labels[0]  # the short line joined A
    assert np.all(margin >= 0) and own[0] > 0.8
    capped = cluster_lines(emb, dur, ClusterConfig(**{**cfg.__dict__, "max_speakers": 1}))
    assert len(set(capped[0])) == 1


# --------------------------------------------------------------------------------------------
# real models (skipped when not available)
# --------------------------------------------------------------------------------------------
def _hf_cached(repo: str) -> bool:
    try:
        from huggingface_hub import scan_cache_dir

        return any(r.repo_id == repo for r in scan_cache_dir().repos)
    except Exception:
        return False


def _say_voices(*names: str) -> bool:
    if not shutil.which("say"):
        return False
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    return all(any(line.startswith(n + " ") for line in out.splitlines()) for n in names)


@pytest.mark.skipif(
    not (_hf_cached("mlx-community/whisper-large-v3-turbo") and _say_voices("Samantha", "Daniel")
         and _hf_cached("pyannote/wespeaker-voxceleb-resnet34-LM")),
    reason="needs mlx whisper turbo + WeSpeaker weights and macOS say voices",
)  # fmt: skip
def test_whisper_wespeaker_on_two_voices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two macOS voices alternate; Whisper must get the words with sub-300 ms line starts and
    WeSpeaker must tell the voices apart."""
    import soundfile as sf_

    from amm.ml.asr import DecodeOptions, MlxWhisper
    from amm.ml.diarize import line_diarize
    from amm.ml.vad import detect

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    script = [("Samantha", "The ship leaves at dawn, so pack your things tonight."),
              ("Daniel", "I am not going anywhere until the captain tells me why."),
              ("Samantha", "She already told you twice, and you were not listening."),
              ("Daniel", "Then she can tell me a third time, face to face.")]  # fmt: skip
    sr, parts, truth, t = 16000, [], [], 1.0
    parts.append(np.zeros(sr, np.float32))
    for i, (voice, text) in enumerate(script):
        aiff = tmp_path / f"{i}.wav"
        fmt = ["--file-format=WAVE", "--data-format=LEF32@16000"]
        subprocess.run(["say", "-v", voice, "-o", str(aiff), *fmt, text], check=True)
        x, _ = sf_.read(aiff, dtype="float32")
        truth.append((t, voice))
        parts += [x, np.zeros(sr, np.float32)]
        t += len(x) / sr + 1.0
    wav = tmp_path / "dialogue.wav"
    sf_.write(wav, np.concatenate(parts), sr)

    speech = detect(wav, "silero", threshold=0.5, min_speech_s=0.25, min_silence_s=0.3, pad_s=0.2)
    model = MlxWhisper("mlx-community/whisper-large-v3-turbo")
    try:
        # Like the asr stage: Whisper hears audio from where the VAD found speech. Given leading
        # silence it may stretch the first segment back to 0 s.
        lead = max(0.0, speech[0][0])
        audio = np.concatenate(parts)[round(lead * sr) :]
        segs = model.transcribe(audio, language="en", task="transcribe", opts=DecodeOptions())
    finally:
        model.close()
    text = " ".join(s.text for s in segs).lower()
    assert "captain" in text and "dawn" in text
    starts = [lead + s.start for s in segs if s.text.strip()]
    for t0, _ in truth:  # every scripted line has a segment starting within 300 ms (+ say lead-in)
        assert min(abs(s - t0) for s in starts) < 0.45, (t0, starts)

    lines = [(a, b) for a, b in speech]
    cfg = ClusterConfig(threshold=0.8, line_min_s=1.2, max_embed_s=10.0, min_speaker_s=2.0,
                        max_speakers=None, window_s=1.5, hop_s=0.5, split_check_s=99.0,
                        split_min_s=2.0, split_margin=0.15)  # fmt: skip
    res = line_diarize(wav, lines, cfg, "wespeaker", "cpu")
    by_voice: dict[str, set[str]] = {}
    for turn in res.turns:
        voice = min(truth, key=lambda tv: abs(tv[0] - turn.start))[1]
        by_voice.setdefault(voice, set()).add(turn.speaker)
    assert res.info["speakers"] == 2
    assert by_voice["Samantha"].isdisjoint(by_voice["Daniel"])
    json.dumps(res.info)  # serialisable for stage outputs


class FakeWhisper:
    """Stands in for Whisper: one English segment per chunk, and counts its calls."""

    name = "fake:whisper"
    calls: ClassVar[dict[str, int]] = {"detect": 0, "transcribe": 0}

    def detect_language(self, audio: np.ndarray) -> dict[str, float]:
        FakeWhisper.calls["detect"] += 1
        return {"en": 0.9, "ta": 0.1}

    loop_over_s: ClassVar[float] = 1e9  # audio longer than this "loops" (as Whisper can)

    def transcribe(self, audio: np.ndarray, *, language: str, task: str, opts: Any) -> list[Any]:
        from amm.ml.asr import RawSegment, RawWord

        FakeWhisper.calls["transcribe"] += 1
        d = len(audio) / 16000
        if d > FakeWhisper.loop_over_s:
            w = [RawWord(0.1, d - 0.1, " loop", 0.5)]
            return [RawSegment(0.1, d - 0.1, " loop loop loop", -0.2, 0.01, 9.0, 0.4, w)]
        words = [RawWord(0.1, d / 2, " beep", 0.9), RawWord(d / 2, d - 0.1, " again", 0.9)]
        return [RawSegment(0.1, d - 0.1, " beep again", -0.2, 0.01, 1.0, 0.0, words)]

    def close(self) -> None:
        pass


@pytest.mark.db
def test_asr_guard_change_reuses_the_saved_decode(
    bars: Path,
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    fast_pconfig: PipelineConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A guard-only change (new taxonomy hash, same decode inputs) re-runs `asr` without calling
    Whisper again; a forced rerun decodes fresh."""
    from amm.db.models import Movie
    from amm.pipeline.profiles import deep_merge
    from amm.pipeline.queue import create_job
    from amm.services.movies import rerun_stage
    from amm.stages import asr as asr_stage

    monkeypatch.setattr(asr_stage, "load_asr", lambda *a, **k: FakeWhisper())
    pc = copy.deepcopy(fast_pconfig)
    stages = dict(pc.data.stages)
    stages["asr"] = deep_merge(
        stages["asr"], {"backend": "mlx", "vad": "energy", "retry_piece_s": 1.2}
    )
    pc.data.stages = stages
    reg = default_registry().subset(("asr",))
    FakeWhisper.calls = {"detect": 0, "transcribe": 0}

    def run(jid: int) -> dict[str, Any]:
        assert claim_next_job(sf, "test-host:7") == jid
        assert JobRunner(sf, pipe_settings, reg, pc, "test-host:7").run_job(jid) == "done"
        with sf() as s:
            row = s.scalars(
                select(StageRun).where(StageRun.job_id == jid, StageRun.stage == "asr")
            ).one()
            return {"status": row.status, **dict(row.outputs or {})}

    with sf.begin() as s:
        sub = svc.submit_movie(s, pipe_settings, reg, pc, source_path=str(bars), profile="standard")
        mid, jid = sub.movie.id, sub.job.id
    first = run(jid)
    n = FakeWhisper.calls["transcribe"]
    assert first["backend"] == "fake:whisper" and n > 0 and first["lines"] > 0

    # a guard threshold moves: the taxonomy hash changes, so `asr` is stale and runs again
    # (not forced), but its decode inputs are the same: no Whisper call, the same lines
    monkeypatch.setattr(asr_stage, "speech_taxonomy_hash", lambda: "guards-changed")
    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        jid2 = create_job(s, movie, kind="analyze", stages=reg.plan(["asr"]), force=[]).id
    FakeWhisper.calls = {"detect": 0, "transcribe": 0}
    second = run(jid2)
    assert second["status"] == "done"
    assert FakeWhisper.calls == {"detect": 0, "transcribe": 0}
    assert second["lines"] == first["lines"]

    # `amm rerun` forces: a fresh language ID and decode
    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        jid3 = rerun_stage(s, reg, movie, "asr").id
    FakeWhisper.calls = {"detect": 0, "transcribe": 0}
    run(jid3)
    assert FakeWhisper.calls["transcribe"] == n and FakeWhisper.calls["detect"] > 0

    # a chunk that loops at every temperature is decoded again piece by piece, on a cached
    # decode too: the repair pass needs no full re-decode
    FakeWhisper.loop_over_s = 0.0  # everything "loops"… except the VAD pieces below
    raw = pipe_settings.amm_data_dir / str(mid) / "speech" / "asr_raw.jsonl"
    recs = [json.loads(x) for x in raw.read_text("utf-8").splitlines()]
    for r in recs:
        for sg in r["segments"]:
            sg["compression_ratio"] = 9.0
    raw.write_text("".join(json.dumps(r) + "\n" for r in recs), "utf-8")
    FakeWhisper.loop_over_s = 1e9
    monkeypatch.setattr(asr_stage, "speech_taxonomy_hash", lambda: "guards-changed-again")
    with sf.begin() as s:
        movie = s.get(Movie, mid)
        assert movie is not None
        jid4 = create_job(s, movie, kind="analyze", stages=reg.plan(["asr"]), force=[]).id
    FakeWhisper.calls = {"detect": 0, "transcribe": 0}
    fourth = run(jid4)
    assert FakeWhisper.calls["detect"] == 0 and FakeWhisper.calls["transcribe"] > 0
    recs = [json.loads(x) for x in raw.read_text("utf-8").splitlines()]
    assert all(r.get("split_v") == asr_stage.SPLIT_V and "looped" in r for r in recs)
    assert fourth["loop_retries"] == len(recs) > 0
    assert fourth["lines"] > 0
