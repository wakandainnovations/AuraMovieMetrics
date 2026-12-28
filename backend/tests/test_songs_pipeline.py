"""P15 song stages end to end on a synthetic 300 s film, replaying **recorded** Claude answers
(`tests/fixtures/llm/p15/`). No live API calls, no ML models (librosa descriptors, chroma
embeddings, no pose).

The film:
* 0-40 s talk; **"Heartbeat"** 40-130 s, a hooky song: an 8 s chorus melody that comes back
  five times, sung (vocals stem) with a repeated lyric line, engagement rising under it;
* 130-170 s talk; a **weak song** 170-230 s: a drone with a wandering, never-repeating vocal
  line and lyrics that never come back, engagement falling under it (a speed-breaker);
* 230-300 s talk over instrumental score at 240-280 s that the singing classifier mistakes for
  singing: the vocals stem is empty there, so it must not become a song.

To re-record after changing the prompt or the evidence (a few cents, needs a key):
`AMM_LLM_RECORD=1 uv run pytest tests/test_songs_pipeline.py`, then commit the fixtures.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf_audio
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Credit, Movie, Person, Scene, Shot, Song, Utterance
from amm.pipeline import default_registry
from amm.pipeline.profiles import load_pipeline_config
from amm.pipeline.stage import MovieInfo, StageContext
from amm.services.series import write_series

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures" / "llm" / "p15"
RECORD = os.environ.get("AMM_LLM_RECORD") == "1"
DURATION = 300.0
SR = 22050
HIT = (40.0, 130.0)
WEAK = (170.0, 230.0)
SCORE = (240.0, 280.0)
SPEECH = [(0.0, 40.0), (130.0, 170.0), (230.0, 300.0)]
CHORUS = ["oh my heart beats for you", "heartbeat heartbeat dance tonight"]
VERSES = [
    "walking down the river road",
    "lights are shining on the town",
    "every window glowing gold",
    "nobody can bring us down",
]
WEAK_LINES = [
    "the clerk has filed the morning forms",
    "a ledger sits beside the door",
    "the rain is grey on Tuesday",
    "accounts are due before the noon",
    "the office hums with quiet fans",
    "a pencil rolls across the desk",
    "the meeting moved to half past three",
    "we wait for someone to decide",
]


# --------------------------------------------------------------------------------------------
# the film
# --------------------------------------------------------------------------------------------
def _tone(freqs: Sequence[float], dur: float) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    return np.asarray(sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs))


def _audio() -> dict[str, np.ndarray]:
    n = int(DURATION * SR)
    mix, voc, dia, mus = (np.zeros(n, np.float32) for _ in range(4))
    rng = np.random.default_rng(7)

    def put(arr: np.ndarray, t0: float, x: np.ndarray) -> None:
        i = int(t0 * SR)
        arr[i : i + x.size] += x[: arr.size - i].astype(np.float32)

    # speech: noise bursts shaped like syllables, in both voice stems (as P06 separates speech)
    for a, b in SPEECH:
        t = a
        while t < b - 1:
            x = rng.normal(0, 0.15, int(0.25 * SR)) * np.hanning(int(0.25 * SR))
            for arr in (mix, voc, dia):
                put(arr, t, x)
            t += 0.4
    # the hit: verse (C) 8 s / chorus (A, a fixed 4-note tune) 8 s, five choruses
    verse_tune, chorus_tune = [330, 294, 262, 294], [440, 554, 659, 554]
    t = HIT[0]
    for k in range(5):
        for chord, tune, amp in (
            ([262, 330, 392], verse_tune, 0.25),
            ([220, 277, 330], chorus_tune, 0.4),
        ):
            if k == 4 and tune is verse_tune:
                continue  # the last chorus comes straight after the fourth
            bed = amp * 0.6 * _tone(chord, 8.0)
            mel = np.concatenate([_tone([f], 2.0) for f in tune])
            beat = np.zeros_like(bed)
            for j in range(16):  # a kick on every half second
                i = int(j * 0.5 * SR)
                beat[i : i + 800] += 0.5 * np.exp(-np.arange(800) / 120)
            put(mus, t, bed + beat)
            put(voc, t, 0.4 * mel)
            put(mix, t, bed + beat + amp * 0.5 * mel)
            t += 8.0
    # the weak song: a drone with a random, never-repeating vocal line
    bed = 0.15 * _tone([110, 165], WEAK[1] - WEAK[0])
    notes = rng.integers(48, 80, int((WEAK[1] - WEAK[0]) / 1.5))
    mel = np.concatenate([_tone([440 * 2 ** ((m - 69) / 12)], 1.5) for m in notes])
    put(mus, WEAK[0], bed)
    put(voc, WEAK[0], 0.2 * mel)
    put(mix, WEAK[0], bed + 0.2 * mel)
    # score: a lead melody line (no voice)
    lead = np.concatenate([_tone([392, 523], 2.0), _tone([440, 587], 2.0)] * 10)
    put(mus, SCORE[0], 0.3 * lead)
    put(mix, SCORE[0], 0.3 * lead)
    return {"mix": mix, "vocals": voc, "dialogue": dia, "music": mus}


def _class_series() -> tuple[np.ndarray, dict[str, np.ndarray]]:
    t = np.arange(0, DURATION, 0.1)
    cols = {
        k: np.full(t.size, 0.02)
        for k in ("speech", "speech_over_music", "singing", "music", "effects", "silence")
    }
    for a, b in SPEECH:
        cols["speech"][(t >= a) & (t < b)] = 0.9
    for a, b in (HIT, WEAK, SCORE):  # the classifier hears "singing" in the score too
        sel = (t >= a) & (t < b)
        cols["singing"][sel], cols["speech"][sel], cols["music"][sel] = 0.8, 0.02, 0.15
    return t, cols


def _engagement() -> tuple[np.ndarray, dict[str, np.ndarray]]:
    t = np.arange(0, DURATION, 1.0)
    eng = np.full(t.size, 60.0)
    eng[(t >= HIT[0]) & (t < HIT[1])] = 78.0
    eng[(t >= 130) & (t < 170)] = 70.0
    eng[(t >= WEAK[0]) & (t < WEAK[1])] = 38.0
    risk = np.where((t >= WEAK[0]) & (t < WEAK[1]), 0.75, 0.15)
    return t, {"engagement": eng, "risk": risk}


def make_film(sf: sessionmaker[Session], st: Settings) -> int:
    with sf.begin() as s:
        m = Movie(
            title="Song Test (synthetic)",
            source_path="/nonexistent/songs.mkv",
            duration_s=DURATION,
            fps=24,
            year=2024,
            languages=["en"],
        )
        s.add(m)
        s.flush()
        mid = m.id
        for i in range(60):  # a cut every 5 s
            s.add(
                Shot(
                    movie_id=mid,
                    idx=i,
                    start_s=5.0 * i,
                    end_s=5.0 * (i + 1),
                    aesthetic_score=5.6 if HIT[0] <= 5 * i < HIT[1] else 4.3,
                    cinematography={
                        "color": {
                            "colourfulness": 0.5,
                            "saturation": 0.5,
                            "palette": [{"hex": "#c03030", "share": 1.0}],
                        }
                    },
                    clip_tags={
                        "single": {
                            "location": {
                                "tag": ["palace", "street", "beach"][i % 3]
                                if HIT[0] <= 5 * i < HIT[1]
                                else "office"
                            },
                            "crowd": {"tag": "crowd" if HIT[0] <= 5 * i < HIT[1] else "none"},
                        }
                    },
                )
            )
        for k, (a, b) in enumerate([(0, 40), HIT, (130, 170), WEAK, (230, 300)]):
            s.add(Scene(movie_id=mid, idx=k, start_s=a, end_s=b, source="auto"))
        lines: list[tuple[float, str]] = []
        t = HIT[0] + 1
        for k in range(5):
            if k < 4:
                lines += [(t, VERSES[k]), (t + 4, VERSES[(k + 1) % 4])]
                t += 8
            lines += [(t, CHORUS[0]), (t + 4, CHORUS[1])]
            t += 8
        lines += [(WEAK[0] + 2 + 7 * i, x) for i, x in enumerate(WEAK_LINES)]
        for i, (a, text) in enumerate(lines):
            s.add(
                Utterance(
                    movie_id=mid,
                    idx=i,
                    start_s=a,
                    end_s=a + 3.0,
                    kind="lyrics",
                    text_original=text,
                    text_en=text,
                    language="en",
                    words=[],
                )
            )
        people = {}
        for name in ("Singer S", "Writer W", "Composer C"):
            p = Person(name=name)
            s.add(p)
            s.flush()
            people[name] = p.id
        for role, name, song in (
            ("singer", "Singer S", "Heartbeat"),
            ("lyricist", "Writer W", "Heartbeat"),
            ("music_director", "Composer C", None),
        ):
            s.add(
                Credit(
                    movie_id=mid,
                    person_id=people[name],
                    role=role,
                    source="tmdb",
                    status="auto",
                    sources=["tmdb"],
                    data={"song": song} if song else {},
                )
            )

    base = movie_dir(st.amm_data_dir, mid)
    (base / "audio" / "stems").mkdir(parents=True, exist_ok=True)
    au = _audio()
    sf_audio.write(base / "audio" / "mix.wav", np.stack([au["mix"]] * 2, 1), SR)
    for stem in ("vocals", "dialogue", "music"):
        sf_audio.write(base / "audio" / "stems" / f"{stem}.flac", au[stem], SR)
    with sf.begin() as s:
        write_series(s, base, mid, "audio.class", *_class_series(), 10.0)
        write_series(s, base, mid, "audience.engagement", *_engagement(), 1.0)
    return mid


UPSTREAM: dict[str, dict[str, Any]] = {
    "audio": {"stereo_44k": "audio/mix.wav"},
    "audio_separation": {
        "stems": {k: f"audio/stems/{k}.flac" for k in ("vocals", "dialogue", "music")}
    },
    "audio_segmentation": {"has_audio": True, "song_regions": []},
}


def _ctx(
    sf: sessionmaker[Session], st: Settings, mid: int, stage: str, **override: Any
) -> StageContext:
    reg = default_registry()
    raw = load_pipeline_config().raw_stage_config(stage, "standard") | override
    if stage == "song_lyrics":
        raw |= {"provider": "fixture", "fixtures": str(FIX)}
    cfg = reg.get(stage).config_model.model_validate(raw)
    info = MovieInfo(
        mid,
        "Song Test (synthetic)",
        Path("/nonexistent/songs.mkv"),
        None,
        DURATION,
        ("en",),
        "standard",
    )
    return StageContext(
        info, movie_dir(st.amm_data_dir, mid), cfg, UPSTREAM, stage, "test", _sessions=sf
    )


def _run(stage: str, ctx: StageContext) -> dict[str, Any]:
    return default_registry().get(stage)().run(ctx)


@pytest.fixture
def recording(monkeypatch: pytest.MonkeyPatch) -> None:
    """With AMM_LLM_RECORD=1: song_lyrics talks to Claude and saves fixtures; else replay."""
    if not RECORD:
        return
    from amm.llm.provider import RecordingProvider, get_provider
    from amm.stages import _llm

    def make(cfg: Any, purpose: str) -> Any:
        return RecordingProvider(get_provider("claude", get_settings(), purpose=purpose), FIX)

    monkeypatch.setattr(_llm, "make_provider", make)


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# --------------------------------------------------------------------------------------------
def test_with_approximate_stems_only_sung_words_make_a_song(
    sf: sessionmaker[Session], pipe_settings: Settings
) -> None:
    """The fast split leaves score in the vocals stem: singing without words is not a song."""
    mid = make_film(sf, pipe_settings)
    ctx = _ctx(sf, pipe_settings, mid, "songs_detect")
    ctx.upstream = UPSTREAM | {
        "audio_separation": UPSTREAM["audio_separation"] | {"approximate": True}
    }
    assert _run("songs_detect", ctx)["count"] >= 1  # the lyric lines carry it
    with sf.begin() as s:
        for u in s.scalars(select(Utterance).where(Utterance.movie_id == mid)):
            u.kind = "dialogue"
    assert _run("songs_detect", ctx)["count"] == 0


def test_song_stages_end_to_end(
    sf: sessionmaker[Session], pipe_settings: Settings, recording: None, client: TestClient
) -> None:
    st = pipe_settings
    mid = make_film(sf, st)
    base = movie_dir(st.amm_data_dir, mid)

    # 1. detection: two songs on their true boundaries; the score is not a song
    out = _run("songs_detect", _ctx(sf, st, mid, "songs_detect"))
    assert out["count"] == 2 and out["metrics"]["full"] == 2
    with sf() as s:
        rows = list(s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.idx)))
    assert [r.idx for r in rows] == [0, 1]
    for r, (a, b) in zip(rows, (HIT, WEAK), strict=True):
        assert abs(r.start_s - a) <= 3 and abs(r.end_s - b) <= 3, (r.start_s, r.end_s)
        assert r.composer == "Composer C" and r.sources["composer"] == "credits"
    det = json.loads((base / "songs/detect.json").read_text())
    # the score never seeds a song: the vocals stem is silent under it
    assert not any(a < SCORE[1] and b > SCORE[0] for a, b in det["seeds"]), det["seeds"]
    assert det["vocal_stem"] is True
    assert det["credits"]["songs"]["Heartbeat"]["singers"] == ["Singer S"]

    # 2. audio (librosa + chroma embeddings: no models)
    out = _run("song_audio", _ctx(sf, st, mid, "song_audio", backend="librosa", embedder="chroma"))
    assert out["backend"] == "librosa"
    with sf() as s:
        hit, weak = (s.get(Song, r.id) for r in rows)
        assert hit is not None and weak is not None
        ha, wa = hit.audio_features, weak.audio_features
    assert ha["hook"] and ha["hook"]["repetitions"] >= 3
    assert "chorus" in [x["label"] for x in ha["structure"]]
    assert ha["rationale"] and ha["tempo_bpm"]
    assert (wa.get("hook") or {}).get("repetitions", 0) < ha["hook"]["repetitions"]
    assert (base / "songs/embeddings.npz").is_file()

    # 3. lyrics (recorded LLM answers)
    out = _run("song_lyrics", _ctx(sf, st, mid, "song_lyrics", transcribe_missing=False))
    with sf() as s:
        hit, weak = (s.get(Song, r.id) for r in rows)
        assert hit is not None and weak is not None
        hl, wl = hit.lyrics, weak.lyrics
        assert hit.title == "Heartbeat" and hit.sources["title"] == "llm"
        assert hit.singers == ["Singer S"] and hit.lyricist == "Writer W"
        assert weak.title is None  # the one credited title went to the song it matches
    assert len(hl["lines"]) == 18 and hl["lyric_hook"]["repetitions"] >= 4
    assert hl["repetition"] > wl["repetition"]
    assert hl["analysis"]["chantability"]["score"] > wl["analysis"]["chantability"]["score"]

    # 4. video (shots + tags; no pose)
    _run("song_video", _ctx(sf, st, mid, "song_video", pose="none"))
    with sf() as s:
        hv = s.get(Song, rows[0].id).video_features  # type: ignore[union-attr]
    assert hv["shots"] == 18 and hv["location_diversity"] > 0.6 and hv["big_set_share"] > 0.3

    # 5. scores
    _run("song_scores", _ctx(sf, st, mid, "song_scores"))
    with sf() as s:
        hit, weak = (s.get(Song, r.id) for r in rows)
        assert hit is not None and weak is not None
        hs, ws, wp = hit.scores, weak.scores, weak.placement
    assert hs["overall"]["value"] - ws["overall"]["value"] >= 15, (hs["overall"], ws["overall"])
    assert hs["audio"]["value"] > ws["audio"]["value"]
    assert hs["lyrics"]["value"] > ws["lyrics"]["value"]
    assert hs["virality"]["value"] > ws["virality"]["value"]
    assert wp["speed_breaker_risk"] > 0.5 > hit.placement["speed_breaker_risk"]
    assert any(x["criterion"] == "speed_breaker" for x in ws["what_to_fix"])
    assert hs["why_it_works"] and hs["overall"]["rationale"]
    ranked = json.loads((base / "songs/scores.json").read_text())["songs"]
    assert [x["idx"] for x in ranked] == [0, 1]

    # 6. API
    resp = client.get(f"/api/movies/{mid}/songs")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert [x["title"] for x in items] == ["Heartbeat", None]
    first = items[0]
    assert set(first["scores"]) == {"overall", "audio", "lyrics", "video", "placement", "virality"}
    assert first["hook"]["occurrences_s"] and first["structure"]
    assert [a["axis"] for a in first["radar"]][:3] == ["energy", "danceability", "valence"]
    assert "lines" not in first and first["lyric_lines"] == 18
    resp = client.get(f"/api/movies/{mid}/songs/0")
    d = resp.json()
    assert resp.status_code == 200 and d["lines"][0]["text"]
    assert d["score_detail"]["audio"]["criteria"]
    assert client.get(f"/api/movies/{mid}/songs/9").status_code == 404
    ly = client.get(f"/api/movies/{mid}/songs/lyrics").json()
    assert [len(x["lines"]) > 0 for x in ly["songs"]] == [True, True]
    seg = client.get(f"/api/movies/{mid}/segments", params={"kinds": "song"}).json()
    songs = seg["kinds"]["song"]["items"]
    assert [x["label"] for x in songs] == ["Heartbeat", "Song 2"]
    assert songs[0]["data"]["overall"] == hs["overall"]["value"]
