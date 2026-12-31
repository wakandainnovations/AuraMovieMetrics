"""Rating outlook (P22) units: the VA formula, the mappings, improvements and expectations.
No database, no external API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from amm.db.models import ModelVersion
from amm.services import rating_outlook as ro
from amm.taxonomy.outlook import OUTLOOK_FILE, load_outlook, load_outlook_from

# Movie 1's real scorecard rating block (Satyavan Savitri, 2026-12-22).
COMPS = {
    "engagement": 54.9,
    "first_act": 48.6,
    "interval": 62.3,
    "climax": 72.0,
    "craft": 63.9,
    "songs": 58.1,
    "variety": 73.7,
    "repeat": 53.3,
}
PENS = {"sagging_middle": 0.4, "second_half_drop": 0.0, "drag_share": 0.45}


def rating_block() -> dict[str, Any]:
    return {
        "value": 5.2,
        "components": {k: {"value": v, "weight": 0.1} for k, v in COMPS.items()},
        "penalties": PENS,
        "drag_scenes": [1, 2],
    }


def prior(mean: float = 6.8, mae: float = 0.95) -> ro.Prior:
    return ro.Prior(
        mean=mean,
        sd=1.2,
        mae=mae,
        n=170,
        language="tamil",
        basis="test",
        values=[5.0, 6.0, 7.0, 8.0],
    )


def scene(
    idx: int, start: float, end: float, eng: float, types: list[tuple[str, float]] | None = None
) -> ro.SceneRef:
    return ro.SceneRef(idx, start, end, "Exposition", eng, {"bgm_fit": eng}, types or [], None)


def test_va_value_reproduces_the_scorecard() -> None:
    assert ro.va_value(COMPS, PENS) == pytest.approx(5.19, abs=0.01)
    assert ro.va_value({k: None for k in COMPS}, PENS) is None


def test_provisional_estimate_is_labelled_and_wide() -> None:
    cfg = load_outlook()
    est = ro.estimate(5.8, ro.feature_vector(COMPS, PENS), prior(), None, cfg)
    assert est["status"] == "provisional"
    assert est["value"] == pytest.approx(6.8 + cfg.provisional.slope * (5.8 - 6.0), abs=0.05)
    width = 2 * cfg.calibration.interval_k * 0.95
    assert est["high"] - est["low"] == pytest.approx(width, abs=0.11)
    assert "Not calibrated" in est["why"]
    assert est["percentile"] == 50.0  # 6.4 is above 5 and 6 of [5, 6, 7, 8]


def test_affine_fit_recovers_slope_and_shrinks_without_data() -> None:
    cfg = load_outlook()
    rng = np.random.default_rng(0)
    x = rng.uniform(3, 8, 200)
    r = 0.3 + 0.9 * (x - cfg.provisional.va_center)
    a, b = ro.fit_affine(x, r, cfg)
    assert a == pytest.approx(0.3, abs=0.05) and b == pytest.approx(0.9, abs=0.05)
    a0, b0 = ro.fit_affine(np.array([6.0]), np.array([0.0]), cfg)
    assert a0 == pytest.approx(0.0) and b0 == pytest.approx(cfg.provisional.slope)


def test_component_model_fits_and_predicts() -> None:
    cfg = load_outlook()
    rng = np.random.default_rng(1)
    X = rng.uniform(3, 8, (60, 11))
    r = 0.4 * (X[:, 3] - X[:, 3].mean())  # only the climax matters
    mdl = ro.fit_components(X, r, cfg)
    pred = ro.predict_components(mdl, X)
    assert np.corrcoef(pred, r)[0, 1] > 0.95


def test_calibrated_estimate_uses_loo_mae() -> None:
    cfg = load_outlook()

    mv = ModelVersion(
        kind=ro.KIND,
        version="audience_rating-x",
        n_samples=12,
        weights={"model": "affine", "a": 0.2, "b": 1.0, "center": 6.0, "loo_mae": 0.4},
    )
    est = ro.estimate(5.0, [], prior(), mv, cfg)
    assert est["status"] == "calibrated"
    assert est["value"] == pytest.approx(6.8 + 0.2 - 1.0, abs=0.05)
    assert est["high"] - est["low"] == pytest.approx(2 * cfg.calibration.interval_k * 0.4, abs=0.11)


def test_improvements_are_counterfactuals_ranked_by_impact() -> None:
    cfg = load_outlook()
    card = {
        "rating": rating_block(),
        "metrics": {
            "craft": {"parts": {"bgm_fit": {"value": 39.5}, "sound": {"value": 60.0}}},
            "first_act_grip": {"inputs": {"window_s": [0, 1200]}, "rationale": "slow open"},
            "sagging_middle": {"inputs": {"sags": [[1500.0, 1900.0]]}, "rationale": "sag"},
            "repeat_value": {"inputs": {"parts": {"memorable_scenes": 12.5, "songs": 57}}},
        },
    }
    scenes = [scene(i, i * 100.0, i * 100.0 + 90, 40 + i) for i in range(30)]
    slope = cfg.provisional.slope

    def to_rating(c: dict[str, float | None], p: dict[str, float]) -> float:
        return 6.8 + slope * ((ro.va_value(c, p) or 0) - 6.0)

    imps = ro.improvements(card, scenes, to_rating, cfg)
    ids = [x["id"] for x in imps]
    assert ids[0] == "drag_share" and imps[0]["impact_va"] == pytest.approx(0.45, abs=0.01)
    assert "sagging_middle" in ids and "first_act" in ids
    assert "climax" not in ids and "variety" not in ids  # already above target
    assert [x["impact_va"] for x in imps] == sorted((x["impact_va"] for x in imps), reverse=True)
    for x in imps:
        assert x["impact_rating"] == pytest.approx(slope * x["impact_va"], abs=0.02)
    w = load_outlook_weights()
    fa = next(x for x in imps if x["id"] == "first_act")
    expect = w["first_act"] / sum(w[k] for k in COMPS) * (cfg.improvements.target - 48.6) / 10
    assert fa["impact_va"] == pytest.approx(expect, abs=0.01)
    assert fa["moments"] and all(m["t"] < 1200 for m in fa["moments"])
    sag = next(x for x in imps if x["id"] == "sagging_middle")
    assert "25:00-31:40" in sag["suggestion"]
    assert "{" not in "".join(x["suggestion"] for x in imps)


def load_outlook_weights() -> dict[str, float]:
    from amm.taxonomy.scorecard import load_scorecard

    return dict(load_scorecard().rating.weights)


def test_strengths_list_strong_components_and_peaks() -> None:
    cfg = load_outlook()
    card = {
        "rating": rating_block(),
        "metrics": {
            "climax_payoff": {"rationale": "big finish", "moments": [{"t": 1, "scene": 2}]}
        },
        "arc": {"peaks": [{"t": 217.0, "label": "Opening", "scene": 4, "value": 78.9}]},
    }
    got = ro.strengths(card, cfg)
    assert [g["id"] for g in got][:2] == ["variety", "climax"]
    assert got[1]["why"] == "big finish"
    assert any(g["id"] == "peak.4" for g in got)


def test_expectations_use_types_roles_and_segments() -> None:
    cfg = load_outlook()
    scenes = [scene(0, 0, 100, 50, [("opening", 0.9)]), scene(1, 100, 200, 50, [("climax", 0.8)])]
    genre = {"primary": "thriller", "secondary": []}
    out = ro.expectations({"metrics": {"whistle_moments": {"value": 3}}}, scenes, genre, cfg, {})
    miss = {x["id"] for x in out["missing"]}
    assert {"interval_block", "twist_reveal", "villain_intro", "pre_interval_bang"} <= miss
    assert "opening" not in miss and "climax" not in miss and "whistle_moments" not in miss
    story = {
        "roles": [{"role": "villain", "name": "Deepak"}],
        "key_segments": [{"kind": "interval_block", "start_scene": 1}],
    }
    out = ro.expectations({"metrics": {}}, scenes, genre, cfg, story)
    miss = {x["id"] for x in out["missing"]}
    assert "villain_intro" not in miss and "interval_block" not in miss
    vil = next(x for x in out["items"] if x["id"] == "villain_intro")
    assert vil["via"] == "role villain: Deepak"


def test_outlook_yaml_rejects_unknown_ids(tmp_path: Path) -> None:
    raw = yaml.safe_load(OUTLOOK_FILE.read_text())
    raw["expectations"]["genres"]["action"].append(
        {"kind": "type", "id": "dance_off", "label": "x", "why": "y"}
    )
    p = tmp_path / "o.yaml"
    p.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="dance_off"):
        load_outlook_from(p)
    raw = yaml.safe_load(OUTLOOK_FILE.read_text())
    raw["improvements"]["components"]["charisma"] = {"title": "t", "suggestion": "s"}
    p.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="charisma"):
        load_outlook_from(p)


def test_best_truth_prefers_usable_sources() -> None:
    c = [
        {"source": "imdb", "usable": False, "value": 7.0},
        {"source": "tmdb", "usable": True, "value": 6.0},
    ]
    assert ro.best_truth(c) == c[1]
    assert ro.best_truth([c[0]]) is None


def test_the_centre_moves_from_the_assumption_to_the_films_watched() -> None:
    cfg = load_outlook()
    assumed = cfg.provisional.va_center
    assert ro.center_of([], cfg) == assumed
    few, many = ro.center_of([5.0], cfg), ro.center_of([5.0] * 50, cfg)
    assert 5.0 < many < few < assumed
    assert ro.provisional_residual(5.0, cfg, 5.0) == 0.0
    est = ro.estimate(5.2, [], prior(), None, cfg, (5.2, 4))
    assert est["residual"] == 0.0 and "4 other watched films" in est["why"]


def test_a_judged_score_is_a_fix_only_when_it_is_worse_than_ordinary() -> None:
    crit = [{"label": "Payoff", "score": 4.0, "why": "The end is rushed.", "scenes": [2]}]
    block = rating_block()
    block["components"] |= {
        "story": {"value": 40.0, "weight": 0.15},
        "emotion": {"value": 55.0, "weight": 0.11},
    }
    card = {"rating": block, "metrics": {"judged_story": {"inputs": {"criteria": crit}}}}
    scenes = [scene(i, i * 100.0, i * 100.0 + 90, 40) for i in range(4)]
    imps = ro.improvements(card, scenes, lambda c, p: ro.va_value(c, p) or 0, load_outlook())
    story = next(x for x in imps if x["id"] == "story")
    assert "payoff (4/10). The end is rushed." in story["suggestion"]
    assert story["moments"][0]["scene"] == 1
    assert "emotion" not in [x["id"] for x in imps]
