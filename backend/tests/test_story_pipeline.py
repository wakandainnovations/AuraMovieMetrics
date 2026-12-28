"""P13 LLM stages end to end on a synthetic six-scene film, replaying **recorded** Claude
responses (`tests/fixtures/llm/p13/`). No live API calls.

The film: Arjun (hero) arrives at a village to cheers; Vikram (villain) threatens farmers; Arjun
meets Meera at the temple, a conversation the segmentation cut in two (a weak boundary at 300 s,
a merge candidate); a long last scene holds both the interval confrontation and the climax fight
(a split candidate at 470 s). Two BGM themes play under Arjun and Vikram.

To re-record after changing a prompt or the evidence (costs a few cents, needs a key):
`AMM_LLM_RECORD=1 uv run pytest tests/test_story_pipeline.py` writes the fixtures, then commit
them. Without it, a fixture miss fails loudly, naming the request.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import (
    AudioSegment,
    BgmCue,
    Character,
    FaceTrack,
    LlmCall,
    Movie,
    Scene,
    Shot,
    Utterance,
)
from amm.pipeline import default_registry
from amm.pipeline.profiles import load_pipeline_config
from amm.pipeline.stage import MovieInfo, StageContext
from amm.services import scenes as scenes_svc

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures" / "llm" / "p13"
RECORD = os.environ.get("AMM_LLM_RECORD") == "1"
DURATION = 600.0

LINES: list[tuple[float, str, str]] = [
    # scene 1 (0-100): hero intro
    (12, "Raju", "He is back! Arjun is back in our village!"),
    (25, "Crowd", "Arjun! Arjun! Arjun!"),
    (48, "Arjun", "I left this village as a boy. I return as its son."),
    (70, "Arjun", "Nobody here will bow their head again."),
    # scene 2 (100-200): villain intro
    (112, "Vikram", "This land is mine. Sign the papers or lose your hands."),
    (130, "Raju", "Please, sir, we have farmed here for three generations."),
    (150, "Vikram", "Then the fourth generation will beg on the street."),
    (175, "Vikram", "Burn the granary. Let them learn."),
    # scene 3 (200-300) + scene 4 (300-360): one temple conversation, cut in two
    (215, "Meera", "You still remember the temple bells, Arjun?"),
    (240, "Arjun", "I remember the girl who rang them too loudly."),
    (275, "Meera", "Vikram's men watch this temple. Be careful."),
    (305, "Arjun", "Careful is what kept this village on its knees."),
    (330, "Meera", "Then promise me you will come back alive."),
    # scene 5 (360-600): interval confrontation, then the climax fight
    (380, "Arjun", "Touch one more farmer, Vikram, and this land will be your grave."),
    (405, "Vikram", "You talk like a hero. Heroes die first."),
    (440, "Arjun", "Then come and try."),
    # scene 6 (470-600): months later, the climax fight on the festival night
    (478, "Raju", "Six months have passed. Tonight, at the temple festival, Vikram comes for him."),
    (500, "Vikram", "Kill him! Everyone, kill him!"),
    (560, "Arjun", "This village belongs to the people who sweat on it."),
    (585, "Raju", "Vikram is finished! We are free!"),
]
CHARS = [  # name, actor, gender, lead_rank, (start, end) spans on screen
    ("Arjun", "Actor A", 2, 1, [(30, 95), (230, 355), (365, 470), (480, 598)]),
    ("Meera", "Actor M", 1, 2, [(205, 358)]),
    ("Vikram", "Actor V", 2, 3, [(102, 198), (370, 465), (490, 590)]),
    ("Raju", "Actor R", 2, None, [(5, 40), (120, 160), (575, 599)]),
]
CUES = [
    (0.0, 40.0, 1, "heroic"),
    (100.0, 140.0, 2, "scary"),
    (400.0, 430.0, 2, "scary"),
    (470.0, 520.0, 1, "heroic"),
    (560.0, 600.0, 1, "heroic"),
]


def _frame(path: Path, i: int) -> None:
    from PIL import Image, ImageDraw

    path.parent.mkdir(parents=True, exist_ok=True)
    t = 10 * i + 5
    scene = sum(t >= b for b in (100, 200, 360, 470))
    # sunlit village, dark villa, temple (pink stone, twice), red daylight square, night battle
    colours = [(200, 150, 60), (60, 40, 40), (180, 120, 160), (150, 40, 30), (15, 20, 60)]
    im = Image.new("RGB", (640, 360), colours[scene])
    d = ImageDraw.Draw(im)
    d.rectangle((40 + 8 * (i % 10), 120, 200 + 8 * (i % 10), 330), fill=(20, 20, 20))
    sky = {0: (240, 240, 240), 3: (250, 220, 120), 4: (230, 230, 255)}.get(scene, (90, 90, 90))
    d.ellipse((400, 60, 520, 180), fill=sky)
    if scene == 4:  # torches and fire in the night
        for x in (60, 300, 560):
            d.polygon([(x, 360), (x + 30, 250), (x + 60, 360)], fill=(255, 140, 20))
    im.save(path, "JPEG", quality=85)


def make_film(sf: sessionmaker[Session], st: Settings) -> int:
    with sf.begin() as s:
        m = Movie(
            title="Village Hero (test)",
            source_path="/nonexistent/test.mkv",
            duration_s=DURATION,
            fps=24,
            year=2024,
            languages=["en"],
        )
        s.add(m)
        s.flush()
        mid = m.id
    base = movie_dir(st.amm_data_dir, mid)
    shots = []
    with sf.begin() as s:
        for i in range(60):
            a, b = 10.0 * i, 10.0 * (i + 1)
            rel = f"keyframes/{i:05d}_{int((a + 5) * 1000):09d}.jpg"
            _frame(base / rel, i)
            kf = [{"t": a + 5, "jpg": rel, "kind": "mid", "webp": rel}]
            s.add(Shot(movie_id=mid, idx=i, start_s=a, end_s=b, keyframe_files=kf))
            shots.append({"idx": i, "start_s": a, "end_s": b})
        chars: dict[str, int] = {}
        for name, actor, gender, rank, spans in CHARS:
            on = sum(e - a for a, e in spans)
            c = Character(
                movie_id=mid,
                character_name=name,
                screen_time_s=on,
                is_lead=rank is not None,
                lead_rank=rank,
                first_appearance_s=spans[0][0],
                stats={
                    "actor": actor,
                    "gender": gender,
                    "dialogue": {"lines": sum(1 for x in LINES if x[1] == name), "words": 40},
                },
            )
            s.add(c)
            s.flush()
            chars[name] = c.id
        t_id = 0
        for name, _, _, _, spans in CHARS:
            for a, e in spans:
                t_id += 1
                s.add(
                    FaceTrack(
                        movie_id=mid, track_id=t_id, start_s=a, end_s=e, character_id=chars[name]
                    )
                )
        for k, (t, who, text) in enumerate(LINES):
            s.add(
                Utterance(
                    movie_id=mid,
                    idx=k,
                    start_s=t,
                    end_s=t + 3.0,
                    kind="dialogue",
                    speaker_cluster=f"S{k % 4}",
                    character=None if who == "Crowd" else who,
                    text_original=text,
                    text_en=text,
                    language="en",
                    words=[],
                )
            )
        for a, b, theme, mood in CUES:
            s.add(
                BgmCue(
                    movie_id=mid,
                    start_s=a,
                    end_s=b,
                    theme_id=theme,
                    energy=0.8,
                    mood={mood: 0.7},
                    data={"recurring": True, "theme_size": 3},
                )
            )
        for a, b, lbl in (
            (0, 100, "speech_over_music"),
            (100, 200, "speech"),
            (200, 360, "speech"),
            (360, 465, "speech_over_music"),
            (465, 472, "silence"),
            (472, 600, "speech_over_music"),
        ):
            s.add(AudioSegment(movie_id=mid, start_s=a, end_s=b, label=lbl, confidence=0.9))

    (base / "shots").mkdir(parents=True, exist_ok=True)
    (base / "shots" / "shots.json").write_text(json.dumps({"shots": shots}))
    # the automatic plan: strong boundaries at 100/200/360, a weak one at 300 (same talk), and a
    # strong-but-unchosen shot boundary at 470 inside the long last scene
    bounds = [10.0 * i for i in range(1, 60)]
    scores = [0.15] * 59
    for t, sc in ((100, 0.9), (200, 0.85), (300, 0.42), (360, 0.8), (470, 0.48)):
        scores[int(t // 10) - 1] = sc
    chosen = [
        scenes_svc.Choice(t, c, "auto", "visual", {"visual": c}, int(t // 10))
        for t, c in ((100.0, 0.9), (200.0, 0.85), (300.0, 0.42), (360.0, 0.8))
    ]
    plan = scenes_svc.ScenePlan(
        duration=DURATION,
        bounds=bounds,
        scores=scores,
        signals={"visual": scores},
        weights={"visual": 1.0},
        chosen=chosen,
        config={"min_scene_s": 8.0, "snap_s": 1.0},
    )
    (base / "scenes").mkdir(parents=True, exist_ok=True)
    (base / scenes_svc.PLAN_JSON).write_text(json.dumps(plan.to_json()))
    with sf.begin() as s:
        scenes_svc.rederive(s, base, mid)
    return mid


def _ctx(
    sf: sessionmaker[Session], st: Settings, mid: int, stage: str, **override: Any
) -> StageContext:
    reg = default_registry()
    pcfg = load_pipeline_config()
    raw = (
        pcfg.raw_stage_config(stage, "standard")
        | {"provider": "fixture", "fixtures": str(FIX)}
        | override
    )
    cfg = reg.get(stage).config_model.model_validate(raw)
    info = MovieInfo(
        mid,
        "Village Hero (test)",
        Path("/nonexistent/test.mkv"),
        None,
        DURATION,
        ("en",),
        "standard",
    )
    return StageContext(
        info,
        movie_dir(st.amm_data_dir, mid),
        cfg,
        {"cinematography": {"letterbox": [0.0, 1.0]}},
        stage,
        "test",
        _sessions=sf,
    )


@pytest.fixture
def recording(monkeypatch: pytest.MonkeyPatch) -> None:
    """With AMM_LLM_RECORD=1: stages talk to Claude and save fixtures; else replay."""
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


@pytest.fixture
def auto_is_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prices are Claude's, as with a key. Nothing is called: the stages replay fixtures."""
    monkeypatch.setattr("amm.stages._llm.auto_provider", lambda _s: "claude")


def _run(stage: str, ctx: StageContext) -> dict[str, Any]:
    return default_registry().get(stage)().run(ctx)


def test_llm_stages_end_to_end(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    recording: None,
    auto_is_claude: None,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = pipe_settings
    mid = make_film(sf, st)
    with sf() as s:
        assert [(x.start_s, x.end_s) for x in s.scalars(select(Scene).order_by(Scene.idx))] == [
            (0, 100),
            (100, 200),
            (200, 300),
            (300, 360),
            (360, 600),
        ]

    # dry run before anything: every call priced, nothing cached, within the default budget
    r = client.get(f"/api/movies/{mid}/llm/estimate")
    assert r.status_code == 200
    est = r.json()
    by = {x["stage"]: x for x in est["stages"]}
    assert by["scene_understanding"]["calls"] == 5 and by["scene_understanding"]["images"] >= 20
    # default profile: only the weak 300 s boundary is a candidate (the long last scene is not
    # past split_above_s=240 until the run below lowers it)
    assert by["refine_scenes"]["calls"] == 1 and by["refine_scenes"]["note"].startswith("1 cand")
    assert by["roles"]["calls"] == 1 and by["movie_synthesis"]["calls"] == 1
    assert est["within_budget"] and est["spent_usd"] == 0.0

    # 1. refine: merge the temple talk back together, split interval from climax
    out = _run("refine_scenes", _ctx(sf, st, mid, "refine_scenes", split_above_s=200.0))
    ref = json.loads((movie_dir(st.amm_data_dir, mid) / scenes_svc.REFINEMENTS_JSON).read_text())
    ops = {(a["op"], a["t"]) for a in ref["applied"]}
    assert ("merge", 300.0) in ops and ("split", 470.0) in ops, ref
    assert out["merges"] == 1 and out["splits"] == 1
    with sf() as s:
        spans = [
            (x.start_s, x.end_s, x.source) for x in s.scalars(select(Scene).order_by(Scene.idx))
        ]
    assert [(a, b) for a, b, _ in spans] == [
        (0, 100),
        (100, 200),
        (200, 360),
        (360, 470),
        (470, 600),
    ]
    assert spans[-1][2] == "refined"
    # a human edit re-derive keeps the refinements
    with sf.begin() as s:
        scenes_svc.rederive(s, movie_dir(st.amm_data_dir, mid), mid)
        assert s.scalar(select(Scene.end_s).where(Scene.movie_id == mid, Scene.idx == 2)) == 360

    # 2. scene understanding: every scene typed and summarised, impacts on lines
    out = _run("scene_understanding", _ctx(sf, st, mid, "scene_understanding"))
    assert out["scenes"] == 5 and out["impact_lines"] >= 3
    with sf() as s:
        rows = list(s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx)))
        assert all(r.summary and r.scene_types and r.genre_mix for r in rows)
        assert abs(sum(rows[0].genre_mix.values()) - 1.0) < 0.02
        types = [{t["type"] for t in r.scene_types} for r in rows]
        assert "hero_intro" in types[0]
        assert "climax" in types[4] or "fight" in types[4]
        a = rows[1].llm_analysis
        assert a["induced_emotion"]["family"] and a["expressed_emotion"]["family"]
        assert a["meta"]["prompt"] == "scene_understanding-v1"
        impacts = {
            u.idx: u.impact
            for u in s.scalars(select(Utterance).where(Utterance.movie_id == mid))
            if u.impact
        }
        assert 13 in impacts and impacts[13]["kinds"]  # "…this land will be your grave."
        assert impacts[13]["top"] in ("punch", "threat")

    # 3. roles: hero, heroine, villain; themes linked; key segments found
    out = _run("roles", _ctx(sf, st, mid, "roles"))
    with sf() as s:
        roles = {
            c.character_name: c.story_role
            for c in s.scalars(select(Character).where(Character.movie_id == mid))
        }
        assert roles["Arjun"] == "hero" and roles["Meera"] == "heroine"
        assert roles["Vikram"] == "villain"
        cue_roles = {
            (c.theme_id, c.theme_role)
            for c in s.scalars(select(BgmCue).where(BgmCue.movie_id == mid))
        }
        assert (1, "hero") in cue_roles and (2, "villain") in cue_roles
        mv = s.get(Movie, mid)
        assert mv is not None
        story = mv.story
        kinds = {k["kind"]: k for k in story["key_segments"]}
        assert kinds["hero_intro"]["start_scene"] == 0
        assert kinds["climax"]["start_s"] >= 470
        # (a 10-minute test film has no interval; the real-film run checks that one)
        assert {"villain_intro", "climax"} & set(kinds)
        s3 = s.scalars(select(Scene).where(Scene.movie_id == mid, Scene.idx == 0)).one()
        assert any(t["type"] == "hero_intro" for t in s3.scene_types)

    # 4. synthesis
    out = _run("movie_synthesis", _ctx(sf, st, mid, "movie_synthesis"))
    with sf() as s:
        mv = s.get(Movie, mid)
        assert mv is not None
        syn = mv.story["synthesis"]
    assert syn["logline"] and syn["plot_summary"] and syn["acts"]
    assert syn["genre"]["primary"] in ("action", "drama")
    assert syn["what_worked"] and syn["what_didnt"]

    # every call is logged; a re-run is served from the cache (free)
    with sf() as s:
        n_live = s.scalar(
            select(LlmCall.id).where(LlmCall.movie_id == mid, LlmCall.cached.is_(False)).limit(1)
        )
        assert n_live is not None

    # a second full pass reads nothing the first one wrote downstream of each stage (character
    # rows, BGM theme roles, key-segment scene types), so every answer comes from the cache
    def live_calls() -> int:
        with sf() as s:
            return len(
                list(
                    s.scalars(
                        select(LlmCall.id).where(LlmCall.movie_id == mid, LlmCall.cached.is_(False))
                    )
                )
            )

    n_live = live_calls()
    _run("refine_scenes", _ctx(sf, st, mid, "refine_scenes", split_above_s=200.0))
    again = _run("scene_understanding", _ctx(sf, st, mid, "scene_understanding"))
    assert again["live_calls"] == 0 and again["cost_usd"] == 0.0
    _run("roles", _ctx(sf, st, mid, "roles"))
    _run("movie_synthesis", _ctx(sf, st, mid, "movie_synthesis"))
    assert live_calls() == n_live

    # API: story, segments with LLM fields + impact, transcript impact, estimate now cached
    sto = client.get(f"/api/movies/{mid}/story").json()
    assert {c["story_role"] for c in sto["characters"]} >= {"hero", "heroine", "villain"}
    assert sto["synthesis"]["logline"] and sto["key_segments"]
    kinds = client.get(f"/api/movies/{mid}/segments", params={"kinds": "scene,utterance"}).json()[
        "kinds"
    ]
    seg = kinds["scene"]["items"]
    assert seg[0]["data"]["llm"]["summary"] and seg[0]["data"]["genre_mix"]
    assert seg[0]["data"]["scene_types"][0]["why"]
    utt = kinds["utterance"]["items"]
    assert any(u["data"]["impact"] for u in utt)
    tr = client.get(f"/api/movies/{mid}/transcript").json()
    assert any(line.get("impact") for line in tr["items"])
    # the estimate prices what the profile's provider would send; point it at the fixture
    # provider the stages ran with, so it sees their cached answers
    from amm.services import llm_costs

    real_cfg = llm_costs._cfg
    monkeypatch.setattr(
        llm_costs,
        "_cfg",
        lambda *a: real_cfg(*a).model_copy(update={"provider": "fixture", "fixtures": str(FIX)}),
    )
    est2 = client.get(f"/api/movies/{mid}/llm/estimate").json()
    by2 = {x["stage"]: x for x in est2["stages"]}
    assert by2["scene_understanding"]["cached_calls"] == by2["scene_understanding"]["calls"]
    assert by2["scene_understanding"]["cost_usd"] == 0.0
    costs = client.get("/api/llm/costs").json()
    assert costs["totals"]["calls"] >= 8 and costs["totals"]["cached_calls"] >= 5
    assert {p["purpose"] for p in costs["by_purpose"]} >= {"scene_understanding", "roles"}


def test_budget_blocks_the_run_and_can_be_raised(
    sf: sessionmaker[Session], pipe_settings: Settings, auto_is_claude: None, client: TestClient
) -> None:
    mid = make_film(sf, pipe_settings)
    with sf.begin() as s:  # pretend $9.99 was already spent on this movie
        s.add(
            LlmCall(
                movie_id=mid,
                provider="claude",
                model="claude-sonnet-5-5",
                purpose="translate-v1",
                prompt_hash="x",
                cost_usd=9.99,
            )
        )
    r = client.get(f"/api/movies/{mid}/llm/estimate").json()
    assert r["spent_usd"] == pytest.approx(9.99) and not r["within_budget"]
    run = client.post(f"/api/movies/{mid}/llm/run", json={})
    assert run.status_code == 402 and "budget" in run.json()["detail"]
    b = client.put(f"/api/movies/{mid}/llm/budget", json={"budget_usd": 50}).json()
    assert b["budget_usd"] == 50 and b["custom"]
    est = client.get(f"/api/movies/{mid}/llm/estimate").json()
    too_low = client.post(f"/api/movies/{mid}/llm/run", json={"max_cost_usd": est["total_usd"] / 4})
    assert too_low.status_code == 409
    ok = client.post(f"/api/movies/{mid}/llm/run", json={"max_cost_usd": est["total_usd"]})
    assert ok.status_code == 201
    plan = ok.json()["job"]
    assert plan["kind"] == "llm"
    # a second run while that job is queued is refused
    assert client.post(f"/api/movies/{mid}/llm/run", json={}).status_code == 409
    # the Budget gate itself refuses a live Claude call past the cap
    from amm.llm.budget import Budget, BudgetExceeded

    bud = Budget(mid, sf, cap_usd=10.0)
    with pytest.raises(BudgetExceeded, match="budget"):
        bud.check(
            "system " * 500,
            "user " * 2000,
            purpose="scene_understanding-v1",
            model="claude-sonnet-5-5",
            provider="claude",
        )
    assert bud.check("s", "u", purpose="x-v1", model="m", provider="ollama") >= 0.0
