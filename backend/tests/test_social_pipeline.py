# ruff: noqa: E501  (fixture SQL rows read best one per line)
"""P18 end to end on fixture rows: a throwaway "AuraSocialMediaService" schema (tracked release,
managed entity, X posts with text, YouTube videos + comments, analyser labels, Claude rescores,
aspect summaries), a synthetic film in our schema, then `social_link` → `social_validation`, the
Validation API and the tuner. No live APIs: the LLM is a stand-in returning fixed answers."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Movie, Scene, SocialLink, SocialPost, Song, ValidationResult
from amm.llm.provider import LLMResult
from amm.pipeline import default_registry
from amm.pipeline.profiles import load_pipeline_config
from amm.pipeline.stage import MovieInfo, StageContext
from tests.test_report_api import DUR, make_film
from tests.test_report_api import run_stage as run_scorecard

pytestmark = pytest.mark.db

TITLE = "Thee Pidi"
REL = datetime(2026, 11, 20)

SUMMARIES = [
    "Arun meets his family at the village temple festival",
    "A tense courtroom hearing where the lawyer cross-examines the witness",
    "A comic chase through the vegetable market",
    "The song Kanmani plays as Arun and Meera fall in love",
    "A black and white flashback of Meera's childhood",
    "Arun confronts the corrupt minister at a press meet",
    "Meera is kidnapped at the railway station at night",
    "The climax fight in the burning warehouse",
]
SONGS = [  # (start, end, title, roman lyric lines)
    (900.0, 1100.0, "Kanmani", ["kanmani kanmani en uyire", "vaanam engum un mugam"]),
    (1500.0, 1650.0, "Theeye", ["theeye theeye ennai erikkum"]),
    (1900.0, 2050.0, None, ["kutti kutti paattu paadu"]),
]


def _ddl(schema: str) -> list[str]:
    q = f'"{schema}"'
    return [
        f"CREATE SCHEMA {q}",
        f"""CREATE TABLE {q}.tracked_releases (id bigint, tmdb_id bigint, entity_name text,
            title text, original_title text, release_date date, language text, keywords text,
            context_terms text, excluded boolean)""",
        f"CREATE TABLE {q}.managed_entities (id bigint, name text, type text, release_date date, language text)",
        f"""CREATE TABLE {q}.x_posts_all (id varchar, entity varchar, text text,
            created_at timestamp, author text, permalink text, language text, content_intent text,
            author_type text, is_promotional boolean, is_retweet boolean, likes_count int,
            comment_count int, shares_count int, views_count int)""",
        f"""CREATE TABLE {q}.youtube_comments_all (id varchar, entity text, text text,
            published_at timestamptz, author text, permalink text, language text,
            content_intent text, author_type text, is_promotional boolean, video_id varchar,
            video_title text, likes_count int, reply_count int)""",
        f"""CREATE TABLE {q}.youtube_videos (id text, entity text, video_id text, title text,
            channel_title text, published_at timestamptz, permalink text, view_count bigint,
            like_count bigint, comment_count bigint)""",
        f"""CREATE TABLE {q}.mentions_all (id bigint, managed_entity_id bigint, platform varchar,
            post_id varchar, content text, author text, post_date timestamp, sentiment varchar,
            sentiment_score smallint, permalink text, review_aspect_category text)""",
        f"CREATE TABLE {q}.mention_entities_all (mention_id bigint, managed_entity_id bigint)",
        f"""CREATE TABLE {q}.claude_mention_scores (mention_id bigint, entity_id bigint,
            aura_sentiment text, aura_score int, claude_final_score int,
            claude_irrelevant boolean, claude_is_promotional boolean)""",
        f"""CREATE TABLE {q}.film_audience_feedback (id bigint, managed_entity_id bigint,
            polarity text, aspect text, subject text, detail text, post_count int,
            people_count int, share_pct numeric, sample_mention_ids bigint[],
            analysed_at timestamptz)""",
    ]


# (text, label, score, aspect, likes): one X post + its analyser mention each
POSTS: list[tuple[str, str, int, str | None, int]] = [
    ("Kanmani song is on loop, pure melody", "POSITIVE", 92, "MUSIC_SONGS", 400),
    ("kanmani kanmani en uyire 😍 stuck in my head", "POSITIVE", 90, "MUSIC_SONGS", 120),
    ("Kanmani is the best song of the year", "POSITIVE", 95, "MUSIC_SONGS", 900),
    ("Theeye song is loud and annoying, skip it", "NEGATIVE", 25, "MUSIC_SONGS", 40),
    ("Theeye theeye ennai erikkum was so boring", "NEGATIVE", 30, "MUSIC_SONGS", 10),
    ("kutti kutti paattu paadu is cute", "POSITIVE", 78, "MUSIC_SONGS", 15),
    ("my kid sings kutti kutti paattu paadu all day", "POSITIVE", 74, "MUSIC_SONGS", 12),
    ("kutti kutti paattu paadu is fine, nothing special", "NEUTRAL", 60, "MUSIC_SONGS", 3),
    ("Theeye song is pure noise", "NEGATIVE", 28, "MUSIC_SONGS", 8),
    ("The courtroom cross examination scene was gripping", "POSITIVE", 88, None, 300),
    ("That courtroom hearing gave me goosebumps", "POSITIVE", 86, None, 80),
    ("The black and white childhood flashback was beautiful", "POSITIVE", 84, None, 60),
    ("the comic chase in the vegetable market was silly and boring", "NEGATIVE", 32, None, 20),
    ("Climax fight in the burning warehouse is mass", "POSITIVE", 91, "CLIMAX", 700),
    ("The kidnapping at the railway station at night was predictable", "NEGATIVE", 35, None, 25),
    ("this ends now dialogue is fire", "POSITIVE", 89, None, 200),
    ("Actor Thee Pidi was brilliant as Hero", "POSITIVE", 90, "ACTING_CAST_PERFORMANCE", 150),
    ("First half was good but second half drags", "NEGATIVE", 40, "SECOND_HALF", 50),
    ("Overall a decent watch with family", "NEUTRAL", 62, None, 5),
    ("Thee Pidi trailer out now, book tickets", "NEUTRAL", 60, None, 0),
]


@pytest.fixture
def src_schema(pg_schema: tuple[str, Engine]) -> Iterator[str]:
    _, engine = pg_schema
    schema = f"amm_src_{uuid.uuid4().hex[:8]}"
    q = f'"{schema}"'
    with engine.begin() as c:
        for stmt in _ddl(schema):
            c.execute(text(stmt))
        c.execute(
            text(
                f"INSERT INTO {q}.managed_entities VALUES (77, 'Thee Pidi', 'MOVIE', :d, 'tamil')"
            ),
            {"d": REL.date()},
        )
        c.execute(
            text(
                f"INSERT INTO {q}.tracked_releases VALUES (5, 999, 'Thee Pidi', 'Thee Pidi', "
                f"'தீ பிடி', :d, 'tamil', 'TheePidi', 'Hero Actor', false), "
                f"(6, 1000, 'Thee Pidikkum', 'Thee Pidikkum', null, '2019-01-01', 'tamil', '', '', false)"
            ),
            {"d": REL.date()},
        )
        for i, (txt, label, score, aspect, likes) in enumerate(POSTS, 1):
            t = REL + timedelta(days=i % 5, hours=i)
            c.execute(
                text(
                    f"INSERT INTO {q}.x_posts_all VALUES (:id, 'Thee Pidi', :t, :ts, :a, :p, 'en', "
                    f":intent, 'fan', :promo, false, :likes, 2, 1, 0)"
                ),
                {
                    "id": f"x{i}",
                    "t": txt,
                    "ts": t,
                    "a": f"user{i}",
                    "p": f"https://x.com/{i}",
                    "intent": "promotion" if "book tickets" in txt else "opinion",
                    "promo": "book tickets" in txt,
                    "likes": likes,
                },
            )
            c.execute(
                text(
                    f"INSERT INTO {q}.mentions_all VALUES (:m, 77, 'X', :pid, :t, :a, :ts, :l, :s, :p, :asp)"
                ),
                {
                    "m": 100 + i,
                    "pid": f"x{i}",
                    "t": txt,
                    "a": f"user{i}",
                    "ts": t,
                    "l": label,
                    "s": score,
                    "p": f"https://x.com/{i}",
                    "asp": aspect,
                },
            )
        c.execute(
            text(
                f"INSERT INTO {q}.claude_mention_scores VALUES (117, 77, 'NEUTRAL', 60, 50, true, true)"
            )
        )
        c.execute(
            text(
                f"INSERT INTO {q}.youtube_videos VALUES "
                f"('1', 'Thee Pidi', 'vk', 'Kanmani Lyrical Video | Thee Pidi | Hero Actor', 'Music', :t, 'https://youtu.be/vk', 900000, 40000, 3), "
                f"('2', 'Thee Pidi', 'vt', 'Theeye - Lyric Video | Thee Pidi', 'Music', :t, 'https://youtu.be/vt', 50000, 900, 2), "
                f"('3', 'Thee Pidi', 'vr', 'Thee Pidi Official Trailer', 'Studio', :t, 'https://youtu.be/vr', 2000000, 60000, 1)"
            ),
            {"t": REL - timedelta(days=20)},
        )
        for cid, vid, vt, txt in [
            ("c1", "vk", "Kanmani Lyrical Video", "1:05 that line hits different"),
            ("c2", "vk", "Kanmani Lyrical Video", "beautiful melody, on repeat"),
            ("c3", "vt", "Theeye - Lyric Video", "too noisy, not good"),
            ("c4", "vr", "Thee Pidi Official Trailer", "2:10 the warehouse fight looks mass"),
        ]:
            c.execute(
                text(
                    f"INSERT INTO {q}.youtube_comments_all VALUES (:id, 'Thee Pidi', :t, :ts, 'yt', null, 'en', "
                    f"'opinion', 'fan', false, :v, :vt, 5, 0)"
                ),
                {"id": cid, "t": txt, "ts": REL - timedelta(days=10), "v": vid, "vt": vt},
            )
        c.execute(
            text(
                f"INSERT INTO {q}.film_audience_feedback VALUES "
                f"(1, 77, 'liked', 'scene', 'courtroom scenes', 'The courtroom face-offs are powerful', 9, 8, 4.0, ARRAY[107,108], now()), "
                f"(2, 77, 'disliked', 'second_half', null, 'The second half drags', 5, 5, 2.0, ARRAY[115], now()), "
                f"(3, 77, 'liked', 'song', 'Kanmani', 'The song Kanmani was well received', 7, 7, 3.0, ARRAY[101], now()), "
                f"(4, 77, 'liked', 'lead_performance', 'Hero', 'Hero carried the film', 6, 6, 2.0, ARRAY[]::bigint[], now())"
            ),
        )
    yield schema
    with engine.begin() as c:
        c.execute(text(f"DROP SCHEMA IF EXISTS {q} CASCADE"))


def _film(sf: sessionmaker[Session], st: Settings) -> int:
    mid = make_film(sf, st, TITLE, 4.0)
    with sf.begin() as s:
        s.execute(update(Movie).where(Movie.id == mid).values(year=2026, tmdb_id=None))
        for sc in s.scalars(select(Scene).where(Scene.movie_id == mid)):
            sc.summary = SUMMARIES[sc.idx]
            i = sc.idx
            sc.scores = {
                **(sc.scores or {}),
                "emotion": {
                    "value": [40, 80, 20, 60, 70, 55, 30, 90][i],
                    "inputs": {
                        "induced_intensity": [30, 85, 20, 60, 75, 50, 25, 95][i],
                        "engagement_p90": [70, 40, 65, 50, 45, 60, 55, 50][i],
                        "reaction_peak": [0.2, 0.6, 0.1, 0.5, 0.4, 0.3, 0.2, 0.9][i],
                    },
                },
            }
            # a human rating (Screening Room, P16) per scene: follows induced intensity
            s.add(
                Annotation(
                    movie_id=mid,
                    target_type="scene_emotion",
                    target_id=sc.id,
                    at_s=(sc.start_s + sc.end_s) / 2,
                    field="rating",
                    verdict="correct",
                    new_value={"intensity": [1, 5, 1, 3, 4, 3, 2, 5][i]},
                    author="local",
                )
            )
        s.query(Song).filter(Song.movie_id == mid).delete()
        for i, (a, b, title, lines) in enumerate(SONGS):
            s.add(
                Song(
                    movie_id=mid,
                    idx=i,
                    start_s=a,
                    end_s=b,
                    title=title,
                    presentation="performance",
                    scores={
                        "overall": {"value": [80.0, 45.0, 60.0][i]},
                        "virality": {"value": [85.0, 40.0, 50.0][i]},
                    },
                    lyrics={
                        "lines": [
                            {"start_s": a + 30 * k, "text": ln, "roman": ln}
                            for k, ln in enumerate(lines)
                        ],
                        "lyric_hook": {"text": lines[0], "roman": lines[0]},
                    },
                )
            )
    run_scorecard(sf, st, mid)
    return mid


def _ctx(
    sf: sessionmaker[Session], st: Settings, mid: int, stage: str, **over: Any
) -> StageContext:
    reg = default_registry()
    raw = {**load_pipeline_config().raw_stage_config(stage, "standard"), **over}
    cfg = reg.get(stage).config_model.model_validate(raw)
    info = MovieInfo(mid, TITLE, Path("/nonexistent/x.mkv"), None, DUR, ("ta",), "standard")
    return StageContext(info, movie_dir(st.amm_data_dir, mid), cfg, {}, stage, "test", _sessions=sf)


def run(
    sf: sessionmaker[Session], st: Settings, mid: int, schema: str, **over: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    reg = default_registry()
    a = reg.get("social_link")().run(_ctx(sf, st, mid, "social_link", source_schema=schema, **over))
    b = reg.get("social_validation")().run(_ctx(sf, st, mid, "social_validation"))
    return a, b


@pytest.fixture
def client(sf: sessionmaker[Session], pipe_settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_sessionmaker] = lambda: sf
    app.dependency_overrides[get_settings] = lambda: pipe_settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


class StandIn:
    """A recorded-answer stand-in for the LLM: accepts the best candidate, except for posts about
    a family outing (not about any scene)."""

    name = "fixture"
    model = "fixture"
    calls = 0

    def complete_json(
        self,
        system: str,
        user: Any,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult:
        StandIn.calls += 1
        answers = []
        for block in str(user).split("POST ")[1:]:
            n = int(block.split(":", 1)[0])
            ids = re.findall(r"^\s*-\s+([a-z_]+:[A-Za-z0-9_]+):", block, re.M)
            pick = None if "family" in block.split("CANDIDATES")[0] or not ids else ids[0]
            answers.append(
                {
                    "post": n,
                    "choice": pick,
                    "confidence": 0.9 if pick else 0.1,
                    "reason": "the post describes it" if pick else "not about a scene",
                }
            )
        return LLMResult(
            {"answers": answers}, "fixture", "fixture", input_tokens=10, output_tokens=10
        )


def test_social_link_and_validation(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    src_schema: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mid = _film(sf, pipe_settings)
    monkeypatch.setattr("amm.stages._llm.make_provider", lambda cfg, purpose: StandIn())
    a, b = run(sf, pipe_settings, mid, src_schema, provider="fixture")
    m = a["metrics"]
    assert a["available"] and m["posts"] >= 25 and m["links"] > m["posts"]
    assert m["songs_linked"] == 3 and m["scenes_linked"] >= 4
    with sf() as s:
        mv = s.get(Movie, mid)
        assert mv is not None and mv.social["match"]["tracked_release_id"] == 5
        assert mv.social["match"]["entity_name"] == "Thee Pidi" and mv.social["status"] == "linked"
        assert len(mv.social["candidates"]) >= 1
        n_posts = s.scalar(select(SocialPost.id).where(SocialPost.movie_id == mid).limit(1))
        assert n_posts is not None
        links = list(s.scalars(select(SocialLink).where(SocialLink.movie_id == mid)))
        assert all(lk.post_id is not None and 0 < lk.confidence <= 1 for lk in links)
        by = {(lk.target_type, lk.link_method) for lk in links}
        for want in [
            ("song", "song_title"),
            ("song", "lyric_quote"),
            ("song", "song_video"),
            ("scene", "description"),
            ("utterance", "dialogue_quote"),
            ("song", "feedback"),
            ("segment", "aspect"),
            ("character", "name"),
        ]:
            assert want in by, want
        assert ("scene", "llm") in by or StandIn.calls == 0
        vr = list(s.scalars(select(ValidationResult).where(ValidationResult.movie_id == mid)))
        assert vr and {v.target_type for v in vr} >= {"song", "scene", "movie"}
        assert all(v.model_version == "baseline" for v in vr)
    assert b["available"]
    sp = b["metrics"]["spearman"]
    assert sp["song.approval"] is not None and sp["song.approval"] > 0  # Kanmani loved, Theeye not
    assert (movie_dir(pipe_settings.amm_data_dir, mid) / "social" / "validation.json").is_file()

    # idempotent: a re-run replaces, never duplicates
    run(sf, pipe_settings, mid, src_schema, provider="none")
    with sf() as s:
        n1 = len(list(s.scalars(select(SocialLink).where(SocialLink.movie_id == mid))))
    run(sf, pipe_settings, mid, src_schema, provider="none")
    with sf() as s:
        assert len(list(s.scalars(select(SocialLink).where(SocialLink.movie_id == mid)))) == n1

    # --- the API ---
    soc = client.get(f"/api/movies/{mid}/social").json()
    assert soc["ready"] and soc["match"]["entity_name"] == "Thee Pidi" and soc["links"] == n1
    songs = {g["label"]: g for g in soc["songs"]}
    assert songs["Kanmani"]["approval"] > songs["Theeye"]["approval"]
    assert songs["Kanmani"]["samples"] and songs["Kanmani"]["samples"][0]["link"]["method"]
    assert soc["top_scenes"] and soc["top_scenes"][0]["start_s"] is not None
    assert soc["film"]["readme_score"] is not None
    key = f"song:{songs['Kanmani']['key']}"
    page = client.get(f"/api/movies/{mid}/social/posts", params={"target": key, "limit": 2}).json()
    assert page["total"] >= 4 and len(page["items"]) == 2 and page["items"][0]["text"]
    assert (
        client.get(f"/api/movies/{mid}/social/posts", params={"target": "bogus:1"}).status_code
        == 422
    )

    val = client.get(f"/api/movies/{mid}/validation").json()
    assert val["ready"] and val["levels"]
    song_lv = next(
        lv for lv in val["levels"] if lv["level"] == "song" and lv["metric"] == "approval"
    )
    assert song_lv["points"] and {"predicted", "observed", "label", "start_s"} <= set(
        song_lv["points"][0]
    )
    assert song_lv["stats"]["n"] == 3

    ov = client.get("/api/validation").json()
    film = next(f for f in ov["films"] if f["movie_id"] == mid)
    assert film["ready"] and film["posts"] and film["levels"]
    assert "across" in ov and ov["models"]["versions"] == []

    # manual match: pick a candidate, or clear
    cands = soc["candidates"]
    other = next((c for c in cands if c.get("tracked_release_id") != 5), None)
    if other is not None:
        r = client.put(
            f"/api/movies/{mid}/social/match", json={"release_id": other["tracked_release_id"]}
        )
        assert (
            r.status_code == 200
            and r.json()["match"]["tracked_release_id"] == other["tracked_release_id"]
        )
    assert (
        client.put(f"/api/movies/{mid}/social/match", json={"release_id": 424242}).status_code
        == 422
    )
    r = client.put(f"/api/movies/{mid}/social/match", json={"clear": True}).json()
    assert r["match"] is None
    a2, b2 = run(sf, pipe_settings, mid, src_schema, provider="none")
    assert a2["available"] is False and b2["available"] is False  # a cleared match unlinks
    with sf() as s:
        assert not list(s.scalars(select(SocialLink).where(SocialLink.movie_id == mid)))
        m2 = s.get(Movie, mid)
        assert m2 is not None and m2.social["manual"] and m2.social["status"] == "unmatched"


@pytest.mark.parametrize(
    ("title", "original", "tmdb_id", "want"),
    [
        ("Thee Pidi", None, 999, 1.0),  # the same TMDB id
        ("Thee Pidi", None, None, 1.0),  # the same title
        ("Pidi", "பிடி", 1234, None),  # another film on TMDB, its title a part of this one
        ("Thee Pidi", None, 1234, None),
        ("Pidi", None, None, 0.6),  # only a part of the title: a person decides
    ],
)
def test_two_films_with_similar_titles_are_not_matched(
    sf: sessionmaker[Session],
    src_schema: str,
    title: str,
    original: str | None,
    tmdb_id: int | None,
    want: float | None,
) -> None:
    from amm.services.social_source import release_candidates
    from amm.stages.social import taxonomy

    with sf() as s:
        got = release_candidates(
            s.connection(), taxonomy(src_schema), title=title, original_title=original,
            year=2026, tmdb_id=tmdb_id,
        )  # fmt: skip
    assert (got[0].confidence if got else None) == want


def test_unmatched_film(
    sf: sessionmaker[Session], pipe_settings: Settings, src_schema: str
) -> None:
    mid = make_film(sf, pipe_settings, "Nothing Like It", 0.0)
    a, b = run(sf, pipe_settings, mid, src_schema, provider="none")
    assert a["available"] is False and b["available"] is False
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None and m.social["status"] in ("none", "candidates")


def test_tuner_versions_activate_and_rollback(
    sf: sessionmaker[Session],
    pipe_settings: Settings,
    src_schema: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("amm.services.tuning.get_settings", lambda: pipe_settings)
    scene_scores = default_registry().get("scene_scores")
    assert "tuning" not in scene_scores.fingerprint_inputs()
    mid = _film(sf, pipe_settings)
    run(sf, pipe_settings, mid, src_schema, provider="none")
    r = client.post("/api/validation/tune", json={"kinds": ["scene_emotion"], "note": "test"})
    assert r.status_code == 201
    out = r.json()
    v = out["versions"][0]
    assert v["kind"] == "scene_emotion" and v["note"] == "test" and v["report"]["status"]
    assert set(v["weights"]) == set(v["baseline"])
    assert v["status"] == "proposed" and v["n_samples"] >= 8
    rep = v["report"]
    assert rep["status"] in ("improves", "no_gain") and rep["before"]["mean_rho"] is not None
    assert rep["after"]["loo"] and "rho" in rep["rationale"]
    # the fit leans on induced intensity, which the ratings follow
    assert v["weights"]["induced_intensity"] >= v["baseline"]["induced_intensity"]
    act = client.post(f"/api/validation/versions/{v['id']}/activate").json()
    assert act["active"]["scene_emotion"] == v["version"]
    overlay = json.loads((pipe_settings.amm_data_dir / "tuning" / "active.json").read_text())
    assert overlay["scene_emotion"]["weights"] == v["weights"]
    assert "tuning" in scene_scores.fingerprint_inputs()  # activating re-runs scene_scores
    back = client.post("/api/validation/rollback", json={"kind": "scene_emotion"}).json()
    assert "scene_emotion" not in back["active"]
    assert "tuning" not in scene_scores.fingerprint_inputs()
    assert next(x for x in back["versions"] if x["id"] == v["id"])["status"] == "retired"
