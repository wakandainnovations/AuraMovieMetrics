"""P14 Virtual Audience + scores, unit level: taxonomy validation, rubric criterion maths, the
fatigue/recovery dynamics, and a synthetic film whose engagement must dip in a drag stretch and
peak at a mass moment (no DB, no models)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from amm.pipeline.profiles import load_pipeline_config
from amm.services import audience_model as am
from amm.services import scene_scores as ss
from amm.services.scene_signals import SIGNALS, SceneCtx, evaluate
from amm.stages.audience_model import AudienceConfig, AudienceModelStage
from amm.taxonomy.audience import Criterion, load_audience, load_rubrics
from amm.taxonomy.loader import load_emotions, load_scene_types

KEY_TYPES = (
    "hero_intro",
    "hero_buildup",
    "villain_intro",
    "villain_buildup",
    "interval_block",
    "climax",
    "fight",
    "song",
    "comedy_track",
    "emotional_breakdown",
    "romance",
    "twist_reveal",
    "opening",
)


def params() -> am.Params:
    raw = load_pipeline_config().raw_stage_config("audience_model", "standard")
    return AudienceModelStage.params(AudienceConfig.model_validate(raw))


# --------------------------------------------------------------------------------------------
# taxonomy
# --------------------------------------------------------------------------------------------
def test_every_key_scene_type_has_a_rubric_with_known_signals() -> None:
    rb = load_rubrics()
    for t in KEY_TYPES:
        r = rb.for_type(t)
        assert r is not None, t
        assert all(c.signal in SIGNALS for c in r.criteria)
        assert all(c.why and c.weight > 0 for c in r.criteria)
    ids = {t.id for t in load_scene_types().scene_types}
    assert all(set(r.applies_to) <= ids for r in rb.rubrics)


def test_audience_taxonomy_names_resolve() -> None:
    tax = load_audience()
    fams = {f.id for f in load_emotions().families}
    for r in tax.reactions.values():
        assert set(r.weights) <= set(am.FEATURES)
    for spread in tax.induced.reactions_to_induced.values():
        assert set(spread) <= fams
    assert tax.norm("fight")[0] == "fight" and tax.norm("nonsense")[0] == "default"


def test_signal_params_are_checked() -> None:
    spec = SIGNALS["reaction"]
    spec.check({"kind": "whistle", "stat": "max"}, set())
    spec.check({"kind": ["whistle", "gasp"], "stat": "per_min"}, set())
    with pytest.raises(ValueError, match="bad kind"):
        spec.check({"kind": "yodel", "stat": "max"}, set())
    with pytest.raises(ValueError, match="missing param"):
        spec.check({"kind": "laugh"}, set())
    with pytest.raises(ValueError, match="bad families"):
        SIGNALS["induced_share"].check({"families": ["nope"]}, {"joy"})


def test_criterion_modes() -> None:
    def c(mode: str, target: tuple[float, float], tol: float | None = None) -> Criterion:
        return Criterion(
            id="x",
            label="x",
            signal="duration_s",
            weight=1,
            mode=mode,
            target=target,
            tolerance=tol,
            why="w",
        )

    up, down, rng = c("up", (0, 10)), c("down", (0, 10)), c("range", (10, 20), 10)
    assert up.score(-1) == 0 and up.score(5) == 0.5 and up.score(99) == 1
    assert down.score(0) == 1 and down.score(10) == 0
    assert rng.score(15) == 1 and rng.score(25) == pytest.approx(0.5) and rng.score(0) == 0


# --------------------------------------------------------------------------------------------
# dynamics
# --------------------------------------------------------------------------------------------
def test_fatigue_builds_on_a_flat_stretch_and_recovers_on_a_peak() -> None:
    p = params()
    n = 900
    g = am.Grid(np.arange(n, dtype=float), 1.0, np.zeros(n, dtype=np.int64))
    s = np.full(n, 0.15)
    s[600:700] = 0.95  # a peak after 10 dull minutes
    f = {k: s.copy() if k == "arousal" else np.zeros(n) for k in am.STIMULUS}
    p2 = am.Params(**{**p.__dict__, "contrast": 0.0, "stimulus_weights": {"arousal": 1.0}})
    d = am.dynamics(f, np.zeros(n), g, p2, None)
    assert d.fatigue[590] > d.fatigue[60] + 0.3  # fatigue grew over the dull stretch
    assert d.fatigue[699] < d.fatigue[599] * 0.5  # …and the peak burned it off
    assert d.engagement[650] > d.engagement[500] + 30
    assert d.risk[590] > 0.5 and d.drops, "the dull stretch is a phone-check window"
    assert d.contrib["arousal"][650] == pytest.approx(1.0)
    # the interval resets fatigue
    d2 = am.dynamics(f, np.zeros(n), g, p2, 400.0)
    assert d2.fatigue[401] < 0.05 < d.fatigue[401]


# --------------------------------------------------------------------------------------------
# a synthetic film: a drag stretch and a mass moment
# --------------------------------------------------------------------------------------------
def synthetic() -> am.Inputs:
    """0-300 s ordinary; 300-900 s one 10-minute exposition scene with nothing happening;
    900-1100 s the hero's mass scene (hero theme + drop, punch line, cheering, LLM heroism)."""
    t = np.arange(0, 1200, 0.5)
    rng = np.random.default_rng(0)
    drag = (t >= 300) & (t < 900)
    mass = (t >= 900) & (t < 1100)
    arousal = np.where(drag, 0.25, 0.5) + np.where(mass, 0.35, 0) + rng.normal(0, 0.02, t.size)
    inten = np.where(drag, 10, 35) + np.where(mass, 50, 0) + rng.normal(0, 2, t.size)
    t1 = np.arange(0, 1200, 1.0)
    cheer = np.where((t1 >= 960) & (t1 < 980), 0.6, 0.0)
    loud = np.where((t1 >= 900) & (t1 < 1100), -14.0, -24.0) + rng.normal(0, 0.5, t1.size)
    scenes = [
        am.SceneIn(1, 0, 0, 300, {"family_sentiment": 0.6}, "joy", "contentment", 40),
        am.SceneIn(
            2, 1, 300, 900, {"exposition": 0.7}, "calm", "reflection", 15, function="transition"
        ),
        am.SceneIn(
            3,
            2,
            900,
            1100,
            {"hero_buildup": 0.8},
            "heroism",
            "goosebumps",
            85,
            function="confrontation",
        ),
        am.SceneIn(4, 3, 1100, 1200, {}, None),
    ]
    return am.Inputs(
        duration=1200,
        series={
            "emotion.affect": {
                "t": t,
                "arousal": arousal,
                "intensity": inten,
                "valence": np.zeros(t.size),
            },
            "audio.events": {"t": t1, "cheering": cheer},
            "audio.loudness": {"t": t1, "short_term": loud},
        },
        scenes=scenes,
        lines=[am.LineIn(950, 954, {"punch": 0.9}), am.LineIn(400, 406, {"exposition": 0.8})],
        cues=[am.CueIn(930, 1000, "hero", {"heroic": 0.8}, [(955.0, 0.5)])],
        roles_on={"hero": [(920, 1090)], "lead": [(0, 200), (920, 1090)]},
    )


def run(inp: am.Inputs) -> tuple[am.Grid, am.Dynamics, dict[str, np.ndarray], list[dict[str, Any]]]:
    tax = load_audience()
    p = params()
    g = am.make_grid(inp, p.step_s)
    f, _missing = am.features(inp, g, p.onset_tau_s)
    over = am.overrun_series(inp, g, tax.norm, p)
    d = am.dynamics(f, over, g, p, None)
    f |= {
        "low_attention": 1 - d.attention,
        "fatigue": d.fatigue,
        "overrun": over,
        "failed_comedy": f["comedy_scene"] * 0,
    }
    rx = am.reactions(f, tax)
    return g, d, rx, am.reaction_markers(rx, f, g, tax, inp)


def test_engagement_dips_on_drag_and_peaks_on_the_mass_moment() -> None:
    inp = synthetic()
    _g, d, rx, markers = run(inp)
    e = d.engagement
    drag_tail, mass = e[700:900].mean(), e[930:1060].mean()
    assert mass > drag_tail + 25, (mass, drag_tail)
    assert e[300:900].mean() < e[0:300].mean()
    assert int(np.argmax(e)) in range(900, 1100)
    assert d.overrun[850] > 0 and d.fatigue[880] > d.fatigue[320]
    whistles = [m for m in markers if m["kind"] == "whistle"]
    assert whistles and all(900 <= m["t"] < 1110 for m in whistles)
    assert whistles[0]["why"] and whistles[0]["inputs"]
    assert rx["boredom"][700:900].mean() > rx["boredom"][930:1060].mean()


def test_scene_views_and_scores_are_explained() -> None:
    inp = synthetic()
    tax, rubrics = load_audience(), load_rubrics()
    families = [f.id for f in load_emotions().families]
    g, d, rx, markers = run(inp)
    f, _ = am.features(inp, g)
    ind = am.induced(inp, g, f, rx, families, tax)
    med = float(np.median(d.engagement))
    views = [
        am.scene_engagement(k, sc, g, d, rx, markers, tax.norm, med)
        for k, sc in enumerate(inp.scenes)
    ]
    aud = [am.scene_audience(k, sc, g, ind, d, rx) for k, sc in enumerate(inp.scenes)]
    assert aud[2]["family"] == "heroism" and aud[2]["sources"]["llm"]["agrees"]
    assert "heroism" in aud[2]["rationale"]
    assert views[1]["overrun_s"] > 0 and "norm" in views[1]["rationale"]

    def ctx(k: int) -> SceneCtx:
        sc = inp.scenes[k]
        return SceneCtx(
            idx=sc.idx,
            start=sc.start,
            end=sc.end,
            film_duration=1200,
            types=sc.types,
            visual={},
            expressed={},
            llm={"narrative_function": {"primary": sc.function}},
            engagement=views[k],
            audience=aud[k],
            shots=[],
            lines=[
                {"start": ln.start, "end": ln.end, "kinds": ln.impact, "words": 8}
                for ln in inp.lines
                if sc.start <= ln.start < sc.end
            ],
            events=[],
            roles_on=inp.roles_on,
            theme_cues=[
                {"start": c.start, "end": c.end, "role": c.role, "drops": [x for x, _ in c.drops]}
                for c in inp.cues
            ],
            series=inp.series,
        )

    film = ss.Film(med, 0.3)
    none = ss.NoveltyRef("none", None, [])
    drag_s = ss.score_scene(ctx(1), tax, rubrics, film, None, none)
    mass_s = ss.score_scene(ctx(2), tax, rubrics, film, None, none)
    assert drag_s["drag"]["flag"] and "longer than" in drag_s["drag"]["rationale"]
    assert not mass_s["drag"]["flag"]
    # as long as the drag stretch, but it holds better than most of the film: a set piece
    long = ctx(1)
    assert long.engagement is not None
    long.engagement = {**long.engagement, "mean": med + 5, "slope_per_min": -2.0}
    assert not ss.score_scene(long, tax, rubrics, film, None, none)["drag"]["flag"]
    assert mass_s["emotion"]["value"] > drag_s["emotion"]["value"] + 20
    assert drag_s["skippable"]["value"] > mass_s["skippable"]["value"]
    rb = mass_s["rubrics"][0]
    assert rb["id"] == "hero_buildup" and rb["value"] > 60
    theme = next(c for c in rb["criteria"] if c["id"] == "theme")
    assert theme["score"] == 100 and "drops" in theme["detail"]
    low = next(c for c in rb["criteria"] if c["id"] == "low_angle")
    assert low["score"] is None and rb["coverage"] < 1  # no cinematography → skipped, not 0
    for s in (mass_s["emotion"], mass_s["memorability"], mass_s["craft"]["pacing"]):
        assert s["rationale"] and s["inputs"]
    assert mass_s["craft"]["bgm_fit"]["value"] is None  # no music source in `expressed`
    assert drag_s["novelty"]["value"] is None and drag_s["novelty"]["basis"] == "none"
    v, detail = evaluate("theme_cue", ctx(0), {"role": "hero"})
    assert v == 0.0 and "no hero theme" in detail


def test_novelty_centres_embeddings() -> None:
    rng = np.random.default_rng(1)
    base = rng.normal(size=16)
    refs = np.stack([base + 0.05 * rng.normal(size=16) for _ in range(6)])
    refs /= np.linalg.norm(refs, axis=1, keepdims=True)
    meta = [
        {"idx": i, "type": "fight", "movie_id": 9, "title": "Ref", "label": "hit"} for i in range(6)
    ]
    ref = ss.NoveltyRef("library", refs, meta)
    cfg = load_audience().scores.novelty
    same = ss.novelty(refs[2], "fight", 0, ref, cfg)
    odd = base - 0.6 * refs.mean(0) + rng.normal(size=16)
    odd /= np.linalg.norm(odd)
    other = ss.novelty(odd, "fight", 0, ref, cfg)
    assert same["value"] == 0.0 and same["nearest"][0]["similarity"] > 0.99
    assert other["value"] > same["value"] and other["inputs"]["same_type"]
