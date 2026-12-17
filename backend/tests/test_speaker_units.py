"""P10 units: active-speaker planning (segments, windows, boxes), the crop recipe, the mouth-motion
fallback, the Light-ASD wrapper (when its weights are cached), speaker assignment (Hungarian,
second clusters, off-screen voices, line fixes, edits), per-person metrics and the characters'
dialogue from speaker identity."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from amm.ml import active_speaker as ml
from amm.services import active_speaker as asd
from amm.services import speaker_identity as si
from amm.services.characters import CharacterParams, build_characters
from amm.services.face_identity import ClusterIdentity

# --------------------------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------------------------


def test_segments_are_tracks_during_dialogue() -> None:
    p = asd.SegmentParams(pad_s=0.25, min_segment_s=0.3, max_segment_s=4.0)
    speech = asd.speech_spans(
        [{"start_s": 1.0, "end_s": 2.0}, {"start_s": 2.3, "end_s": 3.0},
         {"start_s": 10.0, "end_s": 20.0}, {"start_s": 30.0, "end_s": 31.0, "kind": "lyrics"}],
        p.pad_s,
    )  # fmt: skip
    assert speech == [(0.75, 3.25), (9.75, 20.25)]  # padded, joined, lyrics ignored
    tracks = {7: (0.0, 2.0), 8: (3.1, 9.0), 9: (12.0, 21.0), 10: (30.0, 31.0)}
    segs = asd.plan_segments(tracks, speech, p)
    got = [(s.track, round(s.start, 2), round(s.end, 2)) for s in segs]
    # track 8 overlaps 0.15 s (< min); track 9's 8.25 s is split into ≤ 4 s pieces
    assert got == [(7, 0.75, 2.0), (9, 12.0, 14.75), (9, 14.75, 17.5), (9, 17.5, 20.25)]
    wins = asd.plan_windows(segs, asd.SegmentParams(join_gap_s=1.0, max_window_s=60))
    assert [(w.start, round(w.end, 2), len(w.segments)) for w in wins] == [
        (0.75, 2.0, 1), (12.0, 20.25, 3)]  # fmt: skip
    short = asd.plan_windows(segs, asd.SegmentParams(join_gap_s=1.0, max_window_s=3.0))
    assert len(short) == 3  # windows close once they span max_window_s


def test_frame_times_boxes_presence_and_small_tracks() -> None:
    ft = asd.frame_times(1.01, 1.2)
    assert ft.tolist() == pytest.approx([1.04, 1.08, 1.12, 1.16])
    st = np.array([0.0, 0.25, 0.5])
    boxes = np.array([[0, 0, 10, 10], [10, 0, 20, 10], [20, 0, 30, 10]], float)
    b = asd.interp_boxes(st, boxes, np.array([0.125, 0.25, 0.375, 0.9]), 4.0)
    assert b[:, 0].tolist() == pytest.approx([0, 5, 10, 20])  # sample midpoints; clamped
    pres = asd.presence([(1.0, 2.0), (3.0, 4.0)], np.array([0.5, 1.0, 1.99, 2.0, 3.5, 5]))
    assert pres.tolist() == [0, 1, 1, 0, 1, 0]
    small = asd.small_tracks({1: (st, np.array([[0, 0, 0.1, 0.03]] * 3)),
                              2: (st, np.array([[0, 0, 0.1, 0.2]] * 3))}, 720, 40)  # fmt: skip
    assert small == {1}  # 0.03 x 720 = 22 px


def test_face_crop_and_smoothing() -> None:
    gray = np.full((200, 300), 50, np.uint8)
    gray[60:140, 100:180] = 200  # a bright "face"
    c = ml.face_crop(gray, 140, 100, 40)
    assert c.shape == (112, 112) and c.dtype == np.uint8
    assert c[56, 56] == 200  # centred on the face
    edge = ml.face_crop(gray, 5, 5, 40)  # at the frame corner: padded with 110
    assert edge.shape == (112, 112) and (edge == 110).any()
    px = np.array([[0, 0, 10, 10]] * 6 + [[100, 100, 110, 110]] + [[0, 0, 10, 10]] * 6, float)
    sm = ml.smooth_boxes(px, 13)
    assert sm[6].tolist() == pytest.approx([5, 5, 5])  # one-frame glitch removed


def _face_crops(n: int, moving: bool, rng: np.random.Generator) -> np.ndarray:
    crops = np.full((n, 112, 112), 120, np.uint8)
    for k in range(n):
        crops[k, 30:44, 30:50] = 40  # eyes
        crops[k, 30:44, 62:82] = 40
        open_px = int(4 + 10 * (np.sin(k * 1.3) + 1)) if moving else 6
        crops[k, 75 : 75 + open_px, 40:72] = 20  # mouth
        crops[k] = np.clip(crops[k] + rng.normal(0, 0.3, (112, 112)), 0, 255).astype(np.uint8)
    return crops


def test_mouth_motion_heuristic() -> None:
    rng = np.random.default_rng(1)
    talk = ml.mouth_motion_scores(_face_crops(50, True, rng))
    still = ml.mouth_motion_scores(_face_crops(50, False, rng))
    assert talk.mean() > 0.8 > 0.2 > still.mean()
    # the whole head moving (camera pan) is not talking
    pan = np.stack([np.roll(c, k % 4, axis=1) for k, c in enumerate(_face_crops(50, False, rng))])
    assert ml.mouth_motion_scores(pan).mean() < talk.mean() - 0.3
    assert ml.mouth_motion_scores(np.zeros((1, 112, 112), np.uint8)).tolist() == [0.5]


def test_mfcc_shape() -> None:
    x = (0.1 * np.sin(np.arange(16000) / 16000 * 2 * np.pi * 220)).astype(np.float32)
    f = ml.mfcc(x)
    assert f.shape == (99, 13)  # 100 Hz
    assert ml.mfcc(np.zeros(100, np.float32)).shape == (0, 13)


def test_light_asd_weights_and_scoring() -> None:
    from amm.core.config import get_settings

    md = get_settings().amm_model_dir
    if not ml.weights_path(md).is_file():
        pytest.skip("Light-ASD weights not cached (downloaded on first stage run)")
    model = ml.LightASD(md, "cpu", durations=(1, 2))
    rng = np.random.default_rng(0)
    crops = rng.integers(0, 255, (60, 112, 112)).astype(np.uint8)
    p = model.score(crops, rng.standard_normal((250, 13)).astype(np.float32))
    assert p.shape == (60,) and np.isfinite(p).all() and ((p >= 0) & (p <= 1)).all()
    short = model.score(crops, rng.standard_normal((100, 13)).astype(np.float32))
    assert np.isfinite(short[:25]).all() and np.isnan(short[25:]).all()  # audio covers 1 s


def test_weights_missing_offline(tmp_path: Any) -> None:
    with pytest.raises(ml.ASDUnavailable):
        ml.ensure_weights(tmp_path, download=False)


# --------------------------------------------------------------------------------------------
# speaker identity
# --------------------------------------------------------------------------------------------
def _scores(spans: dict[int, list[tuple[float, float, float]]]) -> dict[int, asd.TrackScores]:
    """track → [(start, end, p)] pieces at 25 fps."""
    out = {}
    for tid, pieces in spans.items():
        t: list[float] = []
        p: list[float] = []
        for a, b, v in pieces:
            ts = asd.frame_times(a, b)
            t.extend(ts)
            p.extend([v] * len(ts))
        out[tid] = asd.TrackScores(np.asarray(t), np.asarray(p, np.float32))
    return out


_C = [("person:1", "Hero", 1), ("person:2", "Heroine", 2), ("cluster:9", "Unknown #1", None)]
CANDS = {k: si.Candidate(k, lab, lab, pid) for k, lab, pid in _C}
TRACK_KEY = {10: "person:1", 11: "person:1", 20: "person:2", 90: "cluster:9"}


def _lines(spec: list[tuple[float, float, str]]) -> list[si.Line]:
    return [si.Line(i, i, a, b, c, 3) for i, (a, b, c) in enumerate(spec)]


def test_hungarian_one_cluster_per_person_and_line_fix() -> None:
    # S1 is the hero, S2 the heroine; both on screen in a two-shot at 10-20 s
    lines = _lines([(0, 4, "S1"), (10, 13, "S2"), (14, 17, "S1"), (17.5, 19.5, "S2"),
                    (30, 33, "S1"), (40, 42, "S1")])  # fmt: skip
    scores = _scores({
        10: [(0, 4, 0.9)],
        11: [(10, 13, 0.1), (13, 17, 0.95), (17, 20, 0.05), (30, 33, 0.9)],
        20: [(10, 13, 0.9), (13, 17, 0.1), (17, 20, 0.92), (40, 42, 0.95)],
    })  # fmt: skip
    clusters, _, _ = si.identify_speakers(lines, CANDS, TRACK_KEY, scores, None, [], {},
                                          si.SpeakerParams())  # fmt: skip
    by = {c.id: c for c in clusters}
    assert by["S1"].key == "person:1" and by["S2"].key == "person:2"
    assert by["S1"].source == "visual" and by["S1"].confidence and by["S1"].confidence > 0.8
    assert "seen speaking during" in by["S1"].rationale
    assert [ln.key for ln in lines] == ["person:1", "person:2", "person:1", "person:2",
                                        "person:1", "person:2"]  # fmt: skip
    assert lines[5].source == "line" and "Heroine is seen speaking" in lines[5].rationale
    assert lines[0].seen["person:1"][0] == pytest.approx(0.9)


def test_second_cluster_needs_voice_and_offscreen_voices() -> None:
    lines = _lines([(0, 4, "S1"), (5, 9, "S1"), (10, 14, "S3"), (15, 19, "S3"),
                    (20, 24, "S4"), (25, 29, "S4"), (30, 34, "S5"), (35, 39, "S5"),
                    (40, 44, "S2")])  # fmt: skip
    scores = _scores({10: [(0, 9, 0.9), (10, 19, 0.9)], 20: [(40, 44, 0.9)]})
    hero, other, heroine = np.eye(4, dtype=np.float32)[:3]
    voices = np.stack([hero, hero, hero, hero, hero * 0.9 + heroine * 0.1, hero,
                       other, other, heroine])  # fmt: skip
    p = si.SpeakerParams()
    clusters, _, _ = si.identify_speakers(lines, CANDS, TRACK_KEY, scores, voices, [], {}, p)
    by = {c.id: c for c in clusters}
    assert by["S1"].key == by["S3"].key == "person:1"  # a second voice cluster, same voice
    assert "second voice cluster" in by["S3"].rationale
    assert by["S4"].key == "person:1" and by["S4"].source == "voice"  # off screen, hero's voice
    assert by["S5"].key is None and by["S5"].offscreen  # nobody's voice: unresolved
    assert by["S5"].voice["key"] in CANDS and "Voice-over" in by["S5"].rationale

    # a second cluster whose voice differs is not merged
    voices2 = voices.copy()
    voices2[2:4] = other
    clusters, _, _ = si.identify_speakers(_lines([(a.start, a.end, a.cluster or "")
                                                  for a in lines]), CANDS, TRACK_KEY, scores,
                                          voices2, [], {}, p)  # fmt: skip
    s3 = next(c for c in clusters if c.id == "S3")
    assert s3.key is None and s3.voice.get("rejected") == "voice differs"
    assert "the voice differs" in s3.rationale


def test_edits_cluster_line_and_unresolve() -> None:
    lines = _lines([(0, 4, "S1"), (5, 9, "S1"), (10, 14, "S2")])
    scores = _scores({10: [(0, 9, 0.9)]})
    edits = [
        (1, {"scope": "cluster", "start_s": 10.2, "end_s": 13.9, "name": "The Narrator"}),
        (2, {"scope": "line", "start_s": 5, "end_s": 9, "person_id": 2}),
        (3, {"scope": "cluster", "start_s": 500, "end_s": 501, "unresolved": True}),
        (4, {"scope": "line", "start_s": 0, "end_s": 4, "key": "person:404"}),
    ]
    clusters, outcomes, cands = si.identify_speakers(lines, CANDS, TRACK_KEY, scores, None,
                                                     edits, {2: "Heroine Actor"},
                                                     si.SpeakerParams())  # fmt: skip
    assert [o.applied for o in outcomes] == [True, True, False, False]
    assert outcomes[2].reason == "the line no longer exists"
    assert (
        lines[2].key == "name:the-narrator" and cands["name:the-narrator"].label == "The Narrator"
    )
    assert lines[1].key == "person:2" and lines[1].source == "manual"
    assert lines[0].key == "person:1"  # line 0 untouched by the line-scoped edit to line 1
    s2 = next(c for c in clusters if c.id == "S2")
    assert s2.source == "manual" and s2.confidence == 1.0


def test_person_metrics() -> None:
    lines = _lines([(0, 3, "S1"), (4, 6, "S1"), (7, 8, "S2"), (8.5, 10, "S1"), (20, 30, "S1")])
    for ln, k in zip(lines, ["a", "a", "b", "a", "a"], strict=True):
        ln.key = k
    m = si.person_metrics(lines, gap_s=2.0)
    assert m["a"]["dialogue_s"] == 16.5 and m["a"]["lines"] == 4 and m["a"]["words"] == 12
    assert m["a"]["wpm"] == pytest.approx(12 / (16.5 / 60), rel=1e-3)
    # 0-6 is a two-line monologue (6 s); 8.5-10 is cut off by b; 20-30 is one long line
    assert m["a"]["longest_monologue"]["start_s"] == 20
    assert m["b"]["longest_monologue"]["lines"] == 1 and m["b"]["clusters"] == ["S2"]
    lines[4].key = None
    assert si.person_metrics(lines, 2.0)["a"]["longest_monologue"] == {
        "start_s": 0.0, "end_s": 6.0, "duration_s": 6.0, "talk_s": 5.0, "lines": 2}  # fmt: skip
    assert si.word_count([[0, 1, "a", 1]] * 5, "ignored") == 5
    assert si.word_count([], "three short words") == 3


def test_characters_take_dialogue_from_speaker_identity() -> None:
    cl = [
        ClusterIdentity(1, [1], 50.0, 0.0, person_id=1, character="Hero", label="Hero"),
        ClusterIdentity(2, [2], 40.0, 0.0, person_id=2, character="Heroine", label="Heroine"),
    ]
    spans = {1: (0.0, 50.0), 2: (50.0, 90.0)}
    utts = [{"start_s": 0, "end_s": 30, "speaker": "S1", "kind": "dialogue"}]
    speakers = {
        "people": {"person:2": {"dialogue_s": 30.0, "lines": 9, "words": 80, "wpm": 160.0,
                                "longest_monologue": {"duration_s": 12.0}, "clusters": ["S1"]}},
        "clusters": [{"id": "S1", "key": "person:2", "source": "visual", "confidence": 0.9,
                      "talk_s": 30.0}],
    }  # fmt: skip
    rows, summary = build_characters(cl, spans, [], {}, [], utts, [], CharacterParams(),
                                     None, speakers)  # fmt: skip
    by = {r.key: r for r in rows}
    assert summary["dialogue_source"] == "speaker_identity"
    assert by["person:2"].dialogue_s == 30.0 and by["person:1"].dialogue_s == 0.0
    assert by["person:2"].dialogue["lines"] == 9 and "9 lines" in by["person:2"].rationale
    assert summary["speaker_map"]["S1"]["character"] == "person:2"
    # without it: the provisional on-screen map gives S1 to whoever is on screen (the hero)
    rows, summary = build_characters(cl, spans, [], {}, [], utts, [], CharacterParams())
    assert summary["dialogue_source"] == "provisional"
    assert {r.key: r for r in rows}["person:1"].dialogue_s == 30.0
