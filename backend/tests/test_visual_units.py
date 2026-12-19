"""P12 units (no models, no DB): the tag bank, zero-shot scoring, image measurements, the
cinematography labels, pose energy / sync / fight intensity and the visual-mood hook."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
import pytest
import yaml

from amm.ml import visual as vis
from amm.services import cinematography as cg
from amm.services import pose_energy as pe
from amm.services import visual_tags as vt
from amm.taxonomy.loader import TaxonomyError
from amm.taxonomy.visual_tags import (
    VISUAL_TAGS_FILE,
    VisualTagBank,
    _load,
    load_visual_tags,
)


# --------------------------------------------------------------------------------------------
# tag bank
# --------------------------------------------------------------------------------------------
def test_bank_loads_with_the_groups_the_prompt_asks_for() -> None:
    bank = load_visual_tags()
    assert {
        "location",
        "time_of_day",
        "weather",
        "crowd",
        "vehicles",
        "weapons",
        "action",
        "activity",
        "style",
        "shot_scale",
        "camera_angle",
        "mood",
    } <= set(bank.groups)
    tags = {t for g in bank.groups.values() for t in g.tags}
    for t in (
        "village",
        "city_street",
        "temple",
        "palace",
        "forest",
        "beach",
        "office",
        "house_interior",
        "college",
        "police_station",
        "market",
        "factory",
        "foreign_locale",
        "rain",
        "fire",
        "explosion",
        "slow_motion",
        "vfx_cgi",
        "dance",
        "celebration",
        "religious_ritual",
        "low",
    ):
        assert t in tags, t
    assert bank.label("slow_motion") == "Slow-motion feel"
    assert bank.group_of("rain") == "weather"


def _bank_with(edit: Any) -> VisualTagBank:
    raw = yaml.safe_load(VISUAL_TAGS_FILE.read_text())
    edit(raw)
    return VisualTagBank.model_validate(raw)


def test_bank_rejects_unknown_families_duplicates_and_missing_mood() -> None:
    def bad_family(raw: dict[str, Any]) -> None:
        raw["mood_families"]["joyful"] = {"glee": 1.0}

    def dupe(raw: dict[str, Any]) -> None:
        raw["groups"]["weather"]["tags"]["fire"] = {"label": "x", "prompts": ["fire"]}

    def no_mood(raw: dict[str, Any]) -> None:
        del raw["mood_families"]["calm"]

    for edit in (bad_family, dupe, no_mood):
        with pytest.raises(ValueError):
            _bank_with(edit)


def test_loader_wraps_errors_and_follows_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from amm.taxonomy import visual_tags as mod

    bad = tmp_path / "visual_tags.yaml"
    bad.write_text("version: 1\ngroups: {}\n")
    monkeypatch.setattr(mod, "VISUAL_TAGS_FILE", bad)
    _load.cache_clear()
    with pytest.raises(TaxonomyError):
        load_visual_tags()
    _load.cache_clear()


# --------------------------------------------------------------------------------------------
# zero-shot scoring
# --------------------------------------------------------------------------------------------
def _toy_bank() -> VisualTagBank:
    raw = {
        "version": "0.0.1",
        "groups": {
            "place": {
                "label": "Place",
                "mode": "single",
                "min_share": 0.4,
                "prior_alpha": 0.0,
                "tags": {
                    "temple": {"label": "Temple", "prompts": ["t"]},
                    "office": {"label": "Office", "prompts": ["o"]},
                    "inside": {"label": "Inside", "prompts": ["i"], "fallback": True},
                },
            },
            "act": {
                "label": "Act",
                "mode": "multi",
                "threshold": 0.3,
                "min_z": 0.5,
                "tags": {
                    "fire": {"label": "Fire", "prompts": ["f"]},
                    "rain": {"label": "Rain", "prompts": ["r"]},
                },
            },
            "mood": {
                "label": "Mood",
                "mode": "single",
                "tags": {
                    "joyful": {"label": "J", "prompts": ["j"]},
                    "ordinary": {"label": "O", "prompts": ["o"]},
                },
            },
        },
        "mood_families": {"joyful": {"joy": 1.0}, "ordinary": {"neutral": 1.0}},
        "cues": {
            k: {"weight": 0.1, "families": {"joy": 1.0}}
            for k in (
                "low_key",
                "high_key",
                "warm_saturated",
                "cool_desaturated",
                "hero_shot",
                "high_motion",
            )
        }
        | {"tags": {"fire": {"tension": 1.0}}, "tag_weight": 0.3},
    }
    return VisualTagBank.model_validate(raw)


def test_tag_matrix_and_shot_cosines() -> None:
    T = vt.tag_matrix([np.array([[1.0, 0, 0], [1.0, 0, 0]]), np.array([[0, 2.0, 0]])])
    assert np.allclose(np.linalg.norm(T, axis=1), 1.0)
    emb = np.array([[1.0, 0, 0], [0, 1.0, 0], [0.6, 0.8, 0]], np.float32)
    cos = vt.shot_cosines(emb, np.array([0, 0, 2]), 3, T)
    assert np.allclose(cos[0], [0.5, 0.5])  # mean of the two keyframes
    assert np.isnan(cos[1]).all()  # no keyframes
    assert np.allclose(cos[2], [0.6, 0.8], atol=1e-6)


def test_single_groups_answer_and_fallbacks_are_never_the_answer() -> None:
    bank = _toy_bank()
    space = vt.TagSpace.of(bank)
    n = len(space.tags)
    cos = np.zeros((3, n), np.float32)
    place = space.cols("place")
    cos[0, place] = [0.30, 0.10, 0.10]  # temple clearly
    cos[1, place] = [0.10, 0.10, 0.30]  # the catch-all wins → no answer
    cos[2, :] = np.nan
    res = vt.score_shots(bank, space, cos, scale=50.0, bias=0.0)
    assert res["place"].top == ["temple", None, None]
    rec = vt.shot_record(res, 0)
    assert rec["single"]["place"]["tag"] == "temple" and rec["single"]["place"]["share"] > 0.9
    assert vt.shot_record(res, 2) == {"single": {}, "on": {}}


def test_prior_correction_discounts_a_prompt_that_wins_everywhere() -> None:
    def top_of_last(alpha: float) -> str | None:
        raw = _toy_bank().model_dump()
        raw["groups"]["place"]["prior_alpha"] = alpha
        raw["groups"]["place"]["min_share"] = 0.0
        bank = VisualTagBank.model_validate(raw)
        space = vt.TagSpace.of(bank)
        cos = np.zeros((4, len(space.tags)), np.float32)
        p = space.cols("place")
        for i in range(3):  # "office" well ahead on every other shot of the film
            cos[i, p] = [0.10, 0.16, 0.0]
        cos[3, p] = [0.115, 0.12, 0.0]  # a near tie
        return vt.score_shots(bank, space, cos, scale=50.0, bias=0.0)["place"].top[3]

    assert top_of_last(0.0) == "office"  # raw: the film-wide winner takes the tie
    assert top_of_last(1.0) == "temple"  # corrected: the shot's own lean decides


def test_multi_tags_need_both_probability_and_film_z() -> None:
    bank = _toy_bank()
    space = vt.TagSpace.of(bank)
    cos = np.zeros((6, len(space.tags)), np.float32)
    fire = space.tags.index("fire")
    rain = space.tags.index("rain")
    cos[:, fire] = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.05,
    ]  # one shot stands out, p = sigmoid(50 * 0.05) = 0.92
    cos[:, rain] = 0.05  # high everywhere → z = 0 → never ON
    res = vt.score_shots(bank, space, cos, scale=50.0, bias=0.0)
    on = res["act"].on
    assert on is not None
    assert on[:, 0].tolist() == [False] * 5 + [True]
    assert not on[:, 1].any()
    assert vt.shot_record(res, 5)["on"] == {"fire": pytest.approx(0.924, abs=0.01)}


def test_scene_summary_votes_by_duration() -> None:
    bank = _toy_bank()
    space = vt.TagSpace.of(bank)
    cos = np.zeros((3, len(space.tags)), np.float32)
    p = space.cols("place")
    cos[0, p] = [0.3, 0.1, 0.1]
    cos[1, p] = [0.1, 0.3, 0.1]
    cos[2, p] = [0.1, 0.3, 0.1]
    cos[2, space.tags.index("fire")] = 0.2
    res = vt.score_shots(bank, space, cos, scale=50.0, bias=0.0)
    sm = vt.scene_summary(bank, res, [(0, 10), (10, 12), (12, 14)], (0, 14))
    assert sm["single"]["place"]["tag"] == "temple"  # 10 s of temple beats 4 s of office
    assert sm["single"]["place"]["share"] == pytest.approx(10 / 14, abs=1e-3)
    assert sm["on"] == {"fire": pytest.approx(2 / 14, abs=1e-3)}


def test_text_vectors_are_cached_per_model_and_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from amm.ml import clip
    from amm.stages import visual_tags as stage

    calls: list[list[str]] = []

    class FakeTower:
        scale, bias = 100.0, -10.0

        def __init__(self, *a: Any) -> None:
            pass

        def encode(self, texts: list[str]) -> np.ndarray:
            calls.append(list(texts))
            rng = np.random.default_rng(len(texts))
            e = rng.normal(size=(len(texts), 8)).astype(np.float32)
            return np.asarray(e / np.linalg.norm(e, axis=1, keepdims=True))

        def close(self) -> None:
            pass

    monkeypatch.setattr(clip, "TextTower", FakeTower)
    monkeypatch.setattr(stage, "text_cache_dir", lambda: tmp_path)
    prompts = [["a", "b"], ["c"]]
    T, scale, bias = stage.load_tag_vectors("m/p", prompts, "cpu")
    assert T.shape == (2, 8) and (scale, bias) == (100.0, -10.0)
    T2, _, _ = stage.load_tag_vectors("m/p", prompts, "cpu")
    assert len(calls) == 1 and np.allclose(T, T2)  # the second call is served from disk
    stage.load_tag_vectors("m/p", [["a"], ["c"]], "cpu")
    assert len(calls) == 2  # other prompts → other key


# --------------------------------------------------------------------------------------------
# image measurements
# --------------------------------------------------------------------------------------------
def _texture(w: int = 320, h: int = 180, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    g = cv2.GaussianBlur((rng.random((h * 2, w * 2)) * 255).astype(np.uint8), (0, 0), 3)
    return np.asarray(cv2.resize(g, (w, h)))


def test_flow_recovers_pan_tilt_zoom_and_stillness() -> None:
    base = _texture()
    p = vis.FlowParams()
    h, w = base.shape

    def moved(M: np.ndarray) -> vis.FlowStats:
        cur = cv2.warpAffine(base, M, (w, h), borderMode=cv2.BORDER_REFLECT)
        return vis.flow_stats(vis.farneback(base, cur, p), 1 / 6, p)

    still = moved(np.array([[1, 0, 0], [0, 1, 0]], np.float32))
    pan = moved(np.array([[1, 0, 4], [0, 1, 0]], np.float32))
    tilt = moved(np.array([[1, 0, 0], [0, 1, 4]], np.float32))
    zoom = moved(cv2.getRotationMatrix2D((w / 2, h / 2), 0, 1.04))
    assert still.mag < 1e-3 and still.coverage < 0.01
    assert pan.tx > 0.04 and abs(pan.ty) < 0.01 and abs(pan.zoom) < 0.02
    assert tilt.ty > 0.04 and abs(tilt.tx) < 0.01
    assert zoom.zoom > 0.1 and abs(zoom.tx) < 0.01
    assert pan.resid < pan.mag / 3  # a pure camera move leaves little "subject" motion


def test_colour_measures() -> None:
    orange = np.zeros((90, 160, 3), np.uint8)
    orange[...] = (220, 140, 60)
    blue = np.zeros_like(orange)
    blue[...] = (80, 120, 220)
    assert vis.warmth(orange.reshape(-1, 3).mean(0) / 255) > 0.5
    assert vis.warmth(blue.reshape(-1, 3).mean(0) / 255) < -0.5
    assert vis.warmth(np.array([0.5, 0.5, 0.5])) == pytest.approx(0.0, abs=0.02)
    assert vis.mccamy_cct(np.zeros(3)) is None
    assert vis.mccamy_cct(blue.reshape(-1, 3).mean(0) / 255) is None  # far from the locus
    cct = vis.mccamy_cct(np.array([1.0, 0.85, 0.7]))  # a warm white
    assert cct is not None and 3000 < cct < 5000
    two = orange.copy()
    two[:, 80:] = (20, 20, 20)
    pal = vis.palette(two, 4)
    assert len(pal) == 2 and sum(s for _, s in pal) == pytest.approx(1.0, abs=1e-3)
    assert len(vis.palette(orange, 5)) == 1  # identical centres are merged
    assert vis.colourfulness(orange) > vis.colourfulness(np.full_like(orange, 128))


def test_composition_symmetry_noise() -> None:
    img = np.zeros((180, 320, 3), np.uint8)
    cv2.circle(img, (107, 60), 18, (255, 255, 255), -1)  # on a thirds power point
    x, y, peak = vis.saliency_point(img)
    assert abs(x - 1 / 3) < 0.08 and abs(y - 1 / 3) < 0.1 and peak > 0
    assert vis.thirds_score(1 / 3, 1 / 3) == pytest.approx(1.0)
    assert vis.thirds_score(0.5, 0.5) < 0.1
    assert vis.centre_score(0.5, 0.45) == pytest.approx(1.0)
    sym = np.zeros((180, 320, 3), np.uint8)
    cv2.rectangle(sym, (100, 40), (220, 140), (200, 200, 200), 3)
    assert vis.symmetry(sym) > 0.9 and vis.symmetry(img) < 0.6
    rng = np.random.default_rng(1)
    clean = cv2.cvtColor(_texture(), cv2.COLOR_GRAY2RGB)
    noisy = np.clip(clean + rng.normal(0, 12, clean.shape), 0, 255).astype(np.uint8)
    assert vis.noise_sigma(noisy) > vis.noise_sigma(clean) + 5


# --------------------------------------------------------------------------------------------
# cinematography labels
# --------------------------------------------------------------------------------------------
SP = cg.ScaleParams((0.55, 0.30, 0.18, 0.10, 0.05), 0.7, 0.3)
CP = cg.CameraParams(0.012, 0.03, 0.04, 0.03, 0.01, 2)


def test_shot_scale_from_face_size_then_siglip() -> None:
    assert cg.shot_scale(None, 0.4, 0.9, SP)["label"] == "cu"
    assert cg.shot_scale(None, 0.6, 0.9, SP)["label"] == "ecu"
    assert cg.shot_scale(None, 0.12, 0.9, SP)["label"] == "ms"
    # a face seen in too few samples does not decide; SigLIP does
    r = cg.shot_scale({"ews": 0.8, "ws": 0.2}, 0.4, 0.1, SP)
    assert r["label"] == "ews" and "SigLIP" in r["rationale"]
    # a tiny face: wide or wider, SigLIP picks between them
    assert cg.shot_scale({"ews": 0.9, "ws": 0.1}, 0.02, 1.0, SP)["label"] in ("ws", "ews")
    assert cg.shot_scale(None, None, 0.0, SP)["label"] is None


def _pairs(
    tx: float,
    ty: float = 0.0,
    zoom: float = 0.0,
    n: int = 12,
    jitter: float = 0.0,
    resid: float = 0.002,
) -> np.ndarray:
    rng = np.random.default_rng(0)
    p = np.zeros((n, 6))
    p[:, 1] = tx + rng.normal(0, jitter, n)
    p[:, 2] = ty + rng.normal(0, jitter, n)
    p[:, 3] = zoom
    p[:, 5] = resid
    p[:, 0] = np.hypot(p[:, 1], p[:, 2]) + resid
    return p


def test_camera_motion_classes() -> None:
    assert cg.camera_motion(_pairs(0.0), 0.0, "ms", CP)["label"] == "static"
    assert cg.camera_motion(_pairs(0.08), 0.0, "ms", CP)["label"] == "pan"
    assert cg.camera_motion(_pairs(0.0, 0.08), 0.0, "ms", CP)["label"] == "tilt"
    assert cg.camera_motion(_pairs(0.0, zoom=0.1), 0.0, "ms", CP)["label"] == "zoom_in"
    assert cg.camera_motion(_pairs(0.0, zoom=-0.1), 0.0, "ms", CP)["label"] == "zoom_out"
    assert cg.camera_motion(_pairs(0.0, jitter=0.06), 0.0, "ms", CP)["label"] == "handheld"
    assert cg.camera_motion(_pairs(0.06), 0.05, "ews", CP)["label"] == "drone"
    assert cg.camera_motion(_pairs(0.06), 0.05, "cu", CP)["label"] == "pan"  # not aerial framing
    assert cg.camera_motion(_pairs(0.0, n=1), 0.0, "ms", CP)["label"] == "unknown"
    r = cg.camera_motion(_pairs(0.08), 0.0, "ms", CP)
    assert {"tx", "ty", "zoom", "jitter", "rationale"} <= set(r)


def test_lighting_key_and_grading() -> None:
    lp = cg.LightingParams((0.18, 0.36), (0.3, 0.55), (0.5, 0.65), 0.06)
    assert cg.lighting_key(0.12, 0.7, 0.6, lp)["label"] == "low_key"
    assert cg.lighting_key(0.72, 0.01, 0.4, lp)["label"] == "high_key"
    assert cg.lighting_key(0.4, 0.2, 0.5, lp)["label"] == "mid_key"
    assert cg.lighting_key(0.1, 0.9, 0.05, lp)["label"] != "low_key"  # a flat black frame
    same = cg.grading_consistency([(50, 10, 20)] * 3, [1, 1, 1], 12, 8)
    mixed = cg.grading_consistency([(30, -20, 30), (70, 20, -20)], [1, 1], 12, 8)
    assert same is not None and mixed is not None
    assert same["score"] == pytest.approx(1.0) and mixed["score"] < 0.2
    assert cg.grading_consistency([(50, 0, 0)], [1], 12, 8) is None


def test_slow_motion_and_hero_shot() -> None:
    smp = cg.SlowMoParams((1.5, 3.0), (0.004, 0.02), 0.06, 0.35, 6, 0.6, 0.5)
    steady = _pairs(0.0, resid=0.015)
    fast = _pairs(0.0, resid=0.2)
    slow = cg.slow_motion(3.5, steady, smp)
    assert slow["on"] and slow["flow"] > 0.6
    assert cg.slow_motion(3.5, fast, smp)["flow"] == 0  # real-time action
    assert cg.slow_motion(3.5, fast, smp)["on"]  # the tag alone is enough…
    assert not cg.slow_motion(0.5, steady, smp)["on"]  # …calm, steady flow alone never is
    assert cg.slow_motion(None, np.zeros((0, 6)), smp)["score"] == 0
    hp = cg.HeroParams((0.2, 0.5), (1.5, 3.5), 0.45, 0.3)
    hero = cg.hero_shot(0.7, 0.8, 0.0, 1.0, hp)
    assert hero["on"] and "low angle" in hero["rationale"]
    assert not cg.hero_shot(0.05, 0.9, 4.0, 1.0, hp)["on"]  # eye level is no hero shot
    lone = cg.hero_shot(0.7, 0.0, None, 1.0, hp)  # a lone low-angle figure, nothing else
    assert lone["score"] == pytest.approx(0.3) and not lone["on"]


def test_native_frame_rate_check_vetoes_real_time_motion() -> None:
    smp = cg.SlowMoParams((1.5, 3.0), (0.004, 0.02), 0.06, 0.35, 6, 0.6, 0.5)
    steady = _pairs(0.0, resid=0.015)
    base = cg.slow_motion(3.0, steady, smp)
    assert base["on"]
    over_cranked = cg.slow_motion(3.0, steady, smp, cg.NativeMotion(0.15, 0.08, 36, 24.0))
    assert over_cranked["on"] and over_cranked["score"] == base["score"]
    assert over_cranked["native"]["slow"] == 1.0 and "24 fps" in over_cranked["rationale"]
    # fast limbs between consecutive frames (the splash slide, a punch) → real time
    fast = cg.slow_motion(3.0, steady, smp, cg.NativeMotion(0.6, 0.1, 36, 24.0))
    assert not fast["on"] and fast["score"] == pytest.approx(0.2 * base["score"], abs=1e-3)
    # slow on average but jerky (dancing seen from 1/6 s apart) → real time too
    assert not cg.slow_motion(3.0, steady, smp, cg.NativeMotion(0.16, 0.58, 36, 24.0))["on"]


def test_native_motion_reads_speed_and_jitter() -> None:
    p = vis.FlowParams()
    base = _texture(256, 144, seed=3)

    def clip(step: float, n: int = 10) -> np.ndarray:
        """A textured patch moving `step` px per frame over a still background."""
        out = []
        for k in range(n):
            f = base.copy()
            M = np.array([[1, 0, step * k], [0, 1, 0]], np.float32)
            patch = cv2.warpAffine(base, M, (256, 144), borderMode=cv2.BORDER_REFLECT)
            f[40:110, 60:200] = patch[40:110, 60:200]
            out.append(f)
        return np.asarray(out)

    slow = vis.native_motion(clip(0.5), 24.0, p)
    fast = vis.native_motion(clip(4.0), 24.0, p)
    assert slow is not None and fast is not None
    assert fast[0] > 4 * slow[0]  # speed scales with the per-frame step
    assert slow[1] < 0.3  # even motion: low jitter
    assert vis.native_motion(clip(1.0, n=3), 24.0, p) is None  # too few frames


def test_hero_needs_someone_on_screen() -> None:
    hp = cg.HeroParams((0.2, 0.5), (1.5, 3.5), 0.45, 0.3)
    assert cg.hero_shot(0.7, 0.9, 3.0, 1.0, hp)["on"]
    empty = cg.hero_shot(0.7, 0.9, 3.0, 1.0, hp, person=False)  # a low-angle slow-mo gate
    assert not empty["on"] and empty["score"] == 0.0 and empty["person"] is False
    assert "no person" in empty["rationale"]


def test_cut_rate_series() -> None:
    starts = [0.0, *np.arange(60, 90, 2.0)]  # 15 cuts in 30 s around the middle
    t, rate = cg.cut_rate(starts, 150.0, 1.0, 5.0)
    assert len(t) == 150
    assert rate[75] > 20 and rate[10] < 1 and rate[140] < 1
    assert rate.sum() / 60 == pytest.approx(15, rel=0.05)  # the area is the number of cuts
    t2, r2 = cg.cut_rate([0.0, 3.0, 9.0], 28.0, 1.0, 15.0)  # kernel longer than the clip
    assert len(t2) == len(r2) == 28 and r2.max() > 0


def test_mood_vector_and_scene_mood() -> None:
    v = cg.mood_vector(
        {"joyful": 0.6, "ordinary": 0.4},
        {"joyful": {"joy": 1.0}, "ordinary": {"neutral": 1.0}},
        {"low_key": 1.0},
        {"low_key": (0.5, {"fear": 1.0})},
        ["fire"],
        {"fire": {"tension": 1.0}},
        0.3,
    )
    assert sum(v.values()) == pytest.approx(1.0, abs=1e-3)
    assert v["joy"] > v["neutral"] and v["fear"] > 0 and v["tension"] > 0
    sm = cg.scene_mood([(0, 10), (10, 20)], [{"joy": 1.0}, {"fear": 1.0}], (5, 20))
    assert sm is not None and set(sm) == {"joy", "fear"}
    assert sm["joy"] == pytest.approx(1 / 3, abs=1e-3)
    assert sm["fear"] == pytest.approx(2 / 3, abs=1e-3)
    assert cg.scene_mood([(0, 1)], [{"joy": 1.0}], (5, 6)) is None


def test_briefs() -> None:
    b = cg.shot_brief(
        {"single": {"location": {"tag": "temple"}}, "on": {"fire": 0.02, "rain": 0.05}},
        {
            "scale": {"label": "cu"},
            "hero": {"score": 0.6, "on": True},
            "color": {"palette": [{"hex": "#000000"}]},
        },
    )
    assert b is not None
    assert b["tags"] == {"location": "temple"} and b["on"] == ["rain", "fire"]
    assert b["scale"] == "cu" and b["hero_on"] and b["palette"] == ["#000000"]
    assert cg.shot_brief({}, {}) is None
    assert cg.scene_brief({"mood": {"joy": 0.2, "fear": 0.5}})["mood"] == "fear"  # type: ignore[index]


# --------------------------------------------------------------------------------------------
# pose
# --------------------------------------------------------------------------------------------
def _person(dx: float = 0.0, arm_up: bool = False, mirror: bool = False) -> np.ndarray:
    """A stick figure, 17 COCO keypoints in a 0.2-wide, 0.6-tall box from x = 0.4 + dx."""
    k = np.zeros((17, 3))
    k[:, 2] = 0.9
    cx = 0.5 + dx
    pts = {
        0: (cx, 0.25),
        1: (cx - 0.01, 0.24),
        2: (cx + 0.01, 0.24),
        3: (cx - 0.02, 0.25),
        4: (cx + 0.02, 0.25),
        5: (cx - 0.05, 0.35),
        6: (cx + 0.05, 0.35),
        7: (cx - 0.08, 0.45),
        8: (cx + 0.08, 0.45),
        9: (cx - 0.09, 0.55),
        10: (cx + 0.09, 0.55),
        11: (cx - 0.04, 0.6),
        12: (cx + 0.04, 0.6),
        13: (cx - 0.04, 0.72),
        14: (cx + 0.04, 0.72),
        15: (cx - 0.04, 0.85),
        16: (cx + 0.04, 0.85),
    }
    if arm_up:
        side = 10 if mirror else 9
        pts[side] = (pts[side][0], 0.2)
        pts[side - 2] = (pts[side - 2][0], 0.3)
    for i, (x, y) in pts.items():
        k[i, :2] = (x, y)
    return k


def _sample(t: float, people: list[np.ndarray]) -> pe.Sample:
    boxes = np.array([[p[:, 0].min() - 0.02, 0.2, p[:, 0].max() + 0.02, 0.86] for p in people])
    return pe.Sample(t, boxes.reshape(-1, 4), np.asarray(people).reshape(-1, 17, 3))


def test_pose_similarity_is_mirror_invariant() -> None:
    a = pe.limb_angles(_person(arm_up=True), 0.3)
    b = pe.limb_angles(_person(arm_up=True, mirror=True), 0.3)
    c = pe.limb_angles(_person(), 0.3)
    assert np.isfinite(a).sum() == 8
    s_ab, s_ac = pe.pose_similarity(a, b), pe.pose_similarity(a, c)
    assert s_ab is not None and s_ac is not None
    assert s_ab == pytest.approx(1.0, abs=1e-6) and s_ac < s_ab
    low = _person()
    low[:, 2] = 0.1
    assert pe.pose_similarity(pe.limb_angles(low, 0.3), a) is None


def test_matching_speed_sync_and_spans() -> None:
    s0 = _sample(0.0, [_person(-0.25), _person(0.25)])
    s1 = _sample(0.25, [_person(0.26, arm_up=True), _person(-0.24, arm_up=True, mirror=True)])
    nid = pe.match(None, s0, 0.3, 0)
    assert s0.ids == [0, 1] and nid == 2
    pe.match(s0, s1, 0.3, nid)
    assert s1.ids == [1, 0]  # people swapped order in the detector output, ids follow boxes
    m = pe.sample_metrics(s0, s1, 0.3)
    assert m.people == 2 and m.speed is not None and m.speed > 0
    assert m.sync == pytest.approx(1.0, abs=1e-6)  # same move, mirrored
    assert m.strike is not None and m.proximity is not None and m.proximity < 0.5
    song = pe.span_summary("song", 0, 10, [m, m], 1.5, 2)
    assert song["sync"] == pytest.approx(1.0) and 0 < song["energy"] < 1 and "rationale" in song
    fight = pe.span_summary("fight", 0, 10, [m, m], 1.5, 2, audio_events=3)
    assert 0 < fight["intensity"] <= 1 and fight["audio_events"] == 3
    assert pe.join_spans([(10, 11), (14, 15), (40, 41)], 6, 1, 4, 100) == [(9.0, 16.0)]


# --------------------------------------------------------------------------------------------
# the P11 hook
# --------------------------------------------------------------------------------------------
def test_visual_mood_provider_is_registered_and_reads_the_mood_file(tmp_path: Path) -> None:
    import amm.stages  # noqa: F401  (registers the provider)
    from amm.services.emotion_fusion import visual_providers

    fn = visual_providers()["cinematography"]
    (tmp_path / "visual").mkdir()
    (tmp_path / "visual" / "mood.json").write_text(
        json.dumps({"spans": [[0, 10], [10, 20]], "vectors": [{"joy": 1.0}, {"heroism": 1.0}]})
    )
    ctx = SimpleNamespace(
        upstream={"cinematography": {"mood": "visual/mood.json"}}, path=lambda rel: tmp_path / rel
    )
    got = fn(ctx, [(0, 10), (5, 20), (30, 40)])
    assert got[0] == {"joy": 1.0}
    assert got[1] is not None and got[1]["heroism"] == pytest.approx(2 / 3, abs=1e-3)
    assert got[2] is None
    assert fn(SimpleNamespace(upstream={}, path=lambda rel: tmp_path / rel), [(0, 1)]) == [None]


def test_emotion_fusion_depends_on_cinematography() -> None:
    from amm.pipeline import default_registry

    reg = default_registry()
    assert "cinematography" in reg.get("emotion_fusion").depends_on
    order = reg.plan(["emotion_fusion"])
    assert (
        order.index("visual_tags") < order.index("cinematography") < order.index("emotion_fusion")
    )
