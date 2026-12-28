"""P27 Director Studio: percentiles, closest references, findings, feedback guards, A/B, graphs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from amm.pipeline import default_registry
from amm.pipeline.clips import PROFILE, clip_registry, registry_for
from amm.pipeline.profiles import load_pipeline_config
from amm.services import clip_benchmark as cb
from amm.services import clip_measure as cm
from amm.services import clip_review as cr
from amm.services import studio as svc
from amm.services.movies import SubmitError
from amm.services.scene_signals import SceneCtx
from amm.taxonomy.studio import load_studio

TAX = load_studio()


def ctx(**kw: Any) -> SceneCtx:
    base: dict[str, Any] = {
        "idx": 0, "start": 0.0, "end": 60.0, "film_duration": 60.0, "types": {"hero_intro": 1.0},
        "visual": {}, "expressed": {}, "llm": {}, "engagement": {}, "audience": {}, "shots": [],
        "lines": [], "events": [], "roles_on": {"hero": [(20.0, 40.0)]}, "theme_cues": [],
        "series": {},
    }  # fmt: skip
    return SceneCtx(**{**base, **kw})


def cue(*drops: float) -> dict[str, Any]:
    return {"start": 0.0, "end": 60.0, "role": "hero", "mood": {"heroic": 0.6, "sad": 0.1},
            "energy": 0.7, "drops": list(drops), "rises": [0.5] * len(drops)}  # fmt: skip


def measured(c: SceneCtx, **kw: Any) -> cm.Measured:
    return cm.Measured(c, c.lines, kw.get("drops", []), [], kw.get("curve", []), np.zeros(0), {})


def row(
    cid: str, score: float | None, value: float | None = None, w: float = 1.0
) -> dict[str, Any]:
    return {"id": cid, "label": cid.title(), "signal": "engagement", "params": {"stat": "mean"},
            "value": value if value is not None else score, "score": score, "weight": w,
            "mode": "up", "target": [0, 100], "detail": f"{cid} {score}", "why": "why"}  # fmt: skip


def ref(i: int, *rows: dict[str, Any], **extra: Any) -> cb.Ref:
    return cb.Ref(i, f"Film {i}", "hit", "scene", 0, 0.0, 60.0, None, list(rows), extra)


# --- graphs ---------------------------------------------------------------------------------
def test_clip_graphs_validate_and_leave_film_stages_alone() -> None:
    base, cfg = default_registry(), load_pipeline_config()
    video, audio = clip_registry("video"), clip_registry("audio")
    film_only = {"credits_ocr", "tmdb_enrich", "movie_scorecard", "social_link", "predictor_export"}
    for reg in (video, audio):
        cfg.validate(reg)
        assert cfg.fingerprints(reg, PROFILE).keys() == set(reg.names)
        assert not film_only & set(reg.names) and reg.names[-1] == "clip_review"
    assert "faces" in video and "faces" not in audio and "proxy" not in audio
    assert "clip_review" not in base
    assert "refine_scenes" in base.get("characters").depends_on  # adapt() made a subclass
    assert "scenes" in video.get("characters").depends_on
    film = SimpleNamespace(kind="film", id=1)
    assert registry_for(None, film, base) is base  # type: ignore[arg-type]


# --- signals --------------------------------------------------------------------------------
def test_drop_sync_and_line_clarity() -> None:
    late = ctx(theme_cues=[cue(21.2, 55.0)])
    got = cm.drop_offset(late, "hero", 10)
    assert got is not None and got[0] == 20.0 and got[1] == pytest.approx(1.2)
    v, why = cm.evaluate("drop_sync_s", late, {})
    assert v == pytest.approx(1.2) and "1.2 s after" in why
    assert cm.evaluate("drop_sync_s", ctx(theme_cues=[cue(55.0)]), {})[0] is None
    assert cm.evaluate("drop_sync_s", ctx(roles_on={}, theme_cues=[cue(21)]), {})[0] is None

    line = {"start": 5.0, "end": 7.0, "kinds": {"punch": 0.8}, "words": 5, "text": "x", "en": "Run"}
    t = np.arange(60.0)
    snr = np.where((t >= 5) & (t < 7), 3.0 + 12.0 * 0.4, 20.0)
    c = ctx(lines=[line], series={"audio.intelligibility": {"t": t, "snr_db": snr}})
    assert cm.evaluate("line_clarity", c, {})[0] == pytest.approx(0.4, abs=0.01)
    assert cm.evaluate("cue_mood_fit", ctx(theme_cues=[cue()]), {})[0] == pytest.approx(0.6)


def test_slicing_starts_at_zero_and_position_is_not_scored() -> None:
    s = cm.slice_series({"a": {"t": np.arange(10.0), "v": np.arange(10.0)}}, 4, 7)
    assert s["a"]["t"].tolist() == [0, 1, 2] and s["a"]["v"].tolist() == [4, 5, 6]
    assert all(c.signal != "position" for c in cm.criteria_for("climax", "scene"))
    assert {c.id for c in cm.criteria_for("hero_intro", "scene")} >= {"drop_sync", "line_clarity"}
    assert "drop_sync" not in {c.id for c in cm.criteria_for("comedy_track", "scene")}
    generic = {c.id for c in cm.criteria_for("heroine_intro", "scene")}
    assert generic >= {c.id for c in TAX.generic}


# --- references -----------------------------------------------------------------------------
def test_percentiles_need_enough_references() -> None:
    assert cb.percentile(50, [10, 50, 90]) == 50.0
    assert cb.percentile(95, [10, 50, 90]) == 100.0
    refs = [ref(i, row("a", s)) for i, s in enumerate((20.0, 40.0, 60.0))]
    got = cb.rate([row("a", 50.0), row("b", 10.0), row("c", None)], cb.Pool("hits", refs), 3)
    assert got[0]["percentile"] == pytest.approx(66.7) and got[0]["ref_median"] == 40.0
    assert got[1]["percentile"] is None and got[2]["percentile"] is None
    few = cb.rate([row("a", 50.0)], cb.Pool("hits", refs[:2]), 3)[0]
    assert few["percentile"] is None and few["ref_median"] is None and few["n_refs"] == 2


def test_tier_choice_prefers_hits_then_the_fullest() -> None:
    assert cb._pick([("hits", [1, 2, 3]), ("library", [1] * 9)], 3)[0] == "hits"
    assert cb._pick([("hits", [1]), ("benchmarks", [1, 2, 3]), ("library", [1] * 9)], 3)[0] == (
        "benchmarks"
    )
    assert cb._pick([("hits", [1]), ("library", [1, 2])], 3) == ("library", [1, 2])
    assert cb._pick([("hits", []), ("library", [])], 3) == ("none", [])


def test_closest_needs_shared_criteria() -> None:
    mine = [row("a", 50.0), row("b", 50.0), row("c", 50.0)]
    near = ref(1, row("a", 52.0), row("b", 48.0), row("c", 50.0))
    far = ref(2, row("a", 0.0), row("b", 100.0), row("c", 50.0))
    thin = ref(3, row("a", 50.0))
    got = cb.closest(mine, cb.Pool("hits", [far, thin, near]), TAX.benchmark)
    assert [g["movie_id"] for g in got] == [1, 2]
    assert got[0]["similarity"] > 95 and got[1]["differs"] == ["B", "A"]


# --- findings -------------------------------------------------------------------------------
def test_findings_are_measured_facts_with_timecodes() -> None:
    line = {"start": 30.0, "end": 32.0, "kinds": {"punch": 0.9}, "words": 4, "text": "o",
            "en": "I am the storm"}  # fmt: skip
    t = np.arange(60.0)
    c = ctx(
        theme_cues=[cue(21.2)],
        lines=[line],
        series={"audio.intelligibility": {"t": t, "snr_db": np.full(60, 3 + 12 * 0.41)}},
        audience={"families": {"joy": 0.7, "heroism": 0.05}},
    )
    refs = [ref(i, drop_offset_s=x) for i, x in enumerate((0.3, -0.2, 0.3))]
    pool = cb.Pool("hits", refs)
    m = measured(c, drops=[{"start_s": 40.0, "end_s": 52.0, "risk": 0.7}])
    fs = {f["id"]: f for f in cr.findings(m, [], {"scene": pool}, "hero_intro", "heroism")}
    d = fs["drop_sync"]
    assert d["kind"] == "fix" and (d["t"], d["end_s"]) == (20.0, 22.2)
    assert "1.2 s after the hero's reveal; reference scenes land within 0.3 s" in d["text"]
    assert "intelligibility 0.41" in fs["masked_0"]["text"] and fs["masked_0"]["t"] == 30.0
    assert fs["attention_0"]["t"] == 40.0
    assert fs["intent"]["kind"] == "fix" and "joy is 70%" in fs["intent"]["text"]


def test_no_reveal_when_the_hero_is_on_from_the_start() -> None:
    c = ctx(roles_on={"hero": [(0.0, 40.0)]}, theme_cues=[cue(5.0, 40.0)])
    assert cm.reveal(c, "hero") is None
    assert cm.evaluate("drop_sync_s", c, {})[1] == "the hero is on screen from the start"
    m = measured(c, curve=[10.0] * 30 + [90.0] + [10.0] * 29)
    assert cr.key_moment(m, "hero") == {"t": 5.0, "what": "biggest BGM drop"}
    quiet = measured(ctx(roles_on={}), curve=[10.0] * 30 + [90.0] + [10.0] * 29)
    assert cr.key_moment(quiet, "hero")["t"] == 30.0


def test_what_beats_the_references_is_not_a_fix() -> None:
    m = measured(ctx(), curve=[50.0] * 60)
    rated = [
        {**row(c, 5.0), "percentile": p, "ref_median": 1.0}
        for c, p in (("a", 80), ("b", 20), ("c", 50))
    ]
    group: dict[str, Any] = {"kind": "scene", "criteria": rated, "refs": {"thin": False}}
    fs = cr.findings(m, [group], {}, "hero_intro", None)
    assert [f["id"] for f in fs] == ["scene_b"]
    group["refs"] = {"thin": False, "basis": "library"}
    fs = cr.findings(m, [group], {}, "hero_intro", None)
    assert [f["id"] for f in fs] == ["scene_b", "scene_c"]


def test_llm_wording_cannot_add_findings_or_numbers() -> None:
    fs = [
        cr._finding(
            "a", "fix", "Late drop", "The drop lands 1.2 s late.", (20, 22), 1.0, "Slide it"
        ),
        cr._finding("b", "strength", "Good", "Peak at 80.", (5, 6), 0.5),
    ]
    ans = cr.FeedbackAnswer(
        summary="Strong entry. The music is late by 9 seconds.",
        items=[
            cr.FeedbackItem(
                finding="[a]", title="Music is late", observation="It is 1.2 s late.", fix="Cut 1 s"
            ),
            cr.FeedbackItem(finding="b", title="Peak", observation="It peaks at 95.", fix="none"),
            cr.FeedbackItem(finding="zzz", title="Made up", observation="No.", fix="x"),
            cr.FeedbackItem(finding="a", title="Again", observation="Again.", fix="x"),
        ],
    )  # fmt: skip
    out = cr.merge_feedback(ans, fs, 8)
    assert [i["finding"] for i in out["items"]] == ["a", "b"]
    a, b = out["items"]
    assert a["text"] == "It is 1.2 s late." and a["source"] == "llm" and a["t"] == 20
    assert b["text"] == "Peak at 80." and b["source"] == "rules" and b["fix"] is None
    assert "9 seconds" not in out["summary"]
    empty = cr.FeedbackAnswer(summary="x", items=[])
    assert cr.merge_feedback(empty, fs, 8)["source"] == "rules"


def test_shortlist_keeps_room_for_what_works() -> None:
    fs = [cr._finding(f"f{i}", "fix", "t", "x", (0, 1), 1.0) for i in range(12)]
    fs += [cr._finding(f"s{i}", "strength", "t", "x", (0, 1), 1.0) for i in range(4)]
    got = cr.shortlist(fs, 8)
    assert len(got) == 8 and sum(f["kind"] == "strength" for f in got) == 2


# --- A/B ------------------------------------------------------------------------------------
def take(i: int, *rows: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    clip = SimpleNamespace(id=i, take=i, scene_name="Entry")
    score = cm.total(list(rows))[0]
    return clip, {"groups": [{"kind": "scene", "score": score, "criteria": list(rows)}]}


def test_compare_recommends_with_reasons_on_shared_criteria_only() -> None:
    a = take(1, row("drop", 90.0), row("line", 40.0), row("only_a", 100.0))
    b = take(2, row("drop", 30.0), row("line", 60.0), row("only_a", None))
    out = svc.compare([a, b])
    rec = out["recommendation"]
    assert out["shared"] == 2 and out["marks"] == {1: 65.0, 2: 45.0}
    assert rec["clip_id"] == 1 and rec["margin"] == 20.0 and "Use take 1" in rec["text"]
    assert [r["id"] for r in rec["reasons"]] == ["drop"]
    assert [r["id"] for r in rec["cautions"]] == ["line"]
    tie = svc.compare([take(1, row("x", 50.0)), take(2, row("x", 51.0))])["recommendation"]
    assert tie["clip_id"] is None and "Too close to call" in tie["text"]
    none = svc.compare([take(1, row("x", 50.0)), take(2, row("y", 51.0))])["recommendation"]
    assert none["clip_id"] is None and "cannot be ranked" in none["text"]


# --- files + declarations -------------------------------------------------------------------
def test_upload_names_stay_inside_the_upload_folder(tmp_path: Path) -> None:
    for name in ("../../etc/take.mov", "..\\..\\take.mov", "/abs/take.mov"):
        p = svc.upload_target(name, tmp_path)
        assert p.name == "take.mov" and svc.is_upload(p, tmp_path)
    assert not svc.is_upload(tmp_path / "1" / "proxy.mp4", tmp_path)
    for bad in ("notes.txt", "noext", ".mp4"):
        with pytest.raises(SubmitError):
            svc.upload_target(bad, tmp_path)


def test_declarations_are_checked() -> None:
    svc.check_declaration("video", "scene", "hero_intro", "heroism")
    for args, field in [
        (("video", "scene", "nope", None), "scene_type"),
        (("audio", "scene", "hero_intro", None), "content"),
        (("video", "song", "hero_intro", None), "scene_type"),
        (("audio", "bgm", "hero_intro", "nope"), "intended_emotion"),
    ]:
        with pytest.raises(SubmitError) as e:
            svc.check_declaration(*args)
        assert e.value.field == field
