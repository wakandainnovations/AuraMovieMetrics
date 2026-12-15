"""P05 pure logic: boundary post-processing, the TransNetV2 rewrite, frame measurements, scene
grouping (signals, selection, hooks, refiners, human edits), credits regions and evaluation."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from amm.services import scenes as sc
from amm.services.evaluation import (
    LabelError,
    LabelPoint,
    LabelRegion,
    load_labels,
    parse_time,
    region_iou,
    score_boundaries,
)
from amm.services.shot_boundaries import (
    Boundary,
    boundaries_from_cuts,
    boundaries_from_predictions,
    shots_from_boundaries,
    transition_runs,
)


# --------------------------------------------------------------------------------------------
# Shot boundaries
# --------------------------------------------------------------------------------------------
def _bp(prob: np.ndarray, luma: np.ndarray | None = None, many: np.ndarray | None = None,
        **kw: Any) -> list[Boundary]:  # fmt: skip
    args: dict[str, Any] = {"threshold": 0.5, "gradual_min_frames": 3, "fade_luma": 0.1,
                            "max_black_frames": 25} | kw  # fmt: skip
    return boundaries_from_predictions(prob, luma, many=many, **args)


def test_transition_runs() -> None:
    p = np.array([0, 0.9, 0.8, 0, 0, 0.6, 0, 0.7])
    assert transition_runs(p, 0.5) == [(1, 2), (5, 5), (7, 7)]
    assert transition_runs(np.zeros(5), 0.5) == []


def test_cut_dissolve_and_fade() -> None:
    n = 200
    prob, many, luma = np.zeros(n), np.zeros(n), np.full(n, 0.4)
    prob[49] = 0.99  # hard cut: new shot starts at 50
    many[49] = 0.9
    prob[100:102] = 0.8  # dissolve: many-hot covers 90..113
    many[90:114] = 0.95
    prob[150] = 0.7  # fade in from a black hold 140..145
    many[146:160] = 0.9
    luma[140:146] = 0.0
    luma[146:152] = 0.05
    b = _bp(prob, luma, many)
    # the fade's boundary is the middle of its dark stretch (140..151 below fade_luma)
    assert [(x.frame, x.kind) for x in b] == [(50, "cut"), (102, "dissolve"), (146, "fade")]
    assert b[1].span == (90, 113) and b[2].span == (140, 159)
    assert b[0].confidence == pytest.approx(0.99)


def test_hard_cut_next_to_black_stays_a_cut() -> None:
    """A title card (white text on black) or a night scene must not drag a cut into a 'fade'."""
    n = 120
    prob, many, luma = np.zeros(n), np.zeros(n), np.full(n, 0.01)
    luma[60:] = 0.5
    prob[59] = 0.99
    many[59] = 0.99
    assert [(x.frame, x.kind) for x in _bp(prob, luma, many)] == [(60, "cut")]


def test_transitions_whose_extents_touch_merge() -> None:
    n = 120
    prob, many = np.zeros(n), np.zeros(n)
    prob[[40, 50]] = 0.9  # the single head peaks twice inside one dissolve
    many[35:56] = 0.9
    b = _bp(prob, None, many)
    assert len(b) == 1 and b[0].kind == "dissolve" and b[0].span == (35, 55)


def test_many_hot_finds_slow_dissolves_the_single_head_misses() -> None:
    n = 200
    prob, many, luma = np.zeros(n), np.zeros(n), np.full(n, 0.4)
    prob[100:110] = 0.3  # below threshold all through a slow dissolve
    many[90:120] = 0.7
    many[150:155] = 0.9  # too short to count on its own
    assert _bp(prob, luma, many) == []
    b = _bp(prob, luma, many, many_detect_peak=0.6, many_detect_min_frames=8)
    assert [(x.frame, x.kind, x.span) for x in b] == [(105, "dissolve", (90, 119))]
    assert b[0].confidence == pytest.approx(0.7)
    prob[100] = 0.9  # a single-head detection inside: it owns the run, no duplicate
    b = _bp(prob, luma, many, many_detect_peak=0.6, many_detect_min_frames=8)
    assert len(b) == 1 and b[0].confidence == pytest.approx(0.9)


def test_shots_are_contiguous_and_short_ones_merge_across_the_weaker_edge() -> None:
    bs = [Boundary(50, "cut", (49, 49), 0.9), Boundary(53, "cut", (52, 52), 0.6),
          Boundary(120, "dissolve", (110, 129), 0.8)]  # fmt: skip
    shots = shots_from_boundaries(bs, 200, 25.0, min_shot_s=0.3)  # 3-frame shot 50..53 merges
    assert [(s.start_f, s.end_f) for s in shots] == [(0, 50), (50, 120), (120, 200)]
    assert [s.transition_in for s in shots] == ["start", "cut", "dissolve"]
    assert shots[2].transition_s == pytest.approx(20 / 25)
    assert shots[1].start_s == 2.0 and shots[-1].end_s == 8.0
    assert shots_from_boundaries([], 10, 25.0, 0.3)[0].transition_in == "start"
    assert shots_from_boundaries([], 0, 25.0, 0.3) == []
    assert [b.frame for b in boundaries_from_cuts([0, 30, 30, 10, 99], 50)] == [10, 30]


# --------------------------------------------------------------------------------------------
# TransNetV2 rewrite
# --------------------------------------------------------------------------------------------
def test_fast_convs_match_the_reference_and_streaming_is_chunk_invariant() -> None:
    torch = pytest.importorskip("torch")
    from amm.ml.transnet import ShotBoundaryModel

    rng = np.random.default_rng(0)
    # a "video": three flat-colour shots with noise, so there are real cuts to find
    frames = np.concatenate([
        np.clip(rng.normal(c, 8, (70, 27, 48, 3)), 0, 255).astype(np.uint8)
        for c in (40, 200, 120)
    ])  # fmt: skip
    ref = ShotBoundaryModel(device="cpu", fast=False)
    fast = ShotBoundaryModel(device="cpu", fast=True)
    with torch.inference_mode():
        x = torch.from_numpy(frames[:100].copy())[None]
        a, _ = ref.model.predict_raw(x)
        b, _ = fast.model.predict_raw(x)
    assert float((a - b).abs().max()) < 1e-4
    s1, m1 = fast.predict_stream(iter([frames]), batch=1)
    s2, m2 = fast.predict_stream(iter(np.array_split(frames, 7)), batch=3)
    assert (
        len(s1) == len(frames) and np.allclose(s1, s2, atol=1e-5) and np.allclose(m1, m2, atol=1e-5)
    )
    assert {int(np.argmax(s1[60:80])) + 60, int(np.argmax(s1[130:150])) + 130} <= {69, 70, 139, 140}
    with pytest.raises(ValueError):
        ShotBoundaryModel(device="mps", fast=False)


def test_device_resolution() -> None:
    from amm.ml.device import mps_usable, resolve_device

    assert resolve_device("cpu") == "cpu"
    assert resolve_device("auto") in ("cpu", "mps")
    assert isinstance(mps_usable(), bool)


# --------------------------------------------------------------------------------------------
# Frame measurements
# --------------------------------------------------------------------------------------------
def _card(lines: list[str], size: tuple[int, int] = (640, 360), y0: int = 60) -> np.ndarray:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=22)
    for i, line in enumerate(lines):
        d.text((120, y0 + 34 * i), line, fill=(240, 240, 240), font=font)
    return np.asarray(img)


def test_text_lines_find_credits_not_flat_frames_or_noise() -> None:
    from amm.ml.frames import TextParams, text_lines, to_gray

    p = TextParams()
    density, lines = text_lines(to_gray(_card(["Directed by", "A. N. Example", "Music by"])), p)
    assert lines >= 3 and density > 0.01
    assert text_lines(np.zeros((360, 640), np.uint8), p) == (0.0, 0)
    noise = np.random.default_rng(1).integers(0, 255, (360, 640), dtype=np.uint8)
    assert text_lines(noise, p)[0] < 0.005


def test_persistent_text_masks_a_channel_logo_but_not_credits() -> None:
    from PIL import Image, ImageDraw, ImageFont

    from amm.ml.frames import TextParams, persistent_text, text_lines, to_gray

    p = TextParams()
    font = ImageFont.load_default(size=18)
    rng = np.random.default_rng(3)

    def frame(logo: bool, credit: str | None) -> np.ndarray:
        img = Image.fromarray(rng.integers(30, 60, (360, 640, 3), dtype=np.uint8))
        d = ImageDraw.Draw(img)
        if logo:
            d.text((520, 170), "Channel TV", fill=(200, 200, 200), font=font)
        if credit:
            d.text((200, 200), credit, fill=(240, 240, 240), font=font)
        return to_gray(np.asarray(img))

    film = [frame(i % 5 != 0, "Directed by A. N. Example" if i < 3 else None) for i in range(40)]
    mask = persistent_text(film, p, min_share=0.3)
    assert mask.any()
    ys, xs = np.nonzero(mask)
    assert xs.min() >= 0.75 * mask.shape[1] and 0.4 * mask.shape[0] <= ys.min()  # the logo only
    story = frame(True, None)
    assert text_lines(story, p)[1] == 1 and text_lines(story, p, mask) == (0.0, 0)
    card = frame(True, "Directed by A. N. Example")
    density, lines = text_lines(card, p, mask)
    assert lines == 1 and density > 0.005  # the credit line still counts
    assert not persistent_text(film[:5], p, 0.3).any()  # too few frames to tell


def test_scroll_tracker_measures_upward_roll() -> None:
    from amm.ml.frames import ScrollTracker, to_gray

    tall = _card([f"Name {i}" for i in range(30)], (640, 1400), 0)
    st = ScrollTracker(320, 0.2)
    shifts = [st.update(to_gray(tall[y : y + 360])) for y in (0, 24, 48, 72)]
    dys = [s[0] for s in shifts[1:]]
    assert all(d == pytest.approx(24 / 360, abs=0.01) for d in dys), shifts
    assert all(abs(s[1]) < 0.005 for s in shifts[1:])
    st.reset()
    assert st.update(to_gray(tall[:360])) == (0.0, 0.0, 0.0)


# --------------------------------------------------------------------------------------------
# Scenes
# --------------------------------------------------------------------------------------------
def _shots(n: int, dur: float = 4.0, **kw: Any) -> list[dict[str, Any]]:
    return [
        {"idx": i, "start_s": i * dur, "end_s": (i + 1) * dur, "stats": {"luma": 0.4},
         "transition_in": "start" if i == 0 else "cut"} | kw
        for i in range(n)
    ]  # fmt: skip


def _cfg(**kw: Any) -> sc.ScenesConfig:
    base: dict[str, Any] = {
        "weights": {"visual": 0.6, "transition": 0.25, "audio": 0.25, "transcript": 0.25},
        "link_window": 4, "link_window_s": 90.0, "visual_q_lo": 0.5, "visual_q_hi": 0.97,
        "transition_scores": {"cut": 0.0, "dissolve": 0.6, "fade": 1.0, "dark_gap": 0.8},
        "dark_gap_luma": 0.08, "threshold": 0.5, "min_scene_s": 8.0, "max_scene_s": 420.0,
        "credits_force_boundaries": True, "snap_s": 1.0, "refiners": [],
    }  # fmt: skip
    return sc.ScenesConfig(**(base | kw))


def _groups(sizes: list[int], dim: int = 16, seed: int = 0, abab: bool = False) -> np.ndarray:
    """Normalised embeddings: one cluster per scene; `abab` alternates two angles per scene."""
    rng = np.random.default_rng(seed)
    out = []
    for size in sizes:
        centres = rng.normal(size=(2, dim))
        for j in range(size):
            v = centres[j % 2 if abab else 0] + 0.15 * rng.normal(size=dim)
            out.append(v / np.linalg.norm(v))
    return np.asarray(out, dtype=np.float32)


def _inp(shots: list[dict[str, Any]], emb: np.ndarray | None, tmp: Path,
         regions: list[dict[str, Any]] | None = None, upstream: dict[str, Any] | None = None
         ) -> sc.SceneInputs:  # fmt: skip
    return sc.SceneInputs(shots, emb, regions or [], upstream or {}, tmp,
                          float(shots[-1]["end_s"]))  # fmt: skip


def test_link_similarity_bridges_shot_reverse_shot() -> None:
    emb = _groups([8], abab=True)  # A B A B …: adjacent shots differ, but A links to A
    starts = np.arange(8) * 4.0
    sim = sc.link_similarity(emb, starts, starts + 4, window=4, window_s=90)
    adjacent = [float(emb[i] @ emb[i + 1]) for i in range(7)]
    assert all(s > a + 0.3 for s, a in zip(sim, adjacent, strict=True))


def test_plan_finds_scene_changes_and_explains_them(tmp_path: Path) -> None:
    shots = _shots(15)
    emb = _groups([5, 4, 6], abab=True)
    plan = sc.plan_scenes(_inp(shots, emb, tmp_path), _cfg())
    assert [c.t for c in plan.chosen] == [20.0, 36.0]
    assert all(c.source == "auto" and "visual" in c.rationale for c in plan.chosen)
    assert set(plan.unavailable) == {"audio", "transcript"}
    assert "P06" in plan.unavailable["audio"] and "P07" in plan.unavailable["transcript"]
    assert set(plan.weights) == {"visual", "transition"}
    rows = sc.build_scenes(plan.chosen, shots, plan.duration, [])
    assert [(r.start_s, r.end_s) for r in rows] == [(0.0, 20.0), (20.0, 36.0), (36.0, 60.0)]
    assert rows[1].shot_idx == [5, 6, 7, 8] and rows[0].confidence == 1.0
    assert sc.ScenePlan.from_json(plan.to_json()) == plan


def test_selection_respects_min_max_and_forced() -> None:
    bounds = np.arange(1, 30) * 10.0
    scores = np.zeros(29)
    scores[[0, 1, 14]] = [0.9, 0.95, 0.6]  # 10 s and 20 s compete under min 15 s
    out = sc.select_boundaries(bounds, scores, 300.0, [250.0], 0.5, 15.0, 120.0)
    times = [t for t, _ in out]
    assert 20.0 in times and 10.0 not in times and 150.0 in times and 250.0 in times
    assert dict(out)[250.0] == "forced"
    edges = [0.0, *times, 300.0]
    assert max(b - a for a, b in itertools.pairwise(edges)) <= 120.0
    assert "max_split" in dict(out).values()


def test_transition_signal_and_credits_regions_force_boundaries(tmp_path: Path) -> None:
    shots = _shots(12)
    shots[6]["transition_in"] = "fade"
    shots[9]["stats"] = {"luma": 0.01}  # a black gap shot
    emb = _groups([12])  # one visual cluster: only transitions/regions can split it
    regions = [{"kind": "end_credits", "start_s": 40.3, "end_s": 48.0}]
    plan = sc.plan_scenes(_inp(shots, emb, tmp_path, regions), _cfg(weights={"transition": 1.0}))
    by_t = {c.t: c for c in plan.chosen}
    assert by_t[24.0].source == "auto" and "transition 1.00" in by_t[24.0].rationale
    assert by_t[40.0].source == "region" and "end credits" in by_t[40.0].rationale
    rows = sc.build_scenes(plan.chosen, shots, plan.duration, regions)
    assert rows[-1].region == "end_credits" and rows[-1].start_s == 40.0


def test_feature_hooks_pick_up_scene_features(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    shots = _shots(12)
    t = np.arange(0, 48, 1.0)
    feat = np.where(t < 24, 1.0, 0.0)  # an audio change at 24 s
    (tmp_path / "audio").mkdir()
    pq.write_table(pa.table({"t": t, "a": feat, "b": 1 - feat}), tmp_path / "audio" / "f.parquet")
    up = {"audio_x": {"scene_features": {"audio": "audio/f.parquet"}}}
    plan = sc.plan_scenes(_inp(shots, _groups([12]), tmp_path, upstream=up),
                          _cfg(weights={"audio": 1.0}))  # fmt: skip
    assert "audio" in plan.weights and "audio" not in plan.unavailable
    assert [c.t for c in plan.chosen] == [24.0]
    d = sc.window_discontinuity(t, np.stack([feat, 1 - feat], 1), np.array([10.0, 24.0]), 5.0)
    assert d[0] == 0.0 and d[1] == pytest.approx(1.0)


def test_refiners_are_an_extension_point(tmp_path: Path) -> None:
    shots = _shots(15)

    @sc.scene_refiner("test_drop_all")
    def drop(plan: sc.ScenePlan, inp: sc.SceneInputs, cfg: sc.ScenesConfig) -> sc.ScenePlan:
        plan.chosen = [sc.Choice(30.0, 0.7, "refined:test_drop_all", "LLM: one long scene", {}, 7)]
        return plan

    try:
        plan = sc.plan_scenes(_inp(shots, _groups([5, 4, 6]), tmp_path),
                              _cfg(refiners=["test_drop_all"]))  # fmt: skip
        assert [c.t for c in plan.chosen] == [30.0]
        rows = sc.build_scenes(plan.chosen, shots, plan.duration, [])
        assert rows[1].source == "refined"
        with pytest.raises(ValueError, match="unknown scene refiner"):
            sc.plan_scenes(_inp(shots, None, tmp_path), _cfg(refiners=["nope"]))
    finally:
        sc.REFINERS.pop("test_drop_all", None)


def test_human_edits_split_snap_merge_and_win(tmp_path: Path) -> None:
    shots = _shots(15)
    plan = sc.plan_scenes(_inp(shots, _groups([5, 4, 6]), tmp_path), _cfg())
    edits = [
        sc.Edit(1, "split", 8.6),  # snaps to the 8 s shot boundary (0.6 s away)
        sc.Edit(2, "split", 50.0),  # mid-shot: the 48/52 s boundaries are 2 s away, beyond snap
        sc.Edit(3, "merge", 20.3),  # removes the 20 s auto boundary
        sc.Edit(4, "merge", 2.0),  # nothing near → not applied
    ]
    choices, outcomes = sc.apply_edits(plan, edits)
    assert [c.t for c in choices] == [8.0, 36.0, 50.0]
    assert [(o.applied_s, o.snapped) for o in outcomes] == [
        (8.0, True),
        (50.0, False),
        (20.0, True),
        (None, False),
    ]
    assert choices[0].source == "human" and choices[0].shot_idx == 2
    assert "inside a shot" in choices[2].rationale
    rows = sc.build_scenes(choices, shots, plan.duration, [])
    assert [r.source for r in rows] == ["auto", "human", "auto", "human"]
    assert rows[2].shot_idx == [9, 10, 11, 12]  # 36-50 s: shot 12 (48-52) is in both scenes
    assert rows[3].shot_idx == [12, 13, 14]


# --------------------------------------------------------------------------------------------
# Credits regions
# --------------------------------------------------------------------------------------------
def _samples(duration: float, fps: float = 4.0) -> dict[str, np.ndarray]:
    t = np.arange(0, duration, 1 / fps)
    z = np.zeros_like(t)
    return {"t": t, "luma": z + 0.4, "dark_frac": z + 0.1, "text_density": z + 0.001,
            "text_lines": z.copy(), "scroll_dy": z.copy(), "scroll_dx": z.copy(),
            "scroll_response": z.copy(), "saturation": z + 0.3, "sharpness": z + 100,
            "luma_std": z + 0.2}  # fmt: skip


def _credits_cfg() -> Any:
    from amm.pipeline.profiles import load_pipeline_config
    from amm.stages.credit_regions import CreditRegionsConfig

    raw = load_pipeline_config().raw_stage_config("credit_regions", "standard")
    return CreditRegionsConfig(**raw)


def test_credits_end_roll_and_title_card() -> None:
    from amm.stages.credit_regions import detect_regions

    s = _samples(600.0)
    t = s["t"]
    title = (t >= 30) & (t < 34)  # big text on black
    s["text_density"][title], s["dark_frac"][title], s["text_lines"][title] = 0.03, 0.95, 1
    roll = t >= 540  # rolling credits over picture to the end
    s["scroll_dy"][roll], s["text_density"][roll], s["text_lines"][roll] = 0.0375, 0.006, 6
    tilt = (t >= 200) & (t < 206)  # a camera tilt: vertical motion but no text
    s["scroll_dy"][tilt] = 0.05
    out = detect_regions(s, 4.0, 600.0, [30.0, 34.0, 200.0, 206.0, 540.25], _credits_cfg())
    kinds = {r.kind: r for r in out}
    assert set(kinds) == {"title_card", "end_credits"}, out
    assert kinds["title_card"].start_s == 30.0 and kinds["title_card"].end_s == 34.0
    end = kinds["end_credits"]
    assert end.start_s == pytest.approx(540.25) and end.end_s == 600.0  # snapped to the shot
    assert end.data["rolling_share"] > 0.9 and end.confidence > 0.9


def test_credits_opening_cards_and_nothing_on_plain_story() -> None:
    from amm.stages.credit_regions import detect_regions

    cfg = _credits_cfg()
    assert detect_regions(_samples(600.0), 4.0, 600.0, [], cfg) == []
    s = _samples(600.0)
    t = s["t"]
    for a in (10, 25, 40, 55):  # four 5 s name cards on black, 10 s apart
        m = (t >= a) & (t < a + 5)
        s["text_density"][m], s["dark_frac"][m], s["text_lines"][m] = 0.01, 0.9, 2
    m = (t >= 70) & (t < 75)  # the title: bigger letters, one line
    s["text_density"][m], s["dark_frac"][m], s["text_lines"][m] = 0.04, 0.9, 1
    kinds = {r.kind: r for r in detect_regions(s, 4.0, 600.0, [], cfg)}
    assert kinds["opening_credits"].start_s == 10.0 and kinds["opening_credits"].end_s == 75.0
    assert kinds["title_card"].start_s == 70.0 and kinds["title_card"].confidence < 0.9


def test_credits_over_picture_without_a_title_card() -> None:
    # Sintel: names fade in over the opening landscape; the title comes at the end of the film
    from amm.stages.credit_regions import detect_regions

    s = _samples(900.0)
    t = s["t"]
    for a, b, dens in ((4, 10, 0.026), (16, 20, 0.014), (26, 30, 0.014)):  # gaps > max_gap_s
        m = (t >= a) & (t < b)
        s["text_density"][m], s["dark_frac"][m], s["text_lines"][m] = dens, 0.0, 2
    kinds = {r.kind: r for r in detect_regions(s, 4.0, 900.0, [], _credits_cfg())}
    assert set(kinds) == {"opening_credits"}, kinds
    assert kinds["opening_credits"].start_s == 4.0


def test_opening_credits_cut_off_by_the_head_window_are_flagged() -> None:
    # story frames that look like text keep the chain going to the end of the search window
    from amm.stages.credit_regions import detect_regions

    cfg = _credits_cfg()
    s = _samples(4000.0)
    t = s["t"]
    for a in range(10, 700, 20):  # text-ish runs every 20 s, well past the 600 s head window
        m = (t >= a) & (t < a + 8)
        s["text_density"][m], s["dark_frac"][m], s["text_lines"][m] = 0.01, 0.9, 4
    op = {r.kind: r for r in detect_regions(s, 4.0, 4000.0, [], cfg)}["opening_credits"]
    assert op.end_s == pytest.approx(598.0) and op.data["window_end"] == 600.0
    assert op.confidence <= 0.5
    # credits that stop well inside the window are not flagged
    s["text_density"][t >= 200], s["text_lines"][t >= 200] = 0.001, 0
    op = {r.kind: r for r in detect_regions(s, 4.0, 4000.0, [], cfg)}["opening_credits"]
    assert op.end_s == pytest.approx(198.0) and "window_end" not in op.data
    assert op.confidence > 0.5


# --------------------------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------------------------
def test_parse_time_forms() -> None:
    assert parse_time(12.5) == 12.5
    assert parse_time("1:02.5") == 62.5
    assert parse_time("1:00:02.25") == 3602.25
    assert parse_time("0:00:01:12", fps=24) == 1.5
    with pytest.raises(LabelError):
        parse_time("0:00:01:12")
    with pytest.raises(LabelError):
        parse_time("soon")


def test_score_boundaries_one_to_one_with_spans_and_ignore() -> None:
    truth = [LabelPoint(10, 10, 10), LabelPoint(20, 19, 21, "dissolve"), LabelPoint(50, 50, 50)]
    r = score_boundaries([9.6, 10.3, 21.8, 80.0, 50.2], truth, 1.0, ignore=[(79, 81)])
    assert (r.tp, r.n_pred, r.n_true) == (3, 4, 3)
    assert r.precision == 0.75 and r.recall == 1.0
    assert r.matches == [(10.3, 10.0), (21.8, 20.0), (50.2, 50.0)]
    assert r.false_positives == [9.6] and r.misses == []
    empty = score_boundaries([], [], 1.0)
    assert empty.precision == empty.recall == 1.0


def test_label_file_format(tmp_path: Path) -> None:
    good = Path(__file__).parent / "fixtures" / "labels" / "cuts.boundaries.yaml"
    lab = load_labels(good)
    assert lab.tolerance_s == 1.0 and lab.shots and lab.shots[2].kind == "dissolve"
    assert lab.shots[2].lo == 11.0 and lab.regions and lab.regions[1].kind == "end_credits"
    bad = tmp_path / "bad.yaml"
    bad.write_text("format: something-else\nshots: [1]\n")
    with pytest.raises(LabelError, match="format"):
        load_labels(bad)
    bad.write_text("format: amm-boundaries/1\nshots: [{t: 5, span: [6, 7]}]\n")
    with pytest.raises(LabelError, match="outside its span"):
        load_labels(bad)
    iou = region_iou([LabelRegion("end_credits", 20, 28)], [LabelRegion("end_credits", 21, 28)])
    assert iou["end_credits@21"]["iou"] == pytest.approx(7 / 8, abs=1e-3)


def test_sintel_trailer_label_file_parses() -> None:
    lab = load_labels(
        Path(__file__).parent / "fixtures" / "labels" / "sintel_trailer.boundaries.yaml"
    )
    assert lab.shots and len(lab.shots) > 10
    assert all(0 < p.t < float(lab.media["duration_s"]) for p in lab.shots)


# --------------------------------------------------------------------------------------------
# SigLIP (only when the weights are already cached: tests never download)
# --------------------------------------------------------------------------------------------
def _siglip_cached() -> bool:
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    return any(hub.glob("models--timm--ViT-B-16-SigLIP2-256*"))


@pytest.mark.skipif(not _siglip_cached(), reason="SigLIP2 weights not in the HF cache")
def test_siglip_embedder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cv2

    from amm.ml.clip import load_embedder
    from amm.ml.device import resolve_device

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    cards = [_card(["Directed by", "Someone"]), _card(["Music by", "Someone Else"]),
             np.full((360, 640, 3), (30, 140, 40), np.uint8)]  # fmt: skip
    paths = []
    for i, img in enumerate(cards):
        p = tmp_path / f"{i}.jpg"
        cv2.imwrite(str(p), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        paths.append(p)
    e = load_embedder("open_clip", "ViT-B-16-SigLIP2-256", "webli", resolve_device("auto"))
    try:
        v = e.embed(paths)
    finally:
        e.close()
    assert v.shape == (3, 768) and np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-4)
    assert float(v[0] @ v[1]) > float(v[0] @ v[2])  # two credit cards are closer than grass
