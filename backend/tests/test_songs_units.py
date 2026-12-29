"""P15 songs: unit tests for detection, audio structure / hook, lyrics measures, video features
and scoring. Pure functions on synthetic inputs; no DB, no models, no network."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest

from amm.services import song_audio as sa
from amm.services import song_lyrics as sl
from amm.services import song_scores as ss
from amm.services import song_video as sv
from amm.services import songs_detect as sd
from amm.stages.song_scores import combined_hook
from amm.taxonomy.songs import load_songs


# --------------------------------------------------------------------------------------------
# detection
# --------------------------------------------------------------------------------------------
def _ev(
    n: int, sung: list[tuple[int, int]], music: Sequence[tuple[int, int]] = (), **kw: Any
) -> sd.Evidence:
    singing = np.zeros(n)
    mus = np.zeros(n)
    for a, b in sung:
        singing[a:b] = 0.9
        mus[a:b] = 0.1
    for a, b in music:
        mus[a:b] = np.maximum(mus[a:b], 0.9)
    speech = kw.pop("speech", np.zeros(n))
    vocal = kw.pop("vocal", None)
    return sd.Evidence(singing, mus, speech, np.zeros(n), np.zeros(n), vocal)


def test_seeds_merge_over_an_instrumental_break() -> None:
    ev = _ev(400, [(100, 160), (180, 250)], music=[(160, 180)])
    out = sd.detect(ev, sd.DetectConfig())
    assert len(out) == 1
    c = out[0]
    assert c.kind == "song" and c.interruptions[0]["kind"] == "instrumental"
    assert 95 <= c.start_s <= 101 and 249 <= c.end_s <= 256


def test_dialogue_interruption_joins_only_when_both_sides_sound_alike() -> None:
    n = 500
    speech = np.zeros(n)
    speech[160:200] = 0.95
    ev = _ev(n, [(100, 160), (200, 280)], speech=speech)
    cfg = sd.DetectConfig()
    same = sd.detect(ev, cfg, same_song=lambda left, right: 0.95)
    assert len(same) == 1 and same[0].interruptions[0]["kind"] == "dialogue"
    assert "same song" in same[0].interruptions[0]["why"]
    different = sd.detect(ev, cfg, same_song=lambda left, right: 0.4)
    assert len(different) == 2


def test_vocal_stem_check_drops_instrumental_score() -> None:
    n = 300
    vocal = np.zeros(n)
    vocal[40:100] = 1.0  # a real song; 150-220 is score the singing classifier mistook
    ev = _ev(n, [(40, 100), (150, 220)], vocal=vocal)
    dropped: list[dict[str, Any]] = []
    out = sd.detect(ev, sd.DetectConfig(), dropped=dropped)
    assert len(out) == 1 and abs(out[0].start_s - 40) <= 2
    assert out[0].evidence["vocal_stem_s"] >= 55
    # the 150-220 seed never seeds (no vocals in it), so nothing is left to drop there
    assert all("150" not in d["span"] for d in dropped)
    # without the seed gate the candidate is built, then dropped with a reason
    out2 = sd.detect(ev, sd.DetectConfig(seed_vocal_share=0.0), dropped=dropped)
    assert len(out2) == 1 and any("instrumental score" in d["reason"] for d in dropped)


def test_vocal_presence_needs_margin_over_dialogue() -> None:
    v = np.array([-20.0, -20.0, -20.0, -60.0])
    d = np.array([-20.0, -40.0, -120.0, -120.0])  # speech: both stems alike
    assert sd.vocal_presence(v, d, -48.0, 6.0).tolist() == [0.0, 1.0, 1.0, 0.0]


def test_outro_stops_at_scene_boundary_and_music_change() -> None:
    ev = _ev(400, [(100, 200)], music=[(200, 260), (60, 100)])
    free = sd.detect(ev, sd.DetectConfig())[0]
    assert free.end_s >= 225  # music after the song: the outro extends over it
    scene = sd.detect(ev, sd.DetectConfig(), scene_bounds=[204.0])[0]
    assert scene.end_s == pytest.approx(204.0)

    def change(edge: float, direction: int, window: float) -> float | None:
        return 90.0 if direction < 0 else 212.0

    mc = sd.detect(ev, sd.DetectConfig(), music_change=change)[0]
    assert mc.start_s == pytest.approx(90.0) and mc.end_s == pytest.approx(212.0)
    assert mc.extended["intro_stop_s"] == 90.0


def test_music_novelty_finds_a_section_change() -> None:
    rng = np.random.default_rng(0)
    a = rng.normal(0, 0.1, (20, 1)) + np.r_[np.ones(10), np.zeros(10)][:, None]
    b = rng.normal(0, 0.1, (20, 1)) + np.r_[np.zeros(10), np.ones(10)][:, None]
    feats = np.hstack([np.repeat(a, 80, axis=1), np.repeat(b, 80, axis=1)])
    feats += rng.normal(0, 0.05, feats.shape)
    nov = sd.music_novelty(feats, 0.25, 4.0)
    t = np.arange(nov.size) * 0.25
    assert abs(t[int(np.argmax(nov))] - 20.0) <= 1.0
    assert sd.nearest_change(t, nov, 25.0, -1, 0.5, 1.0) == pytest.approx(20.0, abs=1.0)
    assert sd.nearest_change(t, nov, 25.0, +1, 0.5, 1.0) is None


def test_bit_song_and_short_drop() -> None:
    ev = _ev(300, [(50, 95)])
    out = sd.detect(ev, sd.DetectConfig(intro_max_s=0, outro_max_s=0))
    assert out[0].kind == "bit"
    dropped: list[dict[str, Any]] = []
    assert sd.detect(_ev(300, [(50, 65)]), sd.DetectConfig(), dropped=dropped) == []
    assert "shorter" in dropped[0]["reason"]


def test_credit_hints_and_presentation() -> None:
    rows = [
        {"role": "music_director", "name": "Composer C"},
        {"role": "singer", "name": "Singer S", "song": "Title T"},
        {"role": "lyricist", "name": "Writer W", "song": "Title T"},
        {"role": "singer", "name": "Singer Q"},
    ]
    h = sd.credit_hints(rows)
    assert h["composers"] == ["Composer C"]
    assert h["songs"]["Title T"] == {"singers": ["Singer S"], "lyricists": ["Writer W"]}
    assert h["singers"] == ["Singer S", "Singer Q"]

    class C:
        dance_share, face_share = 0.35, 0.4

    assert sd.presentation_guess(0.7, 0.9, C)[0] == "performance"
    assert sd.presentation_guess(0.0, 0.1, C)[0] == "background"


# --------------------------------------------------------------------------------------------
# audio: structure + hook on a synthetic song
# --------------------------------------------------------------------------------------------
def _tone(freqs: list[float], dur: float, sr: int = sa.SR) -> np.ndarray:
    t = np.arange(int(dur * sr)) / sr
    return sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs)  # type: ignore[return-value]


def _song() -> tuple[np.ndarray, np.ndarray, list[tuple[str, float, float]]]:
    """intro (no vocal) · verse · CHORUS · verse · CHORUS · CHORUS; 8 s sections, each a 4-note
    melody (2 s a note) over its chord, so windows inside a section differ like real music."""
    verse = ([261.6, 329.6, 392.0], [330.0, 294.0, 262.0, 294.0])  # C major chord, tune
    chorus = ([220.0, 277.2, 329.6], [440.0, 554.4, 659.3, 554.4])  # A major, higher, louder
    intro = ([196.0, 246.9], [196.0, 220.0, 247.0, 220.0])
    plan = [
        ("intro", intro, False, 0.3),
        ("verse", verse, True, 0.5),
        ("chorus", chorus, True, 0.9),
        ("verse", verse, True, 0.5),
        ("chorus", chorus, True, 0.9),
        ("chorus", chorus, True, 0.9),
    ]
    mix, voc, spans, t0 = [], [], [], 0.0
    for name, (chord, tune), sung, amp in plan:
        bed = amp * 0.6 * _tone(chord, 8.0)
        mel = np.concatenate([_tone([f], 2.0) for f in tune])
        mix.append(bed + amp * 0.4 * mel)
        voc.append(0.5 * mel if sung else np.zeros_like(bed))
        spans.append((name, t0, t0 + 8.0))
        t0 += 8.0
    return np.concatenate(mix).astype(np.float32), np.concatenate(voc).astype(np.float32), spans


def test_structure_and_hook_on_a_synthetic_song() -> None:
    mix, voc, spans = _song()
    cfg = sa.AudioConfig(min_section_s=4.0, novelty_kernel_s=4.0, hook_s=4.0)
    f = sa.frame_features(mix, voc, None, cfg)
    secs = sa.structure(f, cfg)
    assert secs[0]["label"] == "intro" and secs[0]["start"] == 0.0
    choruses: list[tuple[float, float]] = []
    for name, a, b in spans:
        if name == "chorus":
            if choruses and choruses[-1][1] == a:  # back-to-back choruses: one span
                choruses[-1] = (choruses[-1][0], b)
            else:
                choruses.append((a, b))
    labelled = [x for x in secs if x["label"] == "chorus"]
    assert len(labelled) >= 2
    # every section labelled chorus lies in a real chorus
    assert all(
        any(a - 1 <= x["start"] and x["end"] <= b + 1 for a, b in choruses) for x in labelled
    )
    hk = sa.hook(f, cfg, secs)
    assert hk is not None and hk["repetitions"] >= 3
    # the hook recurs once per chorus (8 s apart at least), never in the intro or a verse
    for t in hk["occurrences"]:
        assert any(a - 1 <= t < b for a, b in choruses), (t, hk)


def test_melodic_memorability_prefers_repeated_stepwise_tunes() -> None:
    catchy = [60, 62, 64, 62, 60, 62, 64, 62, 60, 62, 64, 62, 60, 62, 64, 65, 67] * 2
    random = list(np.random.default_rng(1).integers(40, 90, 34))
    a = sa.melodic_memorability([(float(x), 0.3) for x in catchy])
    b = sa.melodic_memorability([(float(x), 0.3) for x in random])
    assert a["value"] > b["value"] + 0.2


def test_key_and_similarity() -> None:
    chroma = np.zeros(12)
    for i in (0, 4, 7):  # C E G
        chroma[i] = 1.0
    k = sa.krumhansl_key(chroma)
    assert k["key"] == "C" and k["scale"] == "major"
    lib = [
        {"movie_id": 9, "idx": 0, "title": "Hit", "label": "hit", "emb": np.array([1.0, 0.0])},
        {"movie_id": 9, "idx": 1, "title": "Other", "label": None, "emb": np.array([0.0, 1.0])},
    ]
    sim = sa.similarity(np.array([0.9, 0.1]), lib)
    assert sim["nearest"][0]["title"] == "Hit" and sim["hit_similarity"] >= 0.9
    assert sim["originality"] <= 0.1


# --------------------------------------------------------------------------------------------
# lyrics
# --------------------------------------------------------------------------------------------
def _lines(texts: list[str], gap: float = 3.0) -> list[dict[str, Any]]:
    return [
        {"start_s": 100 + i * gap, "end_s": 100 + i * gap + 2.5, "text": t, "roman": t, "words": []}
        for i, t in enumerate(texts)
    ]


def test_clean_rhyme_and_repetition() -> None:
    raw = _lines(["♪ ♪", "dance with me tonight", "dance with me tonight", "hold me tight"])
    raw[2]["start_s"] = raw[1]["start_s"]  # an overlapping duplicate (two ASR passes)
    raw[2]["end_s"] = raw[1]["end_s"]
    lines = sl.clean_lines(raw, sl.LyricsConfig())
    assert [x["text"] for x in lines] == ["dance with me tonight", "hold me tight"]
    assert [x["n"] for x in lines] == [1, 2]

    song = _lines(
        [
            "oh my heart",
            "you light the night",
            "shining bright",
            "oh my heart",
            "a different line",
            "oh my heart",
        ]
    )
    assert (sl.rhyme_density(song) or 0) >= 0.5
    song = sl.clean_lines(song, sl.LyricsConfig())
    rep, hook = sl.repetition(song, 85)
    assert hook is not None and hook["repetitions"] == 3 and hook["text"] == "oh my heart"
    assert rep == pytest.approx(0.5)
    assert sl.coverage(song, 100, 120) == pytest.approx(min(1.0, 15.0 / 20), abs=0.15)


def test_validate_answer_keeps_only_credited_names() -> None:
    a = sl.SongAnalysis.model_validate(
        {
            "title": "  ",
            "title_confidence": 7,
            "title_basis": "x",
            "singers": ["Singer S", "Made Up"],
            "lyricist": "writer w",
            "song_type": "unknown_type",
            "presentation": "x",
            "theme": "t",
            "imagery": {"score": 0.5, "why": "", "images": []},
            "emotional_arc": [],
            "singability": {"score": 2, "why": ""},
            "chantability": {"score": 0.4, "why": "", "phrase": None},
            "quotable_lines": [{"line": 1, "why": ""}, {"line": 99, "why": ""}],
            "cultural_resonance": {"score": 0.3, "why": ""},
            "explicit": {"flag": False, "why": ""},
            "narrative_fit": {"score": 0.6, "why": "", "situational": True},
            "translations": [],
        }
    )
    v = sl.validate_answer(a, 4, ["Singer S"], ["Writer W"], ["duet", "other"])
    assert v.singers == ["Singer S"] and v.lyricist == "Writer W"
    assert v.song_type == "other" and v.presentation == "mixed" and v.title is None
    assert [q.line for q in v.quotable_lines] == [1]
    assert v.title_confidence == 1.0 and v.singability.score == 1.0


# --------------------------------------------------------------------------------------------
# video
# --------------------------------------------------------------------------------------------
def test_beat_cut_alignment_is_chance_corrected() -> None:
    beats = list(np.arange(0, 60, 0.5))
    on = sv.beat_cut([b + 0.01 for b in beats[2::4]], beats, 0.06)
    off = sv.beat_cut([b + 0.25 for b in beats[2::4]], beats, 0.06)
    assert on["alignment"] == pytest.approx(1.0) and off["alignment"] == 0.0
    assert on["chance"] == pytest.approx(0.24)
    assert sv.beat_cut([1.0], beats, 0.06)["alignment"] is None


def test_video_features_locations_and_scale() -> None:
    shots = [
        sv.ShotIn(0, 10, 5.5, 0.5, 0.6, [{"hex": "#ff0000", "share": 1.0}], "palace", "crowd", {}),
        sv.ShotIn(
            10, 20, 5.0, 0.4, 0.5, [{"hex": "#00ff00", "share": 1.0}], "beach", None, {"dance": 0.9}
        ),
    ]
    f = sv.features(0, 20, shots, list(np.arange(0, 20, 0.5)), {"energy": 0.3}, None, 0.06)
    assert f["location_diversity"] == pytest.approx(0.5)
    assert f["big_set_share"] == pytest.approx(0.5) and f["crowd_share"] == pytest.approx(0.5)
    assert f["aesthetic"] == pytest.approx(5.25) and f["choreo_energy"] == 0.3
    assert len(f["palette"]) == 2


# --------------------------------------------------------------------------------------------
# scoring
# --------------------------------------------------------------------------------------------
def _features(strong: bool) -> dict[str, Any]:
    s = strong
    return {
        "audio": {
            "hook": {
                "strength": 0.85 if s else 0.15,
                "time_to_hook_s": 20 if s else 110,
                "repetitions": 6 if s else 1,
            },
            "melodic_memorability": {"value": 0.75 if s else 0.25},
            "energy": 0.8 if s else 0.25,
            "danceability": 0.9 if s else 0.2,
            "vocal_clarity_db": 4.0 if s else -6.0,
            "loudness_lufs": -16 if s else -34,
            "similarity": {"originality": 0.4 if s else 0.05, "hit_similarity": 0.8 if s else 0.3},
        },
        "lyrics": {
            "rhyme_density": 0.6 if s else 0.1,
            "repetition": 0.5 if s else 0.05,
            "coverage": 0.8 if s else 0.3,
            "analysis": {
                "singability": {"score": 0.9 if s else 0.2},
                "chantability": {"score": 0.9 if s else 0.1},
                "imagery": {"score": 0.7 if s else 0.3},
                "cultural_resonance": {"score": 0.8 if s else 0.2},
                "quotable_lines": [{"line": 1}, {"line": 3}, {"line": 5}] if s else [],
                "narrative_fit": {"score": 0.8 if s else 0.3},
            },
        },
        "video": {
            "aesthetic": 5.6 if s else 4.2,
            "location_diversity": 0.7 if s else 0.1,
            "colourfulness": 0.5 if s else 0.15,
            "choreo_energy": 0.35 if s else 0.05,
            "dancer_sync": 0.85 if s else 0.2,
            "beat_cut": {"alignment": 0.5 if s else 0.0},
            "lead_presence": 0.6 if s else 0.05,
            "scale": 0.7 if s else 0.1,
        },
        "placement": {
            "speed_breaker_risk": 0.1 if s else 0.7,
            "engagement_during": 70 if s else 35,
            "drop_risk_share": 0.0 if s else 0.6,
            "spacing_min": 25 if s else 3,
        },
    }


def test_scores_separate_a_strong_song_from_a_weak_one() -> None:
    tax = load_songs()
    hit, weak = ss.score_song(_features(True), tax), ss.score_song(_features(False), tax)
    for k in ("audio", "lyrics", "video", "placement", "overall"):
        assert hit[k]["value"] - weak[k]["value"] >= 30, k
    assert hit["virality"]["value"] - weak["virality"]["value"] >= 30
    assert hit["why_it_works"] and not hit["what_to_fix"]
    assert weak["what_to_fix"] and not weak["why_it_works"]
    for k in ("audio", "lyrics", "video", "placement"):  # explainable: inputs + rationale
        assert weak[k]["rationale"] and all("value" in c for c in weak[k]["criteria"])


def test_scores_degrade_gracefully_with_missing_inputs() -> None:
    tax = load_songs()
    f = _features(True)
    f["video"] = {}
    f["placement"] = {}  # narrative fit (from the lyrics analysis) still scores placement
    out = ss.score_song(f, tax)
    assert out["video"]["value"] is None and out["video"]["coverage"] == 0
    assert out["placement"]["value"] is not None and out["placement"]["coverage"] < 0.5
    assert out["overall"]["value"] is not None and out["overall"]["coverage"] < 1


def test_placement_speed_breaker() -> None:
    tax = load_songs()
    t = np.arange(0, 3000, 1.0)
    eng = np.full(t.size, 70.0)
    eng[1000:1300] = 40.0  # engagement falls during the song
    risk = np.where((t >= 1000) & (t < 1300), 0.7, 0.2)
    e = ss.EngagementSeries(t, eng, risk)
    bad = ss.placement(1000, 1300, e, [(1000, 1300)], 3000, tax.placement)
    good = ss.placement(2000, 2200, e, [(2000, 2200), (1000, 1300)], 3000, tax.placement)
    assert bad["speed_breaker_risk"] > 0.6 > 0.2 > good["speed_breaker_risk"]
    assert bad["engagement_before"] == 70 and bad["engagement_during"] == 40
    assert good["spacing_min"] == pytest.approx(700 / 60, abs=0.01)
    assert "speed-breaker" in bad["rationale"]
    assert ss.placement(0, 10, None, [], 100, tax.placement)["rationale"].startswith("no ")


def test_combined_hook_takes_the_stronger_source() -> None:
    audio = {"hook": {"strength": 0.3, "repetitions": 2, "time_to_hook_s": 50.0, "start_s": 150}}
    lyrics = {
        "lyric_hook": {"repetitions": 6, "occurrences_s": [120.0, 150.0, 180.0], "text": "oh"},
        "analysis": {"chantability": {"score": 0.9}},
    }
    h = combined_hook(audio, lyrics, 100.0, 3)
    assert h is not None and h["source"] == "lyrics" and h["time_to_hook_s"] == 20.0
    assert h["candidates"] == ["audio", "lyrics"]
    assert combined_hook(audio, {"lyric_hook": {"repetitions": 2}}, 100.0, 3)["source"] == "audio"  # type: ignore[index]
    assert combined_hook({}, {}, 0.0, 3) is None


def test_taxonomy_loads_and_validates() -> None:
    tax = load_songs()
    assert set(tax.subscores) == {"audio", "lyrics", "video", "placement"}
    assert abs(sum(tax.overall_weights.values()) - 1.0) < 1e-6
    for sub in tax.subscores.values():
        for c in sub.criteria:
            assert c.signal in ss.SIGNALS
    assert "duet" in tax.type_ids


def test_a_background_song_is_not_judged_as_a_staged_number() -> None:
    tax, f = load_songs(), _features(True)
    f["video"] |= {"choreo_energy": 0.0, "dancer_sync": 0.0, "scale": 0.0}
    f["audio"] |= {"danceability": 0.0, "energy": 0.0}
    staged = ss.score_song(f, tax, "performance")
    under = ss.score_song(f, tax, "background")
    assert under["overall"]["value"] > staged["overall"]["value"]
    assert under["video"]["coverage"] == 1  # what does not apply is not missing either
    row = next(c for c in under["video"]["criteria"] if c["id"] == "choreo")
    assert row["score"] is None and "Not counted" in row["why"]
    said = {x["criterion"] for x in under["what_to_fix"] + under["why_it_works"]}
    assert not said & set(tax.background_skips)
    assert "choreo" in {x["criterion"] for x in staged["what_to_fix"]}


def test_words_that_were_not_heard_do_not_count_as_bad_lyrics() -> None:
    tax, f = load_songs(), _features(True)
    f["lyrics"] = {**_features(False)["lyrics"], "coverage": 0.02}
    unheard = ss.score_song(f, tax)
    assert unheard["overall"]["weights"]["lyrics"] == 0
    f["lyrics"]["coverage"] = 0.8
    assert ss.score_song(f, tax)["overall"]["value"] < unheard["overall"]["value"] - 5


def test_octave_slips_are_put_right_and_real_leaps_stay() -> None:
    tune = [(60.0, 0.3), (62.0, 0.3), (64.0, 0.3), (62.0, 0.3)] * 4
    slipped = [*tune[:6], (76.0, 0.3), *tune[7:]]
    assert sa.fix_octaves(slipped)[6][0] == 64
    leap = [*tune[:6], (69.0, 0.3), *tune[7:]]
    assert sa.fix_octaves(leap) == leap


def test_a_blip_does_not_widen_the_sung_range() -> None:
    held = [(60.0, 1.0), (64.0, 1.0), (67.0, 1.0)] * 4
    assert sa.sung_range([*held, (90.0, 0.1)]) == sa.sung_range(held) == 7


def test_faint_residue_is_not_read_as_singing() -> None:
    sr = 16000
    t = np.arange(2 * sr) / sr
    voice = 0.3 * np.sin(2 * np.pi * 220 * t)
    faint = 0.003 * np.sin(2 * np.pi * 800 * t)  # 40 dB under the voice
    y = np.concatenate([voice, faint]).astype(np.float32)
    _, raw = sa.vocal_pitch(y, sr)
    _, f0 = sa.vocal_pitch(y, sr, 0.05, 25.0)
    assert np.nanmax(raw) > 700 and np.nanmax(f0) < 240
