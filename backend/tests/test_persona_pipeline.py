# ruff: noqa: E501  (fixture SQL rows read best one per line)
"""P23 end to end on fixture rows: a throwaway schema holding the film tables
(india_movies_data_collection, actors_data_collection) and the post tables (tracked_releases,
managed_entities, X / YouTube / Reddit posts, mentions_all, film_audience_feedback), pointed to by
personas.yaml `source.schema`. Then: `rebuild` (versions, skip, --force, diff), the immutability
trigger, the `before=` leakage guard, the scheduler + worker job, and the Personas API.

LLM answers are recorded fixtures (tests/fixtures/llm/p23). `AMM_LLM_RECORD=1 uv run pytest
tests/test_persona_pipeline.py` records them from Claude once; otherwise they are replayed and no
live API is called."""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.db.models import Job, JobEvent
from amm.llm.provider import LLMProvider
from amm.services import persona_forward as fw
from amm.services import personas as ps
from amm.taxonomy.personas import PersonaTaxonomy, load_personas

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures" / "llm" / "p23"
RECORD = os.environ.get("AMM_LLM_RECORD") == "1"
AS_OF = date(2026, 12, 22)

HEROES = ("Arulmozhi Varman", "Karikalan Chola", "Nandini Devi", "Vandiyathevan K")


def _ddl(q: str) -> list[str]:
    return [
        f"""CREATE TABLE {q}.india_movies_data_collection (id text, movie_name text, release_date text,
            language text, genre text, rating_10 numeric, rating_range int, hit_flop_avg text,
            budget numeric, revenue numeric, number_of_screens int, runtime numeric, cbfc_rating text,
            remake_of text, release_event_type text, release_event_name text,
            first_song_release_date text, song_views bigint, lead_actor_1 text, lead_actor_2 text,
            lead_actor_3 text, lead_actor_4 text, lead_actor_5 text, director text, music_director text)""",
        f"""CREATE TABLE {q}.actors_data_collection (actor_name text, movie_name text,
            release_date text, language text, genre text, role_position int, gender text)""",
        f"""CREATE TABLE {q}.tracked_releases (id bigint, tmdb_id int, entity_name text, title text,
            language text, release_date date, genres text, director text)""",
        f"""CREATE TABLE {q}.managed_entities (id bigint, name text, type text, release_date date,
            language text, genre text, director text)""",
        f"""CREATE TABLE {q}.x_posts_all (id varchar, entity varchar, text text, created_at timestamp,
            author text, author_username text, permalink text, language text, content_intent text,
            author_type text, is_promotional boolean, is_retweet boolean, predicted_region text,
            topic_category text, sentiment_category text, likes_count int, comment_count int,
            shares_count int, views_count int)""",
        f"""CREATE TABLE {q}.youtube_comments_all (id varchar, entity text, text text,
            published_at timestamptz, author text, author_channel_id text, permalink text,
            language text, content_intent text, author_type text, is_promotional boolean,
            predicted_region text, topic_category text, sentiment_category text, video_id text,
            video_title text, likes_count int, reply_count int)""",
        f"""CREATE TABLE {q}.reddit_posts_all (id varchar, entity text, title text, text text,
            created_at timestamp, author text, permalink text, language text, content_intent text,
            author_type text, is_promotional boolean, predicted_region text, topic_category text,
            sentiment_category text, score int, num_comments int)""",
        f"""CREATE TABLE {q}.mentions_all (id bigint, managed_entity_id bigint, platform varchar,
            post_id varchar, sentiment varchar, sentiment_score smallint)""",
        f"""CREATE TABLE {q}.film_audience_feedback (id bigint, managed_entity_id bigint,
            polarity text, aspect text, post_count int, analysed_at timestamptz, subject text,
            detail text)""",
    ]


def _films() -> list[dict[str, Any]]:
    """Tamil: horror-comedies rated well and hits, action films rated low (mostly flops), a mass
    action film that is a hit at 5.5 (rating ≠ hit), dramas in between; one film after AS_OF.
    Telugu: a smaller set, one film released the same week as a big Tamil one (not a clash)."""
    out = []
    d0 = date(2024, 2, 1)

    def add(
        i: int, lang: str, genre: str, rating: float, hit: str, lead: str, days: int, **kw: Any
    ) -> None:
        out.append(
            {
                "id": f"{lang[:2]}{i}",
                "movie_name": f"{lang.title()} Film {i}",
                "release_date": (d0 + timedelta(days=days)).isoformat(),
                "language": lang,
                "genre": genre,
                "rating_10": rating,
                "rating_range": kw.get("band", 10000),
                "hit_flop_avg": hit,
                "budget": kw.get("budget", 2_000_000),
                "revenue": kw.get("revenue", 6_000_000 if hit == "hit" else 1_000_000),
                "number_of_screens": kw.get("screens"),
                "runtime": kw.get("runtime", 140),
                "cbfc_rating": kw.get("cbfc", "UA"),
                "remake_of": "NOT_REMAKE",
                "release_event_type": kw.get("event", "Normal"),
                "release_event_name": None,
                "first_song_release_date": "2024-01-01",
                "song_views": 1000,
                "lead_actor_1": lead,
                "lead_actor_2": "Nandini Devi",
                "lead_actor_3": None,
                "lead_actor_4": None,
                "lead_actor_5": None,
                "director": kw.get("director", "Kalki Krishnamurthy"),
                "music_director": "Isai Amudhan",
            }
        )

    for i in range(6):
        add(
            i,
            "tamil",
            "Horror, Comedy",
            7.8 + 0.1 * (i % 3),
            "hit",
            "Arulmozhi Varman",
            40 * i + 400,
            cbfc="U",
            event="Festival",
        )
    for i in range(6, 12):
        add(
            i,
            "tamil",
            "Action, Thriller",
            5.0 + 0.1 * (i % 3),
            "flop",
            "Karikalan Chola",
            40 * i,
            runtime=172,
            budget=12_000_000,
            revenue=6_000_000,
        )
    add(
        12,
        "tamil",
        "Action",
        5.5,
        "hit",
        "Karikalan Chola",
        700,
        budget=12_000_000,
        revenue=40_000_000,
    )
    for i in range(13, 17):
        add(i, "tamil", "Drama", 6.6, "avg", "Vandiyathevan K", 30 * i, revenue=3_000_000)
    add(17, "tamil", "Action", 9.5, "hit", "Karikalan Chola", 1200)  # 2027: after AS_OF
    for i in range(12):
        add(
            i,
            "telugu",
            "Action" if i % 2 else "Drama",
            6.0 + 0.2 * (i % 4),
            "hit" if i % 3 == 0 else "flop",
            "Pothana Raju",
            45 * i + 20,
        )
    return out


def _cast(films: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    rows = []
    for f in films:
        rows.append(
            (
                "Comic Chinnasamy",
                f["movie_name"],
                f["release_date"],
                f["language"],
                "Comedy, Drama",
                7,
            )
        )
    for i in range(5):  # role history: mostly supporting, mostly comedy
        rows.append(("Comic Chinnasamy", f"Old Comedy {i}", "2015-01-01", "tamil", "Comedy", 8))
    return rows


def _posts() -> list[dict[str, Any]]:
    """Opinion posts about the Tamil heroes from tamil_nadu, YouTube mass comments from a fan of
    Karikalan, rival-fan attacks on Arulmozhi by Karikalan's fans, a burst of near-duplicate
    negative posts by brand-new authors, Reddit critics, family and diaspora posts, and Tamil
    Nadu posts about a Telugu film (cross-language)."""
    t0 = datetime(2025, 9, 1, 9)  # one post a day from here (no accidental bursts)
    P: list[dict[str, Any]] = []

    def add(
        plat: str,
        text_: str,
        author: str,
        label: str,
        *,
        intent: str = "organic_opinion",
        at: datetime | None = None,
        region: str = "tamil_nadu",
        lang: str | None = "tamil",
        entity: str = "Thee Pidi",
        topic: str = "cast_performance",
        atype: str = "general_public",
        promo: bool = False,
        score: int | None = None,
    ) -> None:
        P.append({"plat": plat, "text": text_, "author": author, "label": label, "intent": intent, "at": at or t0 + timedelta(days=len(P) % 450, minutes=len(P)),
                  "region": region, "lang": lang, "entity": entity, "topic": topic, "atype": atype, "promo": promo,
                  "score": score if score is not None else {"POSITIVE": 90, "NEGATIVE": 15, "NEUTRAL": 55}[label]})  # fmt: skip

    for i in range(40):
        add(
            "x",
            f"Arulmozhi Varman was outstanding, a wonderful performance {i}",
            f"fan_of_good{i}",
            "POSITIVE",
        )
    for i in range(25):
        add(
            "x",
            f"Karikalan Chola keeps repeating the same loud action, tiring {i}",
            f"critic{i}",
            "NEGATIVE",
            topic="story_screenplay",
        )
    for i in range(30):
        add(
            "youtube",
            f"Karikalan Chola mass intro whistle theri {i} 🔥",
            "kc_superfan",
            "POSITIVE",
            intent="fan_amplified_promo",
            promo=True,
            entity="Kaal Thadam",  # fan posts are collected for Karikalan's own next film
        )
    for i in range(45):
        add(
            "youtube",
            f"Karikalan mass bgm goosebumps scene {i}",
            f"yt_mass{i}",
            "POSITIVE",
            topic="music_songs",
        )
    for i in range(3):  # Karikalan's fans attacking Arulmozhi
        add(
            "x",
            f"Arulmozhi Varman is a flop actor, worst acting ever {i}",
            f"kc_army{i}",
            "NEGATIVE",
        )
        for j in range(2):
            add(
                "x",
                f"Karikalan Chola is the king, book your tickets #{j}",
                f"kc_army{i}",
                "POSITIVE",
                intent="fan_amplified_promo",
                promo=True,
                entity="Kaal Thadam",
            )
    for i in range(6):  # a burst: near-duplicates within an hour by brand-new authors
        add(
            "x",
            "Thee Pidi is a total disaster do not waste money avoid it",
            f"burner{i}",
            "NEGATIVE",
            at=datetime(2026, 12, 2, 20) + timedelta(minutes=7 * i),
            topic="general",
        )
    for i in range(45):
        add(
            "reddit",
            f"The screenplay of Thee Pidi is tightly written and the direction is precise, but the second act sags {i}",
            f"redditor{i}",
            "POSITIVE" if i % 3 else "NEGATIVE",
            topic="story_screenplay",
        )
    for i in range(42):
        add(
            "x",
            f"Watched Thee Pidi with family and kids this Pongal, clean fun for all {i}",
            f"family{i}",
            "POSITIVE",
            topic="general",
        )
    for i in range(42):
        add(
            "x",
            f"Watched Thee Pidi in Toronto, Arulmozhi Varman rocks {i}",
            f"nri{i}",
            "POSITIVE",
            region="diaspora_international",
        )
    for i in range(25):
        add(
            "x",
            f"Telugu film Pothana Saga was average for us here {i}",
            f"tn_viewer{i}",
            "NEUTRAL" if i % 2 else "NEGATIVE",
            lang="telugu",
            entity="Pothana Saga",
        )
    for i in range(20):
        add(
            "x",
            f"Politics in this film was handled badly, the minister angle is cringe {i}",
            f"pol{i}",
            "NEGATIVE",
            topic="politics_personal_life_crossover",
        )
    for i in range(5):  # excluded rows: official promo, invalid, promotional opinion
        add(
            "x",
            f"Official trailer out now {i}",
            "studio",
            "NEUTRAL",
            intent="official_promo",
            atype="official_studio",
        )
        add("x", f"Buy tickets now {i}", f"promo{i}", "POSITIVE", promo=True)
    return P


@pytest.fixture
def src(pg_schema: tuple[str, Engine]) -> Iterator[str]:
    _, engine = pg_schema
    schema = f"amm_p23_{uuid.uuid4().hex[:8]}"
    q = f'"{schema}"'
    films = _films()
    with engine.begin() as c:
        c.execute(text(f"CREATE SCHEMA {q}"))
        for stmt in _ddl(q):
            c.execute(text(stmt))
        for f in films:
            cols = ", ".join(f)
            c.execute(
                text(
                    f"INSERT INTO {q}.india_movies_data_collection ({cols}) VALUES ({', '.join(':' + k for k in f)})"
                ),
                f,
            )
        for r in _cast(films):
            c.execute(
                text(f"INSERT INTO {q}.actors_data_collection VALUES (:a, :b, :c, :d, :e, :f)"),
                dict(zip("abcdef", r, strict=True)),
            )
        c.execute(
            text(
                f"INSERT INTO {q}.tracked_releases VALUES (1, 11, 'Thee Pidi', 'Thee Pidi', 'tamil', '2026-11-20', 'Horror,Comedy', 'Kalki Krishnamurthy'), "
                f"(2, 12, 'Pothana Saga', 'Pothana Saga', 'telugu', '2026-11-27', 'Drama', 'Pothana Director')"
            )
        )
        c.execute(
            text(
                f"INSERT INTO {q}.managed_entities VALUES (77, 'Thee Pidi', 'MOVIE', '2026-11-20', 'tamil', 'Horror', 'Kalki Krishnamurthy')"
            )
        )
        c.execute(
            text(
                f"INSERT INTO {q}.film_audience_feedback VALUES (1, 77, 'liked', 'lead_performance', 40, '2026-12-10'), (2, 77, 'disliked', 'pacing', 12, '2026-12-10'), (3, 77, 'liked', 'climax', 9, '2027-01-02')"
            )
        )
        for i, p in enumerate(_posts(), 1):
            pid = f"p{i}"
            if p["plat"] == "x":
                c.execute(
                    text(
                        f"INSERT INTO {q}.x_posts_all VALUES (:id, :e, :t, :at, :a, :a, null, :lang, :intent, :atype, :promo, false, :reg, :topic, 'media.movie', 5, 1, 0, 100)"
                    ),
                    {
                        "id": pid,
                        "e": p["entity"],
                        "t": p["text"],
                        "at": p["at"],
                        "a": p["author"],
                        "lang": p["lang"],
                        "intent": p["intent"],
                        "atype": p["atype"],
                        "promo": p["promo"],
                        "reg": p["region"],
                        "topic": p["topic"],
                    },
                )
                code = "X"
            elif p["plat"] == "youtube":
                c.execute(
                    text(
                        f"INSERT INTO {q}.youtube_comments_all VALUES (:id, :e, :t, :at, :a, :a, null, :lang, :intent, :atype, :promo, :reg, :topic, 'media.movie', 'v1', 'Trailer', 3, 0)"
                    ),
                    {
                        "id": pid,
                        "e": p["entity"],
                        "t": p["text"],
                        "at": p["at"],
                        "a": p["author"],
                        "lang": p["lang"],
                        "intent": p["intent"],
                        "atype": p["atype"],
                        "promo": p["promo"],
                        "reg": p["region"],
                        "topic": p["topic"],
                    },
                )
                code = "YOUTUBE"
            else:
                c.execute(
                    text(
                        f"INSERT INTO {q}.reddit_posts_all VALUES (:id, :e, null, :t, :at, :a, null, :lang, :intent, :atype, :promo, :reg, :topic, 'media.movie', 10, 2)"
                    ),
                    {
                        "id": pid,
                        "e": p["entity"],
                        "t": p["text"],
                        "at": p["at"],
                        "a": p["author"],
                        "lang": p["lang"],
                        "intent": p["intent"],
                        "atype": p["atype"],
                        "promo": p["promo"],
                        "reg": p["region"],
                        "topic": p["topic"],
                    },
                )
                code = "REDDIT"
            c.execute(
                text(f"INSERT INTO {q}.mentions_all VALUES (:i, 77, :code, :id, :s, :sc)"),
                {"i": i, "code": code, "id": pid, "s": p["label"], "sc": p["score"]},
            )
        # an invalid row (dropped) and a post after AS_OF (never read)
        c.execute(
            text(
                f"INSERT INTO {q}.x_posts_all VALUES ('inv', 'Thee Pidi', 'random spam text here', '2026-12-01', 'sp', 'sp', null, 'tamil', 'organic_opinion', 'general_public', false, false, 'tamil_nadu', 'general', 'invalid', 0, 0, 0, 0)"
            )
        )
        c.execute(
            text(
                f"INSERT INTO {q}.x_posts_all VALUES ('late', 'Thee Pidi', 'Arulmozhi Varman terrible in the sequel', '2027-01-05', 'late', 'late', null, 'tamil', 'organic_opinion', 'general_public', false, false, 'tamil_nadu', 'general', 'media.movie', 0, 0, 0, 0)"
            )
        )
    yield schema
    with engine.begin() as c:
        c.execute(text(f"DROP SCHEMA IF EXISTS {q} CASCADE"))


@pytest.fixture
def tax(src: str) -> PersonaTaxonomy:
    base = load_personas()
    return base.model_copy(
        update={
            "source": base.source.model_copy(update={"schema_": src}),
            "llm": base.llm.model_copy(
                update={"provider": "fixture", "fixtures": str(FIX), "tag_batch": 20}
            ),
        }
    )


def _provider(purpose: str) -> LLMProvider:
    from amm.core.config import get_settings
    from amm.llm.provider import FixtureProvider, RecordingProvider, get_provider

    if RECORD:
        return RecordingProvider(get_provider("claude", get_settings(), purpose=purpose), FIX)
    return FixtureProvider(FIX)


@pytest.fixture
def psf(sf: sessionmaker[Session]) -> sessionmaker[Session]:
    with sf.begin() as s:
        s.execute(text("ALTER TABLE persona_versions DISABLE TRIGGER persona_versions_immutable"))
        s.execute(text("DELETE FROM persona_versions"))
        s.execute(text("ALTER TABLE persona_versions ENABLE TRIGGER persona_versions_immutable"))
        s.execute(text("DELETE FROM persona_post_signals"))
    return sf


@pytest.fixture(autouse=True)
def _today(monkeypatch: pytest.MonkeyPatch) -> None:
    """Builds as of AS_OF count as "today", so they capture text signals."""
    monkeypatch.setattr(ps, "today", lambda: AS_OF)
    monkeypatch.setattr(fw, "now", lambda: datetime(2026, 12, 22, 6, tzinfo=UTC))


def _rebuild(
    sf: sessionmaker[Session], tax: PersonaTaxonomy, tmp: Path, **kw: Any
) -> list[ps.BuildResult]:
    return ps.rebuild(sf, tax=tax, as_of=kw.pop("as_of", AS_OF), tag_provider=_provider("persona_tags"),
                      profile_provider=_provider("persona_profile"), data_dir=tmp, **kw)  # fmt: skip


def test_rebuild_traits_skip_force_and_immutability(
    psf: sessionmaker[Session], tax: PersonaTaxonomy, tmp_path: Path
) -> None:
    res = _rebuild(psf, tax, tmp_path)
    assert {r.persona_id: r.status for r in res} == dict.fromkeys(
        ("south_indian", "tamil", "telugu", "kannada", "malayalam"), "built"
    )
    with psf() as s:
        v = ps.latest(s, "tamil")
        assert v is not None and v.version == "2026-12" and v.status == "ready"
        tr = v.traits
    # coverage + genuine filter
    cov = tr["coverage"]
    assert cov["rated_films"] == 17 and cov["films"] == 17  # the 2027 film is not seen
    assert cov["dropped_invalid"] == 1 and cov["excluded"] >= 5
    assert cov["fan_war_dropped"] == 3 and cov["burst_dropped"] == 6
    assert cov["fan_posts"] == 36
    assert (
        cov["posts_per_segment"]["young_urban"] == 45 and cov["posts_per_segment"]["diaspora"] == 42
    )
    # rating and hit likes / dislikes, and where they disagree
    assert tr["likes"]["rating"][0]["label"] in (
        "Horror",
        "Comedy",
        "comedy-horror",
        "Certificate: U",
        "Release timing: festival / holiday",
    )
    assert "Action" in {x["label"] for x in tr["dislikes"]["rating"]}
    assert any(
        "Runtime: long" in x["label"] for x in tr["dislikes"]["rating"] + tr["dislikes"]["hit"]
    )
    # heroes: support, rival-fan negativity beside it (not in net sentiment), trend
    heroes = {r["name"]: r for r in tr["people"]["heroes"]["rows"]}
    aru, kc = heroes["Arulmozhi Varman"], heroes["Karikalan Chola"]
    assert aru["support"] > kc["support"]
    assert aru["rival_fan_negativity"] == 3 and aru["negative"] == 0
    assert aru["rival_fandoms"] == {"Karikalan Chola": 3, "Kaal Thadam": 3}
    assert kc["fandom_posts"] >= 30 and "trend" in kc
    assert tr["people"]["heroes"]["top"][0]["name"] == "Arulmozhi Varman"
    sup = {r["name"]: r for r in tr["people"]["supporting"]["rows"]}
    assert (
        "comedian" in sup["Comic Chinnasamy"]["flags"]
        and "character_actor" in sup["Comic Chinnasamy"]["flags"]
    )
    # flags with evidence
    f = tr["flags"]
    rv = {x["hero"]: x for x in f["rival_fan"]["by_hero"]}
    assert rv["Arulmozhi Varman"]["kind"] == "hero" and rv["Thee Pidi"]["kind"] == "film"
    assert rv["Arulmozhi Varman"]["posts"] == 3
    assert rv["Arulmozhi Varman"]["examples"][0]["author_fan_of"] == [
        "Kaal Thadam",
        "Karikalan Chola",
    ]
    assert f["bursts"]["clusters"] == 1 and f["bursts"]["items"][0]["posts"] == 6
    # sub-audiences and their splits; cross-language; themes; aspects; emotions; clashes
    assert (
        tr["segments"]["mass"]["status"] == "ok" and tr["segments"]["young_urban"]["status"] == "ok"
    )
    assert tr["segment_splits"], "mass and critics disagree about the film's genre"
    cross = {x["language"]: x for x in tr["cross_language"]["languages"]}
    assert (
        cross["telugu"]["posts"] == 25 and cross["telugu"]["top_films"][0]["film"] == "Pothana Saga"
    )
    themes = {t["id"]: t for t in tr["themes"]}
    assert themes["politics"]["verdict"] == "punishes" and themes["politics"]["examples"]
    assert {a["aspect"] for a in tr["aspects"]["feedback"]} == {"lead_performance", "pacing"}
    assert tr["emotions"]
    assert tr["release_context"]["definition"].startswith("another film")
    # profile: generated from the traits and citing them
    prof = tr["profile"]
    assert prof["method"] == "llm" and prof["summary"]
    assert all(c["cites"] for c in prof["loves"] + prof["punishes"])
    # the composite persona pools both languages
    with psf() as s:
        south = ps.latest(s, "south_indian")
        kan = ps.latest(s, "kannada")
        assert south is not None and kan is not None
        assert south.traits["coverage"]["rated_films"] == 17 + 12
        assert kan.traits["base"]["rating"]["status"] == "not_enough_data"  # never invented
    # a second build the same month is a no-op…
    again = _rebuild(psf, tax, tmp_path, persona="tamil")
    assert again[0].status == "skipped" and "already built for 2026-12" in again[0].reason
    # …unless forced: a new version with a diff, and the old one untouched
    forced = _rebuild(psf, tax, tmp_path, persona="tamil", force=True)
    assert forced[0].status == "built" and forced[0].version == "2026-12.2"
    with psf() as s:
        vs = ps.versions(s, "tamil")
        assert [v.version for v in vs] == ["2026-12.2", "2026-12"]
        assert vs[0].diff["from_version"] == "2026-12"
    # immutability: the database refuses to edit a ready version
    with pytest.raises(DBAPIError, match="immutable"), psf.begin() as s:
        s.execute(text("UPDATE persona_versions SET traits = '{}' WHERE version = '2026-12'"))
    with pytest.raises(DBAPIError, match="immutable"), psf.begin() as s:
        s.execute(text("DELETE FROM persona_versions WHERE version = '2026-12'"))


def test_before_guard_sees_only_the_past(psf: sessionmaker[Session], tax: PersonaTaxonomy) -> None:
    """traits_before(date) uses only films released and posts posted before the date."""
    early = ps.traits_before(psf, "tamil", date(2025, 6, 1), tax=tax)
    later = ps.traits_before(psf, "tamil", AS_OF, tax=tax)
    n_early = sum(
        1 for f in _films() if f["language"] == "tamil" and f["release_date"] < "2025-06-01"
    )
    assert early["base"]["rating"]["n"] == n_early < later["base"]["rating"]["n"]
    assert (
        early["coverage"]["genuine_opinion_posts"] == 0 < later["coverage"]["genuine_opinion_posts"]
    )
    assert early["window"] == {"start": "2022-06-01", "end": "2025-06-01"}


def test_scheduler_queues_once_and_the_worker_runs_it(
    psf: sessionmaker[Session],
    tax: PersonaTaxonomy,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pipe_settings: Any,
    fast_pconfig: Any,
) -> None:
    from amm.pipeline import default_registry
    from amm.pipeline.worker import Worker

    monkeypatch.setattr(ps, "load_personas", lambda: tax)
    monkeypatch.setattr(ps, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "amm.services.persona_llm.resolve_provider", lambda _t, purpose: _provider(purpose)
    )
    monkeypatch.setattr(ps, "resolve_provider", lambda _t, purpose: _provider(purpose))
    first = ps.schedule(psf, AS_OF)
    assert first["queued"] and len(first["stale"]) == 5
    assert ps.schedule(psf, AS_OF)["queued"] is None  # already queued: no duplicate
    monkeypatch.setattr(ps, "today", lambda: AS_OF)
    w = Worker(psf, pipe_settings, default_registry(), fast_pconfig, worker_id="t:1")
    assert w.run_once() == first["queued"]
    with psf() as s:
        job = s.get(Job, first["queued"])
        assert job is not None and job.status == "done" and job.movie_id is None
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == job.id))]
        assert any("Job complete" in m for m in msgs)
        assert len(ps.versions(s, "telugu")) == 1
    res = ps.schedule(psf, AS_OF)
    assert res["queued"] is None and len(res["fresh"]) == 5  # current, and just captured
    # a day later the text-signal capture is due (the source deletes text after 28 days)
    with psf.begin() as s:
        s.execute(text("UPDATE persona_post_signals SET captured_at = now() - interval '2 days'"))
    due = ps.schedule(psf, AS_OF)
    assert due["queued"] and due["capture"] is True and due["stale"] == []
    assert w.run_once() == due["queued"]
    with psf() as s:
        job = s.get(Job, due["queued"])
        assert job is not None and job.status == "done"
        assert job.params["label"] == "Persona text-signal capture and track record"
        msgs = [e.message for e in s.scalars(select(JobEvent).where(JobEvent.job_id == job.id))]
        assert any("captured text signals of" in m for m in msgs)
    assert ps.schedule(psf, AS_OF)["queued"] is None
    nxt = ps.schedule(psf, date(2027, 1, 3))
    assert nxt["queued"] and {x["persona"] for x in nxt["stale"]} == {p.id for p in tax.enabled}


def test_text_deletion_keeps_signals(
    psf: sessionmaker[Session],
    tax: PersonaTaxonomy,
    tmp_path: Path,
    pg_schema: tuple[str, Engine],
    src: str,
) -> None:
    """The source deletes post text after 28 days. Signals captured while it existed keep the
    text-derived traits (names, themes, sub-audiences, bursts) identical; without a capture they
    are lost. The captured rows never hold the text."""
    _, engine = pg_schema

    def tamil() -> dict[str, Any]:
        with psf() as s:
            v = ps.latest(s, "tamil")
            assert v is not None
            return dict(v.traits)

    _rebuild(psf, tax, tmp_path, persona="tamil")
    before = tamil()
    with psf() as s:
        rows = s.execute(text("SELECT * FROM persona_post_signals")).mappings().all()
        cols = set(rows[0].keys())
    assert "text" not in cols and len(rows) >= 250
    with psf() as s:  # SQL NULL (not JSON null) unless in a burst
        assert (
            s.scalar(text("SELECT count(*) FROM persona_post_signals WHERE burst IS NOT NULL")) == 6
        )
    dumped = json.dumps([dict(r) for r in rows], default=str)
    for phrase in ("outstanding", "screenplay of Thee Pidi", "flop actor", "minister angle"):
        assert phrase not in dumped  # derived signals only, never the text
    with engine.begin() as c:  # 28 days later
        for t in ("x_posts_all", "youtube_comments_all", "reddit_posts_all"):
            c.execute(text(f'UPDATE "{src}".{t} SET text = NULL'))

    _rebuild(psf, tax, tmp_path, persona="tamil", force=True)
    after = tamil()
    cov = after["coverage"]["text_signals"]
    assert cov["with_text"] == 0 and cov["text_lost_uncaptured"] == 0 and cov["from_capture"] > 250

    def hero(t: dict[str, Any], name: str) -> dict[str, Any]:
        return next(r for r in t["people"]["heroes"]["rows"] if r["name"] == name)

    for name in ("Arulmozhi Varman", "Karikalan Chola"):
        for k in ("opinion_posts", "positive", "negative", "rival_fan_negativity", "fandom_posts"):
            assert hero(after, name)[k] == hero(before, name)[k], (name, k)
    themes = {t["id"]: (t["posts"], t["verdict"]) for t in before["themes"]}
    assert {t["id"]: (t["posts"], t["verdict"]) for t in after["themes"]} == themes
    assert after["coverage"]["posts_per_segment"] == before["coverage"]["posts_per_segment"]
    assert after["coverage"]["burst_dropped"] == before["coverage"]["burst_dropped"] == 6
    assert after["flags"]["bursts"]["clusters"] == 1
    assert after["coverage"]["fan_war_dropped"] == 3
    assert [e["key"] for e in after["emotions"]] == [e["key"] for e in before["emotions"]]

    # the same deletion without a capture: the text-derived traits are gone
    with psf.begin() as s:
        s.execute(text("DELETE FROM persona_post_signals"))
    _rebuild(psf, tax, tmp_path, persona="tamil", force=True)
    lost = tamil()
    assert lost["coverage"]["text_signals"]["text_lost_uncaptured"] > 250
    assert (
        hero(lost, "Arulmozhi Varman")["opinion_posts"]
        < hero(before, "Arulmozhi Varman")["opinion_posts"]
    )
    assert (
        lost["coverage"]["posts_per_segment"]["family"]
        < before["coverage"]["posts_per_segment"]["family"]
    )


@pytest.fixture
def client(
    psf: sessionmaker[Session],
    tax: PersonaTaxonomy,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setattr("amm.api.personas.load_personas", lambda: tax)
    monkeypatch.setattr(ps, "load_personas", lambda: tax)
    app.dependency_overrides[get_sessionmaker] = lambda: psf
    _rebuild(psf, tax, tmp_path, persona="tamil")
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_personas_api(client: TestClient) -> None:
    r = client.get("/api/personas")
    assert r.status_code == 200
    items = {p["id"]: p for p in r.json()["items"]}
    assert items["tamil"]["latest"]["version"] == "2026-12"
    assert items["bollywood"]["enabled"] is False and items["bollywood"]["latest"] is None
    assert {s["id"] for s in r.json()["segments"]} == {"mass", "young_urban", "family", "diaspora"}

    d = client.get("/api/personas/tamil").json()
    assert d["version"]["version"] == "2026-12" and d["traits"]["persona"]["id"] == "tamil"
    assert d["segment"] == "all"
    seg = client.get("/api/personas/tamil", params={"segment": "mass"}).json()
    assert seg["segment_traits"]["id"] == "mass" and "heroes" in seg["segment_traits"]
    assert client.get("/api/personas/tamil", params={"version": "2026-12"}).status_code == 200
    assert client.get("/api/personas/tamil", params={"version": "1999-01"}).status_code == 404
    assert client.get("/api/personas/tamil", params={"segment": "nope"}).status_code == 404
    assert client.get("/api/personas/telugu").status_code == 404  # not built yet
    assert client.get("/api/personas/nope").status_code == 404

    vs = client.get("/api/personas/tamil/versions").json()["items"]
    assert [v["version"] for v in vs] == ["2026-12"] and vs[0]["diff"][
        "summary"
    ] == "First version."

    r = client.post("/api/personas/tamil/rebuild", json={"force": True})
    assert r.status_code == 202 and r.json()["personas"] == ["tamil"]
    assert client.post("/api/personas/telugu/rebuild", json={}).status_code == 409  # one at a time
    # the Analysis Monitor opens it like any job, though it has no stages and `force` is a boolean
    detail = client.get(f"/api/jobs/{r.json()['job_id']}")
    assert detail.status_code == 200
    assert detail.json()["stages"] == [] and detail.json()["params"]["force"] is True
    assert client.post("/api/personas/bollywood/rebuild", json={}).status_code == 422
    jobs = client.get("/api/jobs", params={"status": "active"}).json()["items"]
    assert jobs[0]["kind"] == "persona_rebuild" and jobs[0]["label"] == "Persona rebuild: tamil"


def test_scheduled_persona_work_never_holds_up_a_film(psf: sessionmaker[Session]) -> None:
    from amm.db.models import Movie
    from amm.pipeline.queue import create_job

    assert ps.wait_reason(psf) == "no film yet"  # a new installation: the first film goes first
    sched = ps.DailyScheduler(lambda: psf, retry_s=0.01)
    threading.Timer(0.1, sched.shutdown).start()
    assert sched._wait_for_films() is False  # stops with the app
    with psf.begin() as s:
        m = Movie(title="First", source_path="/x/first.mp4", analysis_profile="fast")
        s.add(m)
        s.flush()
        job = create_job(s, m, kind="analyze", stages=["ingest"])
        jid = job.id
    assert ps.wait_reason(psf) == "a film is being analysed"
    # …but a queue that is never empty puts it off for a day at most
    busy = ps.DailyScheduler(lambda: psf, retry_s=50_000)
    busy.stop.wait = lambda _s: False  # type: ignore[method-assign, assignment, misc]
    assert busy._wait_for_films() is True
    with psf.begin() as s:
        s.execute(text("UPDATE jobs SET status = 'done' WHERE id = :i"), {"i": jid})
    assert ps.wait_reason(psf) is None
    assert ps.DailyScheduler(lambda: psf)._wait_for_films() is True
