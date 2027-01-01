"""P17 movie scorecard: arc shapes, structure metrics, rating and explainability on synthetic films
whose curve is built to have a known first-act grip, a sag, an interval run-up and a climax."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from amm.services import movie_scorecard as ms
from amm.taxonomy.judgement import load_judgement
from amm.taxonomy.loader import load_emotions, load_scene_types
from amm.taxonomy.scorecard import SCORECARD_FILE, load_scorecard, load_scorecard_from

DUR = 3600.0
FAMS = [f.id for f in load_emotions().families]


def _steps(eng: np.ndarray, valence_up: bool = True) -> dict[str, np.ndarray]:
    t = np.arange(len(eng), dtype=float)
    x = t / len(t)
    out: dict[str, np.ndarray] = {"t": t, "engagement": eng, "risk": np.zeros_like(t)}
    for f in FAMS:
        out[f"i_{f}"] = np.full_like(t, 0.01)
    # fortune rises: sadness early, joy / heroism late (or the reverse)
    up = x if valence_up else 1 - x
    out["i_sadness"] = 0.6 * (1 - up) + 0.02
    out["i_joy"] = 0.4 * up + 0.02
    out["i_heroism"] = 0.3 * up + 0.02
    out["i_tension"] = 0.1 + 0.05 * np.sin(x * 12)
    for r in ms.REACTIONS:
        out[f"r_{r}"] = np.zeros_like(t)
    out["r_whistle"][3300:3330] = 0.8  # climax whistle
    out["r_gasp"][1750:1790] = 0.6  # interval cliffhanger
    return out


def _engagement() -> np.ndarray:
    t = np.arange(int(DUR), dtype=float)
    e = np.full_like(t, 52.0)
    e[:1200] = 62.0  # a gripping first act
    e[1300:2000] = 36.0  # the sag (inside 25-75 %, far under the median)
    e[1500:1530] = 40.0
    e[2000:2100] = 66.0  # interval run-up peak
    e[2100:2200] = 58.0
    e[3200:3500] = 84.0  # the climax
    rng = np.random.default_rng(1)
    return e + rng.normal(0, 1.0, len(e))


def _scenes() -> list[ms.SceneIn]:
    out = []
    for i, a in enumerate(range(0, int(DUR), 120)):
        types: dict[str, float] = {}
        if 3200 <= a < 3500:
            types = {"climax": 0.9, "fight": 0.8}
        elif a == 0:
            types = {"opening": 0.9}
        elif a == 240:
            types = {"hero_intro": 0.85}
        elif 1300 <= a < 2000:
            types = {"exposition": 0.6}
        elif a == 2160:
            types = {"interval_block": 0.8}
        scores = {
            "craft": {"pacing": {"value": 60.0 + i % 5}, "sound": {"value": 50.0}},
            "memorability": {"value": 80.0 if 3200 <= a < 3500 else 40.0},
            "drag": {"flag": 1300 <= a < 2000},
            "rubrics": [
                {
                    "id": "climax",
                    "value": 82.0,
                    "criteria": [
                        {"label": "Payoff", "score": 90.0},
                        {"label": "Pace", "score": 30.0},
                    ],
                }
            ]
            if 3200 <= a < 3500
            else [],
        }
        fam = "heroism" if a >= 2400 else "sadness" if a < 1200 else "tension"
        out.append(
            ms.SceneIn(
                idx=i,
                start=float(a),
                end=float(min(DUR, a + 120)),
                types=types,
                scores=scores,
                audience={"family": fam},
                llm={"tonality": ["violent"]} if "fight" in types else {},
            )
        )
    return out


def film(**over: Any) -> ms.FilmIn:
    f = ms.FilmIn(
        duration=DUR,
        steps=_steps(_engagement()),
        scenes=_scenes(),
        valence={x.id: float(x.valence) for x in load_emotions().families},
        type_labels={t.id: t.label for t in load_scene_types().scene_types},
        markers=[
            {"t": 3310.0, "kind": "whistle", "p": 0.8, "scene": 27},
            {"t": 260.0, "kind": "whistle", "p": 0.6, "scene": 2},
            {"t": 1770.0, "kind": "gasp", "p": 0.6, "scene": 14},
        ],
        characters=[
            ms.CharIn(
                1,
                "Arjun",
                "hero",
                900.0,
                300.0,
                1,
                250.0,
                [(250.0, 1150.0)],
                Counter({("joy", "pride"): 30, ("anger", "rage"): 20, ("sadness", "grief"): 10}),
            ),
            ms.CharIn(2, "Bhairav", "villain", 450.0, 100.0, 2, 400.0, [(400.0, 850.0)]),
            ms.CharIn(3, "Meera", "heroine", 100.0, 40.0, 3, 600.0, [(600.0, 700.0)]),
        ],
        songs=[ms.SongIn(0, 1400.0, 1640.0, "Lull", "performance", 40.0, 30.0, 0.6)],
        lines=[
            ms.LineIn(100.0, "you bastard, get out", {"threat": 0.7}, "en"),
            ms.LineIn(3320.0, "this land is mine", {"quotable": 0.9, "punch": 0.9}, "ta"),
        ],
        events=[(3300.0 + k, "punch", 0.9) for k in range(20)],
        story={
            "key_segments": [
                {
                    "kind": "climax",
                    "start_s": 3240.0,
                    "end_s": 3600.0,
                    "start_scene": 27,
                    "end_scene": 29,
                    "confidence": 0.9,
                    "why": "the final fight",
                },
                {
                    "kind": "interval_block",
                    "start_s": 1920.0,
                    "end_s": 2160.0,
                    "start_scene": 16,
                    "end_scene": 17,
                    "confidence": 0.8,
                    "why": "the cliffhanger",
                },
            ]
        },
        interval_s=2160.0,
    )
    for k, v in over.items():
        setattr(f, k, v)
    return f


@pytest.fixture(scope="module")
def card() -> dict[str, Any]:
    return ms.build_scorecard(film(), load_scorecard())


def test_taxonomy_loads_and_validates(tmp_path: Path) -> None:
    tx = load_scorecard()
    assert {s.id for s in tx.arc.shapes} == {
        "rags_to_riches",
        "tragedy",
        "man_in_a_hole",
        "icarus",
        "cinderella",
        "oedipus",
    }
    assert tx.certification.band(0) == "U" and tx.certification.band(90) == "A"
    raw = yaml.safe_load(SCORECARD_FILE.read_text())
    raw["arc"]["shapes"][0]["points"] = [[0.2, 0], [1, 1]]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="x=0 to x=1"):
        load_scorecard_from(bad)
    raw = yaml.safe_load(SCORECARD_FILE.read_text())
    raw["moments"]["elevation_types"] = ["not_a_type"]
    bad.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="unknown scene types"):
        load_scorecard_from(bad)


@pytest.mark.parametrize("shape", [s.id for s in load_scorecard().arc.shapes])
def test_each_shape_classifies_as_itself(shape: str) -> None:
    tx = load_scorecard()
    sh = next(s for s in tx.arc.shapes if s.id == shape)
    rng = np.random.default_rng(7)
    curve = ms.shape_template(sh.points, tx.arc.points) * 0.4 + rng.normal(0, 0.08, tx.arc.points)
    got = ms.classify_shape(curve, tx)
    assert got["id"] == shape and got["clear"], got
    assert len(got["fits"]) == 6 and "r = " in got["rationale"]


def test_flat_curve_is_unclear() -> None:
    got = ms.classify_shape(np.zeros(100), load_scorecard())
    assert got["id"] is None and got["label"] == "Unclear"


def test_arc_shape_and_peaks(card: dict[str, Any]) -> None:
    arc = card["arc"]
    assert arc["shape"]["id"] == "rags_to_riches"
    assert len(arc["t"]) == len(arc["engagement"]) == load_scorecard().arc.display_points
    climax = [p for p in arc["peaks"] if 3200 <= p["t"] < 3500]
    assert climax and climax[0]["value"] > 80 and climax[0]["label"] in ("Climax", "Fight")
    assert climax[0]["reaction"] == "whistle"


def test_structure_metrics(card: dict[str, Any]) -> None:
    m = card["metrics"]
    assert m["first_act_grip"]["band"] == "grip" and m["first_act_grip"]["value"] > 60
    sag = m["sagging_middle"]
    assert sag["flag"] and sag["value"] >= 5
    assert m["first_half"]["value"] < m["second_half"]["value"]  # the film builds up
    pace = m["pacing"]
    assert pace["inputs"]["parts"]["lull"] < 60 and "longest lull" in pace["rationale"]
    assert pace["value"] < pace["inputs"]["parts"]["fit"]
    a, b = sag["inputs"]["sags"][0]
    assert 1250 <= a <= 1400 and 1900 <= b <= 2050
    assert m["interval_hook"]["value"] is not None
    assert any(x["label"] == "interval" and x["t"] == 2160 for x in m["interval_hook"]["moments"])
    cp = m["climax_payoff"]
    assert cp["value"] > 70 and cp["inputs"]["basis"] == "climax segment"
    assert any(3200 <= x["t"] < 3500 for x in cp["moments"])
    # quarters: there are no LLM acts
    assert [a["id"] for a in card["acts"]] == ["act_1", "act_2a", "act_2b", "act_3"]
    assert card["acts"][-1]["engagement_mean"] > card["acts"][1]["engagement_mean"]


def test_a_loud_climax_scores_high_only_when_the_ending_lands() -> None:
    aspects = load_judgement().aspects
    for x in load_scorecard().climax.judged:
        a, c = x.split(".")
        assert c in aspects[a].criteria
    f = film()
    loud = ms.build_scorecard(f, load_scorecard())["metrics"]["climax_payoff"]
    assert loud["inputs"]["lands"] is None  # no judgement: what was measured stands alone

    def row(k: str, v: float) -> dict[str, Any]:
        return {"id": k, "label": k, "score": v, "weight": 1.0, "why": "Generic.", "scenes": [1]}

    f.story["judgement"] = {
        "aspects": {
            "story": {"value": 40.0, "criteria": [row("premise", 9.0), row("payoff", 3.0)]},
            "emotion": {"value": 50.0, "criteria": [row("aftertaste", 5.0)]},
        }
    }
    card = ms.build_scorecard(f, load_scorecard())
    got = card["metrics"]["climax_payoff"]
    assert got["inputs"]["lands"] == 40.0
    assert got["score"] == pytest.approx((loud["score"] + 40) / 2)
    assert card["rating"]["components"]["climax"]["value"] == got["value"]


def test_memorable_moments_are_named_as_such(card: dict[str, Any]) -> None:
    rows = [*card["what_worked"], *card["what_didnt"]]
    for x in rows:
        assert "repeat value" not in x["point"].lower()
        if x["metric"] == "repeat_value":
            assert x["point"].startswith(
                ("Memorable moments work (", "Memorable moments fall short")
            )


def test_the_verdict_is_shown_rounded_and_used_exactly(card: dict[str, Any]) -> None:
    r = card["rating"]
    assert r["value"] == round(r["exact"], 1)
    want = sum(c["value"] * c["weight"] for c in r["components"].values() if c["value"] is not None)
    want /= sum(c["weight"] for c in r["components"].values() if c["value"] is not None)
    assert r["exact"] == pytest.approx(want / 10 - sum(r["penalties"].values()), abs=0.01)
    assert ms.exact_verdict(r) == r["exact"]
    assert ms.exact_verdict({"value": 6.1}) == 6.1  # a card made before `exact`
    assert ms.exact_verdict({"value": None}) is None


def test_a_half_is_its_story_and_emotion_as_judged_beside_its_engagement() -> None:
    f = film()
    plain = ms.build_scorecard(f, load_scorecard())["metrics"]["first_half"]
    assert set(plain["inputs"]["parts"]) == {"engagement"}  # no judgement: engagement alone

    def judged(story: float, emotion: float) -> dict[str, Any]:
        rows = [("story", story), ("emotion", emotion)]
        return {
            "value": 5 * (story + emotion),
            "criteria": [
                {"id": k, "label": k, "score": v, "weight": 1.0, "why": f"The {k}.", "scenes": [1]}
                for k, v in rows
            ],
        }

    f.story["judgement"] = {"aspects": {"first_half": judged(8.0, 7.0)}}
    card = ms.build_scorecard(f, load_scorecard())
    half = card["metrics"]["first_half"]
    want = (80 + 70 + plain["value"]) / 3
    assert half["value"] == pytest.approx(want, abs=0.1) and "Story 8/10" in half["rationale"]
    assert "judged_first_half" not in card["metrics"]
    assert "first_half" not in card["rating"]["components"]


def test_the_whole_interval_block_counts_not_only_its_quiet_end() -> None:
    """A big scene, then five quiet minutes of grief before the break."""
    e = np.full(int(DUR), 52.0)
    e[1200:1500] = 85.0
    steps = _steps(e)
    steps["r_gasp"][:] = 0.0
    steps["r_tears"][1900:1960] = 0.7

    def hook(start: float) -> dict[str, Any]:
        seg = {"kind": "interval_block", "start_s": start, "end_s": 2160.0,
               "start_scene": 10, "end_scene": 17}  # fmt: skip
        f = film(story={"key_segments": [seg]})
        f.steps, f.interval_s = steps, 2160.0
        got: dict[str, Any] = ms.build_scorecard(f, load_scorecard())["metrics"]["interval_hook"]
        return got

    whole, end = hook(1200.0), hook(1900.0)
    assert whole["inputs"]["span_s"] == [1200.0, 2160.0]
    assert end["inputs"]["span_s"] == [1860.0, 2160.0]  # never less than five minutes
    assert whole["value"] > end["value"] + 10
    assert "tears 0.70" in whole["rationale"]
    assert hook(100.0)["inputs"]["span_s"][0] == 960.0  # nor more than twenty


def test_the_elements_are_shown_but_do_not_move_the_rating() -> None:
    tx = load_scorecard()

    def card(v: float | None) -> dict[str, Any]:
        crit = {"id": "c", "label": "Thrill", "score": (v or 0) / 10, "weight": 1.0,
                "why": "Cheers.", "scenes": [3]}  # fmt: skip
        doc = (
            {"aspects": {}, "not_judged": {"action": "Only 1.0 min of fight scenes."}}
            if v is None
            else {"aspects": {"action": {"value": v, "label": "Action", "criteria": [crit]}}}
        )
        return ms.build_scorecard(film(story={"judgement": doc}), tx)

    good, bad, none = card(90.0), card(20.0), card(None)
    assert good["rating"]["value"] == bad["rating"]["value"] == none["rating"]["value"]
    assert any(w.get("metric") == "judged_action" for w in good["what_worked"])
    assert any(w.get("metric") == "judged_action" for w in bad["what_didnt"])
    m = none["metrics"]["judged_action"]
    assert m["value"] is None and "1.0 min" in m["rationale"]


def test_people_moments_songs_risk(card: dict[str, Any]) -> None:
    m = card["metrics"]
    bal = m["hero_villain_balance"]
    assert bal["value"] == 0.5 and bal["band"] == "balanced"
    assert m["heroine_screen_share"]["band"] == "thin"
    assert m["whistle_moments"]["value"] == 2
    assert m["elevation_moments"]["value"] == 1
    assert m["songs"]["map"][0]["is_speed_breaker"] and m["songs"]["speed_breakers"] == 1
    dims = m["certification"]["dimensions"]
    assert dims["language"]["moments"][0]["t"] == 100.0
    assert dims["violence"]["value"] > 0
    assert m["stats"]["fights"]["value"] == 3
    hero = next(c for c in card["characters"] if c["name"] == "Arjun")
    assert hero["emotional_range"]["nuances"] == 3
    assert len(hero["presence"]) == 160 and max(hero["presence"]) == 1.0


def test_rating_verdict_findings(card: dict[str, Any]) -> None:
    r = card["rating"]
    assert 0 <= r["value"] <= 10 and r["verdict"]
    assert r["penalties"]["sagging_middle"] > 0 and r["verdict_line"].startswith(r["verdict"])
    assert "weighted mean" in r["rationale"]
    assert any(w["metric"] == "climax_payoff" for w in card["what_worked"])
    assert any(w.get("metric") == "sagging_middle" for w in card["what_didnt"])
    assert card["verdict"].startswith(r["verdict"]) and card["top_emotions"]
    assert set(card["features"]) >= {"engagement_mean", "first_act", "arc_tragedy"}


def test_segment_cards_use_rubrics(card: dict[str, Any]) -> None:
    cl = next(c for c in card["segments"] if c["kind"] == "climax")
    assert cl["rubric"]["value"] == 82.0
    assert cl["rubric"]["strengths"] == ["Payoff"] and cl["rubric"]["weaknesses"] == ["Pace"]
    assert cl["engagement"]["peak"]["value"] > 80 and cl["audience_family"] == "heroism"


def test_every_number_explains_itself_and_links_to_the_film(card: dict[str, Any]) -> None:
    def walk(m: dict[str, Any], name: str) -> None:
        if m.get("value") is not None:
            assert m.get("rationale"), name
        for mo in m.get("moments") or []:
            assert 0 <= mo["t"] <= DUR, (name, mo)
            assert mo["scene"] is None or 0 <= mo["scene"] < len(_scenes()), (name, mo)

    for k, m in card["metrics"].items():
        if isinstance(m, dict) and "rationale" in m:
            walk(m, k)
    for m in card["metrics"]["craft"]["parts"].values():
        walk(m, "craft")
    for k, d in card["metrics"]["certification"]["dimensions"].items():
        walk(d, k)
    for w in card["what_worked"] + card["what_didnt"]:
        assert w["moments"], w


def test_falling_film_and_no_audience() -> None:
    tx = load_scorecard()
    falling = ms.build_scorecard(film(steps=_steps(_engagement(), valence_up=False)), tx)
    assert falling["arc"]["shape"]["id"] == "tragedy"
    none = ms.build_scorecard(film(steps={}), tx)
    assert none["rating"]["value"] is None and "audience" in none["rating"]["rationale"]
    assert none["verdict"] is None and none["arc"]["peaks"] == []


def test_llm_acts_and_points_are_one_based() -> None:
    syn = {
        "acts": [
            {"act": "act_1", "start_scene": 1, "end_scene": 10, "summary": "set-up"},
            {"act": "act_3", "start_scene": 21, "end_scene": 30, "summary": "end"},
        ],
        "what_worked": [{"point": "The climax lands", "scenes": [28], "why": "big fight"}],
        "what_didnt": [],
    }
    sc = ms.build_scorecard(film(story={"synthesis": syn}), load_scorecard())
    assert sc["acts"][0]["scenes"] == [0, 9] and sc["acts"][0]["start_s"] == 0.0
    assert sc["acts"][1]["start_s"] == 2400.0 and sc["acts"][0]["source"] == "llm"
    w = sc["what_worked"][0]
    assert w["source"] == "llm" and w["moments"][0] == {"t": 3240.0, "scene": 27, "label": "S28"}


def test_very_short_film_does_not_break() -> None:
    eng = np.full(6, 50.0)
    sc = ms.build_scorecard(
        film(duration=6.0, steps=_steps(eng), scenes=_scenes()[:1], characters=[], songs=[]),
        load_scorecard(),
    )
    assert len(ms.smooth(eng, 30)) == 6
    assert sc["rating"]["value"] is not None and sc["metrics"]["second_half_drop"]["value"] is None


def test_a_short_lull_is_not_a_sagging_middle() -> None:
    e = _engagement()
    e[1600:2000] = 60.0  # what is left of the sag lasts under 7 minutes
    e[2200:2300] = 60.0  # and so does the quiet stretch after the interval
    sc = ms.build_scorecard(film(steps=_steps(e)), load_scorecard())
    assert not sc["metrics"]["sagging_middle"]["flag"]
    assert sc["rating"]["penalties"]["sagging_middle"] == 0


def test_the_sagging_penalty_grows_with_the_length_of_the_sag() -> None:
    tx = load_scorecard()
    most, sag = tx.rating.penalties["sagging_middle"], tx.sagging_middle

    def penalty(seconds: int) -> float:
        e = np.full(int(DUR), 52.0)
        e[1000 : 1000 + seconds] = 36.0
        sc = ms.build_scorecard(film(steps=_steps(e)), tx)
        return float(sc["rating"]["penalties"]["sagging_middle"])

    got = [penalty(s) for s in (420, 540, 600, 660, 900)]
    assert got[0] == 0 and got[-1] == most
    assert got == sorted(got) and len(set(got)) == 5
    assert got[2] == pytest.approx(most / 2, abs=0.1)
    assert [sag.share(x) for x in (0, sag.min_s, sag.full_s, 9999)] == [0, 0, 1, 1]


def test_romance_is_not_vulgarity() -> None:
    def dims(kind: str) -> dict[str, Any]:
        scenes = _scenes()
        for s in scenes[:8]:
            s.types = {kind: 0.9}
        sc = ms.build_scorecard(film(scenes=scenes), load_scorecard())
        return dict(sc["metrics"]["certification"]["dimensions"])

    romance, item = dims("romance"), dims("item_number")
    assert romance["sensuality"]["value"] > 0 and romance["vulgarity"]["value"] == 0
    assert item["vulgarity"]["value"] > 0


def test_judged_aspects_become_components_and_are_left_out_without_a_judgement() -> None:
    tx = load_scorecard()
    plain = ms.build_scorecard(film(), tx)["rating"]
    assert plain["components"]["story"]["value"] is None and "story" not in plain["rationale"]

    def crit(score: float) -> dict[str, Any]:
        return {
            "id": "c", "label": "Payoff", "score": score, "weight": 1.0, "why": "It lands.",
            "scenes": [3],
        }  # fmt: skip

    def judged(v: float) -> dict[str, Any]:
        story = {
            "judgement": {
                "aspects": {
                    k: {"value": v, "label": k, "criteria": [crit(v / 10)]} for k in ms.JUDGED
                }
            }
        }
        return ms.build_scorecard(film(story=story), tx)

    good, bad = judged(90.0), judged(20.0)
    assert good["rating"]["value"] > plain["value"] > bad["rating"]["value"]
    m = bad["metrics"]["judged_story"]
    assert "It lands." in m["rationale"] and m["moments"][0]["scene"] == 2
    assert any(w.get("metric") == "judged_story" for w in bad["what_didnt"])
