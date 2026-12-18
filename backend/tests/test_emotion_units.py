"""P11 units: the mapping tables (validation against emotions.yaml), label → family mapping,
intensity calibration, confidence, valence/arousal, nuance rules, late fusion and its
contributions, the face baseline correction, face weights in a frame, weight-aware smoothing,
prosodic arousal, the face quality gate, and the per-step / per-line / per-scene fusion."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from amm.ml.emotion import E2V_LABELS, FACE_LABELS, face_box_crop, softmax
from amm.services import emotion_fusion as ef
from amm.services import emotion_math as em
from amm.services import face_emotion as fe
from amm.taxonomy.emotion_map import MAPPING_FILE, load_mapping, load_mapping_from
from amm.taxonomy.loader import TAXONOMY_DIR, TaxonomyError, load_emotions


@pytest.fixture(scope="module")
def space() -> em.EmotionSpace:
    return em.build_space(load_emotions(), load_mapping())


def fam_vec(space: em.EmotionSpace, **p: float) -> np.ndarray:
    v = np.zeros(space.K)
    for k, x in p.items():
        v[space.fam_index(k)] = x
    return v


def params(**kw: Any) -> ef.Params:
    base: dict[str, Any] = dict(
        step_s=0.5, smooth_s=0.0,
        weights={"face": 1.0, "voice": 0.9, "text": 0.7, "music": 0.2, "events": 0.5},
        line_weights={"face": 0.8, "voice": 1.0, "text": 0.9},
        scene_weights={"face": 1.0, "voice": 0.9, "text": 0.8, "music": 0.4, "events": 0.4,
                       "visual": 0.5},
        face=em.FaceWeightParams(), speaking_p=0.5, speaker_bonus=0.5, music_energy_floor=0.3,
        event_conf_lo=0.1, event_conf_hi=0.5, min_step_weight=0.05, scene_intensity_floor=0.25,
    )  # fmt: skip
    base.update(kw)
    return ef.Params(**base)


# --------------------------------------------------------------------------------------------
# mapping tables
# --------------------------------------------------------------------------------------------
def test_mapping_covers_every_model_label() -> None:
    m = load_mapping()
    assert set(m.sources["face"].labels) == set(FACE_LABELS)
    assert set(m.sources["voice"].labels) | set(m.sources["voice"].uncertain_labels) == set(
        E2V_LABELS)  # fmt: skip
    assert len(m.sources["text"].labels) == 28  # GoEmotions 27 + neutral
    from amm.taxonomy.loader import load_audio

    audio = load_audio()
    assert set(m.sources["music"].labels) == {x.id for x in audio.bgm_moods}
    assert set(m.sources["events"].labels) <= {e.id for e in audio.events}


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda d: d["sources"]["face"]["labels"].__setitem__("anger", {"rage_family": 1.0}),
         "unknown families"),
        (lambda d: d["sources"]["face"]["labels"].__setitem__("anger", {"anger": 0.7}),
         "sum to 0.7"),
        (lambda d: d["sources"]["face"]["hints"].__setitem__("anger", {"bliss": 1.0}),
         "outside the label's families"),
        (lambda d: d["rules"].append({"nuance": "zen", "when": {}, "weight": 1.0}),
         "unknown nuance"),
        (lambda d: d["rules"].append({"nuance": "rage", "when": {"music_any": ["polka"]},
                                      "weight": 1.0}), "unknown music moods"),
        (lambda d: d.__setitem__("taxonomy", "9.9.9"), "written for emotions.yaml"),
    ],
)  # fmt: skip
def test_bad_mapping_rejected(tmp_path: Path, mutate: Any, msg: str) -> None:
    d = yaml.safe_load((TAXONOMY_DIR / MAPPING_FILE).read_text())
    mutate(d)
    p = tmp_path / MAPPING_FILE
    p.write_text(yaml.safe_dump(d))
    with pytest.raises(TaxonomyError, match=msg):
        load_mapping_from(p)


# --------------------------------------------------------------------------------------------
# labels → families, intensity, confidence, valence / arousal
# --------------------------------------------------------------------------------------------
def test_map_labels_spreads_and_renormalises(space: em.EmotionSpace) -> None:
    labels = list(FACE_LABELS)
    one = np.zeros((1, 8))
    one[0, labels.index("contempt")] = 1.0
    fam, hints = em.map_labels(space, "face", one, labels)
    assert fam[0, space.fam_index("anger")] == pytest.approx(0.6)
    assert fam[0, space.fam_index("disgust")] == pytest.approx(0.4)
    assert hints[0, space.nuances.index("contempt")] == pytest.approx(1.0)
    # emotion2vec: unk/other are not mapped → dropped, the rest renormalised
    e2v = np.asarray([[0.0, 0.0, 0.0, 0.2, 0.2, 0.3, 0.0, 0.0, 0.3]])
    fam, _ = em.map_labels(space, "voice", e2v, list(E2V_LABELS))
    assert fam[0, space.fam_index("joy")] == pytest.approx(0.5)
    assert fam[0, space.neutral] == pytest.approx(0.5)
    assert fam.sum() == pytest.approx(1.0)
    # nothing mapped at all → neutral
    fam, _ = em.map_labels(space, "voice", np.asarray([[0, 0, 0, 0, 0, 0.5, 0, 0, 0.5]]),
                           list(E2V_LABELS))  # fmt: skip
    assert fam[0, space.neutral] == 1.0


def test_multilabel_text_is_normalised_by_the_sum(space: em.EmotionSpace) -> None:
    fam, hints = em.map_labels(space, "text", np.asarray([[0.9, 0.9, 0.2]]),
                               ["grief", "love", "neutral"])  # fmt: skip
    assert fam[0, space.fam_index("sadness")] == pytest.approx(0.45)
    assert fam[0, space.fam_index("love")] == pytest.approx(0.45)
    assert fam[0, space.neutral] == pytest.approx(0.1)
    assert hints[0, space.nuances.index("grief")] == pytest.approx(0.45)


def test_intensity_is_calibrated_per_source(space: em.EmotionSpace) -> None:
    c = space.mapping.sources["face"].intensity
    lo, mid, hi = (fam_vec(space, anger=x, neutral=1 - x) for x in (c.floor, (c.floor + c.ceil) / 2,
                                                                   c.ceil))  # fmt: skip
    got = em.intensity(space, "face", np.stack([lo, mid, hi]))
    assert got.tolist() == pytest.approx([0.0, 50.0, 100.0])
    # the same probability is less intense from the (peaky) voice model
    v = em.intensity(space, "voice", mid[None, :])[0]
    assert v < 50.0
    # neutral never counts as intensity
    assert em.intensity(space, "face", fam_vec(space, neutral=1.0)[None, :])[0] == 0.0


def test_confidence_and_priors(space: em.EmotionSpace) -> None:
    uniform = np.full(space.K, 1 / space.K)
    assert em.confidence(uniform)[0] == pytest.approx(0.0)
    assert em.confidence(fam_vec(space, joy=1.0))[0] == pytest.approx(1.0)
    assert em.confidence(fam_vec(space, neutral=1.0))[0] == pytest.approx(1.0)
    v, a = em.va_priors(space, fam_vec(space, joy=0.5, sadness=0.5))
    tax = load_emotions()
    assert v[0] == pytest.approx((tax.family("joy").valence + tax.family("sadness").valence) / 2)
    assert a[0] == pytest.approx((tax.family("joy").arousal + tax.family("sadness").arousal) / 2)
    assert em.model_arousal(np.asarray([-1.0, 0.0, 1.0])).tolist() == [0.0, 0.5, 1.0]


# --------------------------------------------------------------------------------------------
# nuances
# --------------------------------------------------------------------------------------------
def _top(space: em.EmotionSpace, nu: np.ndarray, fam: str) -> str:
    return space.nuances[em.top_nuance(space, nu, space.fam_index(fam))]


def test_nuances_from_combinations(space: em.EmotionSpace) -> None:
    z = np.zeros(space.N)
    joy = fam_vec(space, joy=0.8, neutral=0.2)
    # joy + high arousal → excitement
    nu, _ = em.derive_nuances(space, joy, z, valence=0.7, arousal=0.75)
    assert _top(space, nu, "joy") == "excitement"
    # joy + low arousal + calm music → bliss (contentment second)
    nu, fired = em.derive_nuances(space, joy, z, 0.6, 0.3, em.Context(music={"calm": 0.6}))
    idx = np.argsort(-nu)
    joy_order = [space.nuances[i] for i in idx if space.nuance_family[i] == space.fam_index("joy")]
    assert joy_order[:2] == ["bliss", "contentment"]
    assert fired
    # sadness + love context → longing (love) and heartbreak (sadness)
    sl = fam_vec(space, sadness=0.5, love=0.3, neutral=0.2)
    nu, _ = em.derive_nuances(space, sl, z, -0.2, 0.35)
    assert _top(space, nu, "love") == "longing"
    assert _top(space, nu, "sadness") == "heartbreak"
    # laughter → amusement; shares sum to 1 within each family
    nu, _ = em.derive_nuances(space, joy, z, 0.6, 0.5, em.Context(events=frozenset({"laughter"})))
    assert _top(space, nu, "joy") == "amusement"
    for f in range(len(space.families)):
        assert nu[space.nuance_family == f].sum() == pytest.approx(1.0)


def test_hints_name_the_nuance(space: em.EmotionSpace) -> None:
    fam, hints = em.map_labels(space, "text", np.asarray([[0.95]]), ["grief"])
    nu, _ = em.derive_nuances(space, fam[0], hints[0], -0.7, 0.3)
    assert _top(space, nu, "sadness") == "grief"


# --------------------------------------------------------------------------------------------
# fusion
# --------------------------------------------------------------------------------------------
def test_fuse_weights_by_reliability_and_confidence(space: em.EmotionSpace) -> None:
    z = np.zeros(space.N)
    face = em.make_reading(space, "face", fam_vec(space, joy=0.9, neutral=0.1), z, weight=1.0)
    voice = em.make_reading(space, "voice", fam_vec(space, anger=0.9, neutral=0.1), z, weight=0.5)
    fu = em.fuse(space, [face, voice])
    assert fu is not None
    assert fu.shares["face"] == pytest.approx(2 / 3)
    assert sum(fu.shares.values()) == pytest.approx(1.0)
    assert fu.fam[space.fam_index("joy")] == pytest.approx(0.6)
    assert fu.fam[space.fam_index("anger")] == pytest.approx(0.3)
    assert fu.intensity == pytest.approx((2 * face.intensity + voice.intensity) / 3)
    view = em.fused_view(space, fu)
    assert view["family"] == "joy"
    assert set(view["sources"]) == {"face", "voice"}
    assert view["sources"]["voice"]["family"] == "anger"
    assert "Face 67%" in view["rationale"]
    # a source without confidence or weight drops out; nothing left → None
    flat = em.make_reading(space, "text", np.full(space.K, 1 / space.K), z)
    assert em.fuse(space, [flat]) is None
    assert em.fuse(space, [face, flat]).shares == {"face": 1.0}  # type: ignore[union-attr]


def test_top_family_skips_neutral_and_audience_only(space: em.EmotionSpace) -> None:
    v = fam_vec(space, neutral=0.7, boredom=0.2, calm=0.1)
    assert space.families[em.top_family(space, v)] == "calm"
    assert space.families[em.top_family(space, v, expressed_only=False)] == "boredom"


def test_baseline_correction_removes_a_resting_face(space: em.EmotionSpace) -> None:
    rng = np.random.default_rng(0)
    rest = np.asarray([0.4, 0.02, 0.2, 0.05, 0.03, 0.2, 0.08, 0.02])  # anger-ish resting face
    rows = np.clip(rest + rng.normal(0, 0.01, (40, 8)), 1e-3, None)
    smile = rest.copy()
    smile[FACE_LABELS.index("happiness")] = 0.4
    rows = np.vstack([rows, smile / smile.sum()])
    groups = [7] * len(rows)
    out, base = em.baseline_correct(rows, groups, alpha=0.5, min_n=30)
    assert 7 in base
    assert out.sum(1) == pytest.approx(np.ones(len(rows)))
    # the smile now stands out more than in the raw probabilities
    h = FACE_LABELS.index("happiness")
    assert out[-1, h] > rows[-1, h] / rows[-1].sum()
    assert out[:-1, FACE_LABELS.index("anger")].mean() < rows[:-1, 0].mean()
    same, _ = em.baseline_correct(rows, groups, alpha=0.0, min_n=30)
    assert np.allclose(same, rows)


def test_face_weights_prefer_big_central_speaking(space: em.EmotionSpace) -> None:
    p = em.FaceWeightParams()
    xy = np.asarray([0.5, 0.5, 0.95, 0.5])
    w = em.face_weights(np.asarray([0.4, 0.05, 0.4, 0.4]), xy, xy, np.asarray([0, 0, 0, 1.0]), p)
    big, small, edge, talking = w
    assert big > small and big > edge and talking == pytest.approx(2 * big)
    assert small == pytest.approx(p.size_floor)


def test_smooth_fills_gaps_without_dragging_to_zero() -> None:
    x = np.asarray([1.0, 1.0, np.nan, 1.0, 1.0, np.nan, np.nan, np.nan, np.nan, np.nan, np.nan])
    w = np.asarray([1, 1, 0, 1, 1, 0, 0, 0, 0, 0, 0], float)
    xs, ws = em.smooth(x, w, 1.0)
    assert xs[2] == pytest.approx(1.0)  # the gap takes its neighbours' value
    assert np.isnan(xs[-1]) or ws[-1] < 1e-6  # far from evidence: no reading
    assert ws[2] > 0


def test_prosody_arousal_against_the_speakers_own_lines() -> None:
    calm = [{"pitch_median_st": 5.0 + i % 2 * 0.2, "pitch_range_st": 3.0, "energy_db": 60.0,
             "rate_wps": 2.5} for i in range(9)]  # fmt: skip
    shout = {"pitch_median_st": 9.0, "pitch_range_st": 8.0, "energy_db": 72.0, "rate_wps": 3.5}
    rows = [*calm, shout, {"duration_s": 0.1}]
    got = em.prosody_arousal(rows, ["S1"] * 10 + ["S1"], min_group=5)
    assert got[9] is not None and got[9] > 0.8
    assert all(g is not None and g < 0.6 for g in got[:9])
    assert got[10] is None


# --------------------------------------------------------------------------------------------
# readings per source
# --------------------------------------------------------------------------------------------
def test_voice_unknown_mass_lowers_confidence(space: em.EmotionSpace) -> None:
    sure = ef.voice_reading(space, {"angry": 0.95, "neutral": 0.05}, {"arousal": 0.9}, 1.0)
    unsure = ef.voice_reading(space, {"angry": 0.2, "neutral": 0.05, "unk": 0.75}, None, 1.0)
    assert sure is not None and unsure is not None
    assert unsure.confidence < 0.3 * sure.confidence
    # prosody pulls arousal toward its own estimate
    calm = ef.voice_reading(space, {"angry": 0.95, "neutral": 0.05}, {"arousal": 0.1}, 1.0)
    assert calm is not None and calm.arousal < sure.arousal
    assert ef.voice_reading(space, None, None, 1.0) is None


def test_text_original_counts_by_language_support(space: em.EmotionSpace) -> None:
    en = {"joy": 0.9, "neutral": 0.1}
    orig = {"anger": 0.9, "neutral": 0.1}
    ta = ef.text_reading(space, en, orig, "ta", 1.0)
    fr = ef.text_reading(space, en, orig, "fr", 1.0)
    assert ta is not None and fr is not None
    a = space.fam_index("anger")
    assert ta.fam[a] < fr.fam[a]  # the multilingual model was never trained on Tamil
    assert ta.detail["original_weight"] == load_mapping().sources["text"].original_weight_other


def test_music_reading_scales_with_energy(space: em.EmotionSpace) -> None:
    p = params()
    loud = ef.music_reading(space, ef.Cue(0, 10, {"heroic": 0.8, "calm": 0.2}, 1.0), 1.0, p)
    soft = ef.music_reading(space, ef.Cue(0, 10, {"heroic": 0.8, "calm": 0.2}, 0.0), 1.0, p)
    assert loud is not None and soft is not None
    assert soft.confidence == pytest.approx(0.3 * loud.confidence)
    assert space.families[em.top_family(space, loud.fam)] == "heroism"


# --------------------------------------------------------------------------------------------
# steps, lines, scenes
# --------------------------------------------------------------------------------------------
def _faces(space: em.EmotionSpace, t: list[float], label: str, track: int = 1,
           speaking: float = 0.0) -> ef.FaceReadings:  # fmt: skip
    n = len(t)
    probs = np.full((n, 8), 0.02)
    probs[:, FACE_LABELS.index(label)] = 0.86
    tab = {"t": np.asarray(t), "track": np.full(n, track), "h": np.full(n, 0.3),
           "cx": np.full(n, 0.5), "cy": np.full(n, 0.5), "valence": np.full(n, 0.6),
           "arousal": np.full(n, 0.4),
           **{f"p_{lab}": probs[:, i] for i, lab in enumerate(FACE_LABELS)}}  # fmt: skip
    return ef.face_readings(space, tab, FACE_LABELS, np.full(n, speaking), params())


def test_steps_mix_sources_and_keep_contributions(space: em.EmotionSpace) -> None:
    faces = _faces(space, [0.1, 0.6, 1.1, 1.6], "happiness")
    line = ef.Line(1, 2.0, 4.0, None, None)
    line.voice = ef.voice_reading(space, {"angry": 0.97, "neutral": 0.03}, None, 1.0)
    line.text = ef.text_reading(space, {"anger": 0.8, "neutral": 0.2}, None, "en", 1.0)
    cues = [ef.Cue(0.0, 6.0, {"calm": 0.9, "sad": 0.1}, 0.5)]
    steps = ef.fuse_steps(space, 8.0, faces, [line], cues, [], params())
    assert len(steps.t) == 16
    j, a = space.fam_index("joy"), space.fam_index("anger")
    assert steps.fam[1, j] > steps.fam[1, a]  # 0.5 s: the smiling face
    assert steps.fam[5, a] > steps.fam[5, j]  # 2.5 s: the angry line
    assert steps.shares["face"][1] > 0 and steps.shares["voice"][1] == 0
    assert steps.shares["voice"][5] > 0 and steps.shares["music"][5] > 0
    assert steps.shares["music"][10] == pytest.approx(1.0)  # 5 s: only the score
    assert np.isnan(steps.intensity[14])  # 7 s: nothing at all
    assert steps.fam[14].sum() == 0.0
    total = sum(steps.shares[s][5] for s in ef.STEP_SOURCES)
    assert total == pytest.approx(1.0)


def test_line_uses_the_speakers_face(space: em.EmotionSpace) -> None:
    sad = _faces(space, [1.0, 1.25, 1.5], "sadness", track=4)
    happy = _faces(space, [1.0, 1.25, 1.5], "happiness", track=5)
    both = ef.FaceReadings(*(np.concatenate([getattr(sad, f), getattr(happy, f)])
                             for f in ef.FaceReadings.__dataclass_fields__))  # fmt: skip
    order = np.argsort(both.t, kind="stable")
    both = ef.FaceReadings(*(getattr(both, f)[order] for f in ef.FaceReadings.__dataclass_fields__))
    ln = ef.Line(1, 0.9, 1.6, "c:9", 9)
    r = ef.line_face(space, both, ln, {4: 9, 5: 3}, params())
    assert r is not None and space.families[em.top_family(space, r.fam)] == "sadness"
    nobody = ef.line_face(space, both, ef.Line(2, 0.9, 1.6, None, None), {}, params())
    assert nobody is None  # no attributed speaker and nobody seen speaking


def test_scene_integrates_sources_and_keeps_the_peak(space: em.EmotionSpace) -> None:
    faces = _faces(space, [x / 2 for x in range(0, 20)], "sadness")
    ln = ef.Line(1, 3.0, 6.0, None, None)
    ln.text = ef.text_reading(space, {"grief": 0.9, "neutral": 0.1}, None, "en", 0.9)
    ev = [ef.Event(4.0, 5.0, "crying", 0.6)]
    p = params()
    steps = ef.fuse_steps(space, 12.0, faces, [ln], [], ev, p)
    rs, ctx = ef.scene_sources(space, 0.0, 10.0, steps, [ln], [], ev, None, p)
    assert {r.source for r in rs} == {"face", "text", "events"}
    assert "crying" in ctx.events
    fu = em.fuse(space, rs, ctx)
    assert fu is not None
    view = ef.scene_view(space, fu, 0.0, 10.0, steps, "no provider (P12)")
    assert view["family"] == "sadness" and view["dominant"] == "sadness"
    assert view["nuance"] == "grief"
    assert 0.0 <= view["peak"]["t"] < 10.0
    assert view["visual"] == "no provider (P12)"
    # a visual-mood provider is one more source
    rs2, _ = ef.scene_sources(space, 0.0, 10.0, steps, [ln], [], ev, {"calm": 1.0}, p)
    assert "visual" in {r.source for r in rs2}


# --------------------------------------------------------------------------------------------
# face selection, crops
# --------------------------------------------------------------------------------------------
def test_gate_and_track_rate() -> None:
    n = 8
    det = {
        "t": np.asarray([0.0, 0.25, 0.5, 0.75, 1.0, 1.0, 1.0, 1.0]),
        "height_px": np.asarray([80, 80, 80, 80, 20, 80, 80, 80.0]),
        "blur": np.asarray([50, 50, 50, 50, 50, 5, 50, 50.0]),
        "yaw": np.asarray([0, 0, 0, 0, 0, 0, 80, 0.0]),
        "pitch": np.zeros(n),
        "score": np.full(n, 0.9),
        "quality": np.asarray([0.2, 0.5, 0.3, 0.1, 0.5, 0.5, 0.5, 0.5]),
    }
    track = np.asarray([1, 1, 1, 1, 2, 2, 2, -1])
    gate = fe.Gate(min_height_px=40, min_blur=20, max_yaw_deg=60, max_pitch_deg=40, min_score=0.6)
    sel, counts = fe.select(det, track, gate, track_hz=2.0)
    # track 1: one face per 0.5 s slot, the best of each; the rest fail the gate / are untracked
    assert sel.tolist() == [1, 2]
    assert counts == {"small": 1, "blurred": 1, "profile": 1, "doubtful": 0, "untracked": 1,
                      "rate": 2}  # fmt: skip


def test_face_box_crop_and_softmax() -> None:
    img = np.zeros((100, 200, 3), np.uint8)
    img[20:60, 50:90] = 255
    c = face_box_crop(img, [50, 20, 90, 60])
    assert c.shape == (40, 40, 3) and c.min() == 255
    edge = face_box_crop(img, [180, 80, 240, 140], 1.0)
    assert edge.shape == (20, 20, 3)  # clipped to the frame
    p = softmax(np.asarray([[0.0, 0.0, np.log(2.0)]]))
    assert p.tolist()[0] == pytest.approx([0.25, 0.25, 0.5])


def test_voice_baseline_is_per_speaker() -> None:
    """A voice heard as happy in every line keeps joy only where it is happier than usual;
    another speaker's lines are corrected against their own average, not the first voice's."""

    space = em.get_space()
    always_happy = [{"happy": 0.7, "neutral": 0.3}] * 14 + [{"happy": 0.95, "neutral": 0.05}]
    other = [{"sad": 0.6, "neutral": 0.4}] * 3
    speakers = ["voice:S1"] * 15 + ["voice:S2"] * 3
    out = ef.voice_baseline(space, always_happy + other, speakers)
    assert out[0]["happy"] < 0.7  # the usual line is pulled toward neutral
    assert out[14]["happy"] > out[0]["happy"]  # the happier line stays happier
    # S2 has < baseline_min_n lines: it is corrected by the film's mean, not by S1's alone
    assert out[15]["sad"] > 0.6
    assert sum(out[3].values()) == pytest.approx(1.0, abs=1e-4)


def test_voice_counts_less_in_untrained_languages() -> None:
    space = em.get_space()
    probs = {"happy": 0.95, "neutral": 0.05}
    en = ef.voice_reading(space, probs, None, 1.0, "en")
    ta = ef.voice_reading(space, probs, None, 1.0, "ta")
    assert en is not None and ta is not None
    k = space.mapping.sources["voice"].other_language_reliability
    assert ta.confidence == pytest.approx(en.confidence * k)
    assert ta.detail["language_trained"] is False and en.detail["language_trained"] is True
