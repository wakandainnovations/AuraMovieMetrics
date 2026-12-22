# ruff: noqa: E501  (fixture rows read best one per line)
"""P24 on fixture rows: tagging from both film tables (cache, budget, re-run, override), the
analysed film's stage path, freshness in a persona build and the API. The film tables live in a
throwaway schema; TMDB answers are the hand-written `FACTS`; LLM answers are recorded fixtures
(tests/fixtures/llm/p24; `AMM_LLM_RECORD=1` records them once from Claude), so nothing here reaches
a live API."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.db.models import FilmArchetypes, Movie
from amm.llm.provider import LLMError, LLMProvider
from amm.services import archetype_tags as at
from amm.services import persona_freshness as pf
from amm.services import personas as ps
from amm.taxonomy.archetypes import ArchetypeTaxonomy, load_archetypes
from amm.taxonomy.personas import PersonaTaxonomy, load_personas
from tests.test_persona_pipeline import _ddl

pytestmark = pytest.mark.db

AS_OF = date(2026, 12, 22)
FIX = Path(__file__).parent / "fixtures" / "llm" / "p24"
RECORD = os.environ.get("AMM_LLM_RECORD") == "1"

# key: (title, release, language, genre, hit label, rating, lead, overview)
MAIN: dict[str, tuple[str, str, str, str, str, float, str, str]] = {
    "tt1": ("Pei Veedu Kalyanam", "2016-01-14", "tamil", "Horror, Comedy", "hit", 7.4, "Arul Varman",
            "A cowardly groom's family rents a mansion for his wedding, and a vengeful ghost with a comic streak possesses him one guest at a time."),
    "tt2": ("Kottai Singam", "2017-05-01", "tamil", "Action", "hit", 6.1, "Arul Varman",
            "A feared strongman returns to his town in disguise. When a minister's men harass the poor he reveals who he is and beats an army of goons single-handedly to the cheers of the crowd."),
    "tt3": ("The Harbour File", "2019-08-09", "tamil", "Crime, Thriller", "flop", 7.0, "Nandini Devi",
            "An inspector pieces together clues from five drowned bodies to find a serial killer working in the harbour before the monsoon washes away the evidence."),
    "tt4": ("Kabaddi Penn", "2024-02-02", "tamil", "Drama, Sport", "avg", 7.2, "Nandini Devi",
            "Girls from a fishing hamlet are laughed out of the district kabaddi league, train on the beach under a disgraced coach, and reach the state final."),
}  # fmt: skip
PREV: dict[str, tuple[str, str, str, str, str | None, float | None, str, str]] = {
    "tt1": ("Pei Veedu Kalyanam", "2016-01-14", "tamil", "Horror", None, None, "Arul Varman", ""),  # in both
    "tt5": ("Chola Vaanam", "2008-11-07", "tamil", "History, Action", "hit", None, "Karikalan C",
            "In the 11th century a Chola prince cheated of his throne raises a navy and wages war on the usurper king."),
    "tt6": ("Dilli Diary", "2010-03-05", "hindi", "Drama", "hit", None, "Someone", "Not an enabled language."),
}  # fmt: skip


class FixtureTmdb:
    """The two calls tagging makes, answered from the rows above; counts them."""

    calls = 0

    def find_imdb(self, imdb_id: str) -> int | None:
        return int(imdb_id[2:])

    def movie_brief(self, tmdb_id: int) -> dict[str, Any]:
        self.calls += 1
        row = (MAIN | {k: v for k, v in PREV.items() if k not in MAIN})[f"tt{tmdb_id}"]
        return {"overview": row[7], "keywords": {"keywords": []}, "genres": []}


class NoLLM:
    """Any call is a failure: proves a re-run is free."""

    name, model = "claude", "none"

    def complete_json(self, *_a: Any, **_k: Any) -> Any:
        raise LLMError("the LLM must not be called")


def _provider(purpose: str) -> LLMProvider:
    from amm.core.config import get_settings
    from amm.llm.provider import FixtureProvider, RecordingProvider, get_provider

    if RECORD:
        return RecordingProvider(get_provider("claude", get_settings(), purpose=purpose), FIX)
    return FixtureProvider(FIX)


@pytest.fixture(scope="module")
def src(pg_schema: tuple[str, Engine]) -> Iterator[str]:
    _, engine = pg_schema
    schema = f"amm_src24_{uuid.uuid4().hex[:8]}"
    q = f'"{schema}"'
    ins = (
        "(id, movie_name, release_date, language, genre, hit_flop_avg, rating_10, rating_range, "
        "lead_actor_1) VALUES (:id, :t, :d, :l, :g, :h, :r, 10000, :lead)"
    )
    with engine.begin() as c:
        c.execute(text(f"CREATE SCHEMA {q}"))
        for stmt in _ddl(q):
            c.execute(text(stmt))
        c.execute(
            text(
                f"CREATE TABLE {q}.india_prev_movies_data_collection "
                f"(LIKE {q}.india_movies_data_collection, tmdb_movie_id int)"
            )
        )
        for table, rows in (
            ("india_movies_data_collection", MAIN),
            ("india_prev_movies_data_collection", PREV),
        ):
            for k, (t, d, lang, g, h, r, lead, _o) in rows.items():
                c.execute(
                    text(f"INSERT INTO {q}.{table} {ins}"),
                    {"id": k, "t": t, "d": d, "l": lang, "g": g, "h": h, "r": r, "lead": lead},
                )
        c.execute(
            text(
                f"UPDATE {q}.india_prev_movies_data_collection SET tmdb_movie_id = substr(id, 3)::int"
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
            "llm": base.llm.model_copy(update={"provider": "fixture", "fixtures": str(FIX)}),
        }
    )


@pytest.fixture
def atax() -> ArchetypeTaxonomy:
    return load_archetypes()


@pytest.fixture
def asf(sf: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> sessionmaker[Session]:
    monkeypatch.setattr(ps, "today", lambda: AS_OF)
    with sf.begin() as s:
        s.execute(text("ALTER TABLE persona_versions DISABLE TRIGGER persona_versions_immutable"))
        s.execute(text("DELETE FROM persona_versions"))
        s.execute(text("ALTER TABLE persona_versions ENABLE TRIGGER persona_versions_immutable"))
        s.execute(text("DELETE FROM film_archetypes"))
        s.execute(text("DELETE FROM archetype_overrides"))
    return sf


def _tag(sf: sessionmaker[Session], tax: PersonaTaxonomy, provider: Any, **kw: Any) -> Any:
    return pf.load(
        sf,
        tax,
        AS_OF,
        tag=True,
        provider=provider,
        client=FixtureTmdb(),  # type: ignore[arg-type]
        **kw,
    )


def test_history_is_tagged_once_and_a_rerun_is_free(
    asf: sessionmaker[Session], tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    h = _tag(asf, tax, _provider("film_archetypes"))
    t = h.stats["tagging"]
    assert t["errors"] == [] and t["calls"] == 1
    # both tables, one row per film, enabled languages only
    assert [f.key for f in h.films] == ["tt5", "tt1", "tt2", "tt3", "tt4"]
    assert (t["films"], t["tagged_now"], t["cached"], t["with_overview"]) == (5, 5, 0, 5)
    top = {f.key: h.tags.get(f.key)[0]["id"] for f in h.films}
    assert top == {
        "tt1": "horror_comedy", "tt2": "hero_mass_action", "tt3": "investigative_thriller",
        "tt4": "sports_underdog", "tt5": "period_epic",
    }  # fmt: skip
    with asf() as s:
        rows = list(s.scalars(select(FilmArchetypes)))
    for r in rows:
        assert r.source == "metadata" and r.taxonomy_version == atax.version
        assert 1 <= len(r.archetypes) <= 3
        assert sum(a["weight"] for a in r.archetypes) == pytest.approx(1, abs=0.01)
        assert all(a["reason"] and 0 < a["confidence"] <= 1 for a in r.archetypes)
    # cached by film + taxonomy version: no LLM call, no cost
    again = _tag(asf, tax, NoLLM()).stats["tagging"]
    assert again["cached"] == 5 and again["calls"] == 0 and again["cost_usd"] == 0
    # a new taxonomy version asks again (here: refused, so the error is recorded, not raised)
    newer = _tag(asf, tax, NoLLM(), atax=atax.model_copy(update={"version": "9.9.9"}))
    assert newer.stats["tagging"]["untagged"] == 5 and newer.stats["tagging"]["errors"]


def test_budget_and_missing_provider_never_raise(
    asf: sessionmaker[Session], tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    broke = atax.model_copy(update={"tagging": atax.tagging.model_copy(update={"budget_usd": 0})})
    t = _tag(asf, tax, NoLLM(), atax=broke).stats["tagging"]
    assert t["calls"] == 0 and "budget" in t["errors"][0]
    t = _tag(asf, tax, None).stats["tagging"]
    assert t["untagged"] == 5 and t["errors"] == []


def test_override_wins_and_survives_a_retag(
    asf: sessionmaker[Session], tax: PersonaTaxonomy, atax: ArchetypeTaxonomy
) -> None:
    _tag(asf, tax, _provider("film_archetypes"))
    with asf.begin() as s:
        at.set_override(
            s,
            "tt3",
            [{"id": "cop_action", "weight": 3}, {"id": "gangster_saga", "weight": 1}],
            atax,
        )
        with pytest.raises(ValueError, match="unknown archetypes: nope"):
            at.set_override(s, "tt3", [{"id": "nope"}], atax)
    h = _tag(asf, tax, _provider("film_archetypes"), retag=[f"tt{i}" for i in range(1, 6)])
    assert h.stats["tagging"]["tagged_now"] == 5
    assert [(t["id"], t["weight"]) for t in h.tags.get("tt3")] == [
        ("cop_action", 0.75), ("gangster_saga", 0.25),
    ]  # fmt: skip
    with asf.begin() as s:
        at.set_override(s, "tt3", None, atax)
        assert at.load_tags(s, atax).get("tt3")[0]["id"] == "investigative_thriller"


def _movie(sf: sessionmaker[Session], **kw: Any) -> int:
    story = {
        "synthesis": {
            "logline": "A village potter defends his wrongly accused brother in court.",
            "plot_summary": "When his brother is framed for a landlord's murder, a potter with no "
            "schooling learns the law, argues the case himself, and exposes the real killer on the "
            "stand. Most of the film is the trial, with witnesses turning one by one.",
            "genre": {"primary": "Drama", "secondary": ["Thriller"]},
            "tone": {"overall": "tense, earnest"},
            "themes": [{"point": "justice for the poor"}],
        }
    }
    with sf.begin() as s:
        m = Movie(title="Neethi Mandram", source_path=f"/nonexistent/{uuid.uuid4()}.mkv", year=2026,
                  languages=["ta"], codec_info={}, story=story, **kw)  # fmt: skip
        s.add(m)
        s.flush()
        return m.id


def test_analysed_film_and_api(
    asf: sessionmaker[Session], tax: PersonaTaxonomy, atax: ArchetypeTaxonomy, tmp_path: Path
) -> None:
    mid = _movie(asf, tmdb_id=3)  # the same film as tt3 in the history
    app.dependency_overrides[get_sessionmaker] = lambda: asf
    try:
        with TestClient(app) as c:
            url = f"/api/movies/{mid}/archetypes"
            r = c.get(url).json()
            assert r["status"] == "not_tagged" and "film_archetypes stage" in r["why"]

            res = at.tag_movie(asf, mid, atax, _provider("movie_archetypes"))
            assert res["status"] == "tagged"
            assert at.tag_movie(asf, mid, atax, NoLLM())["status"] == "cached"
            r = c.get(url).json()
            assert r["status"] == "tagged" and r["archetypes"][0]["id"] == "courtroom_drama"
            assert r["archetypes"][0]["reason"] and r["archetypes"][0]["label"]
            assert r["freshness"] == []  # no persona built yet

            # our analysis of the film replaces its metadata tag in the history
            _tag(asf, tax, _provider("film_archetypes"))
            with asf() as s:
                st = at.load_tags(s, atax)
            assert st.source["tt3"] == "analysis" and st.get("tt3")[0]["id"] == "courtroom_drama"

            # a build adds both traits, from the cached tags alone
            built = ps.rebuild(asf, tax=tax, persona="tamil", as_of=AS_OF, tag_provider=None,
                               profile_provider=None, archetype_provider=NoLLM(), data_dir=tmp_path)  # fmt: skip
            assert built[0].status == "built"
            f = c.get("/api/personas/tamil/freshness").json()
            assert f["available"] and f["freshness"]["history"]["tagged"] == 5
            fr = f["freshness"]
            board = {b["id"]: b for b in fr["board"]}
            assert board["horror_comedy"]["last_hit"]["title"] == "Pei Veedu Kalyanam"
            assert board["horror_comedy"]["status"] == "overdue"
            assert board["sports_underdog"]["status"] == "unproven"
            # five films cannot support a bonus: the weight is off and it says so
            assert fr["active"] is False and fr["weight"] == {"rating": 0.0, "hit": 0.0}
            assert "weight is 0" in fr["note"]
            assert fr["validation"]["rating"]["status"] == "not_enough_data"
            assert f["image_break"]["rows"] == []
            with asf() as s:
                v = ps.latest(s, "tamil")
                assert v is not None and v.input_hashes["archetypes_version"] == atax.version
            assert (
                c.get("/api/personas/tamil/freshness", params={"version": "x"}).status_code == 404
            )
            assert c.get("/api/personas/nope/freshness").status_code == 404

            # manual override through the API: used, explained, and reversible
            r = c.put(url, json={"archetypes": [{"id": "horror_comedy", "weight": 1}], "note": "n"})
            assert r.status_code == 200 and r.json()["status"] == "override"
            assert r.json()["archetypes"][0]["id"] == "horror_comedy"
            assert r.json()["automatic"][0]["id"] == "courtroom_drama"
            assert r.json()["freshness"][0]["archetypes"][0]["status"] == "overdue"
            with asf() as s:
                assert at.load_tags(s, atax).source["tt3"] == "override"
            assert c.put(url, json={"archetypes": [{"id": "nope"}]}).status_code == 422
            four = [{"id": a} for a in atax.ids[:4]]
            assert c.put(url, json={"archetypes": four}).status_code == 422
            r = c.put(url, json={"archetypes": None}).json()
            assert r["status"] == "tagged" and r["archetypes"][0]["id"] == "courtroom_drama"
            assert c.get("/api/movies/999999/archetypes").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_a_version_from_before_p24_says_unavailable(asf: sessionmaker[Session]) -> None:
    from amm.db.models import PersonaVersion

    with asf.begin() as s:
        s.add(PersonaVersion(persona_id="tamil", version="2026-11", status="ready", as_of=AS_OF,
                             window_start=date(2023, 12, 22), window_end=AS_OF, traits={},
                             taxonomy_version="1.0.0"))  # fmt: skip
    app.dependency_overrides[get_sessionmaker] = lambda: asf
    try:
        with TestClient(app) as c:
            f = c.get("/api/personas/tamil/freshness").json()
        assert f["available"] is False and f["freshness"] is None and "before" in f["why"]
    finally:
        app.dependency_overrides.clear()


def test_leakage_guard_in_the_loader(asf: sessionmaker[Session], tax: PersonaTaxonomy) -> None:
    _tag(asf, tax, _provider("film_archetypes"))
    h = pf.load(asf, tax, date(2018, 1, 1))
    assert [f.key for f in h.films] == ["tt5", "tt1", "tt2"]
    tr = ps.traits_before(asf, "tamil", date(2018, 1, 1), tax=tax)
    assert tr["freshness"]["history"]["films"] == 3
    assert {b["id"] for b in tr["freshness"]["board"]} <= {
        t["id"] for k in ("tt1", "tt2", "tt5") for t in h.tags.get(k)
    }


def test_stage_writes_its_artifact_and_skips_without_a_synthesis(
    asf: sessionmaker[Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from amm.stages import _llm
    from amm.stages.film_archetypes import FilmArchetypesConfig, FilmArchetypesStage

    monkeypatch.setattr(_llm, "make_provider", lambda _c, p: _provider(p))
    monkeypatch.setattr(_llm, "resolve", lambda _p: "claude")
    monkeypatch.setattr(_llm, "budget", lambda _ctx: None)
    mid = _movie(asf)

    class Ctx:
        config = FilmArchetypesConfig(provider="claude")
        _sessions = asf
        movie = type("M", (), {"id": mid})()
        logs: list[str] = []  # noqa: RUF012

        def path(self, p: str) -> Path:
            return tmp_path / p

        def atomic(self, p: str) -> Any:
            from contextlib import nullcontext

            return nullcontext(tmp_path / p)

        def log(self, msg: str, *_a: Any) -> None:
            self.logs.append(msg)

    out = FilmArchetypesStage().run(Ctx())  # type: ignore[arg-type]
    assert out["archetypes"][0]["id"] == "courtroom_drama"
    assert (tmp_path / "story/archetypes.json").is_file()
    with asf.begin() as s:
        s.execute(text("UPDATE movies SET story = '{}'"))
    skipped = FilmArchetypesStage().run(Ctx())  # type: ignore[arg-type]
    assert skipped["available"] is False and "no synthesis" in skipped["reason"]
    with asf() as s:
        assert s.scalar(select(func.count()).select_from(FilmArchetypes)) == 1
