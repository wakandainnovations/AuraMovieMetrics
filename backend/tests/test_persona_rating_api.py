"""P25 end to end on P23's fixture rows: a scored film rated under every persona through the API,
stored results, the before-release leakage guard, and a fit that is
stored, activated and rolled back. No LLM and no live API: keyword tags, offline TMDB."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings
from amm.db.models import ModelVersion, Movie, Person, PersonaRating
from amm.services import main_rating as mr
from amm.services import persona_fit as fit
from amm.services import persona_rating as pr
from amm.services import personas as ps
from amm.taxonomy.personas import PersonaTaxonomy
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_report_api import make_film, run_stage

pytestmark = pytest.mark.db
PERSONAS = ["south_indian", "tamil", "telugu", "kannada", "malayalam"]


@pytest.fixture
def film(
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    pipe_settings: Settings,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[int]:
    """The five personas built without an LLM, and our film: the fixture's "Thee Pidi"."""
    monkeypatch.setattr(pr, "load_personas", lambda: tax)
    with psf.begin() as s:
        s.execute(delete(ModelVersion).where(ModelVersion.kind == pr.KIND))
    ps.rebuild(psf, tax=tax, as_of=ps.today(), tag_provider=None, profile_provider=None,
               archetype_provider=None, data_dir=tmp_path)  # fmt: skip
    mid = make_film(psf, pipe_settings, "Thee Pidi", 0.0)
    run_stage(psf, pipe_settings, mid)
    with psf.begin() as s:
        m = s.get(Movie, mid)
        assert m is not None
        m.tmdb = m.tmdb | {
            "original_language": "ta",
            "release_date": "2026-11-20",
            "genres": ["Horror", "Comedy"],
        }
        m.social = {"match": {"entity_name": "Thee Pidi"}}
        # the newest: other test files may leave a person with this name behind
        q = select(Person).where(Person.name == "Actor Thee Pidi").order_by(Person.id.desc())
        p = s.scalars(q).first()
        assert p is not None
        p.name = "Arulmozhi Varman"
    yield mid
    with psf.begin() as s:
        s.execute(delete(ModelVersion).where(ModelVersion.kind == pr.KIND))


@pytest.fixture
def client(psf: sessionmaker[Session], film: int) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_sessionmaker] = lambda: psf
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _rows(sf: sessionmaker[Session]) -> int:
    with sf() as s:
        return int(s.scalar(select(func.count()).select_from(PersonaRating)) or 0)


def test_outlook_under_a_persona(
    client: TestClient,
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
) -> None:
    plain = client.get(f"/api/movies/{film}/outlook").json()
    assert "persona_rating" not in plain
    r = client.get(f"/api/movies/{film}/outlook", params={"persona": "tamil"})
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["estimate"] == plain["estimate"]
    x = o["persona_rating"]
    assert x["persona"]["id"] == "tamil" and x["persona"]["version"] == "2026-12"
    rt = x["rating"]
    assert 1 <= rt["low"] <= rt["value"] <= rt["high"] <= 10
    assert rt["base"] + sum(t["points"] for t in x["breakdown"]) == pytest.approx(
        rt["total"], abs=0.01
    )
    for t in x["breakdown"]:
        assert sum(p["points"] for p in t["parts"]) == pytest.approx(t["points"], abs=0.01)
        assert all(p["why"] for p in t["parts"])
        assert t["parts"] or t["why"] or t["status"] == "no_data"
    assert "hit" not in x and x["rating"]["scale"] == "imdb"
    terms = {t["id"]: t for t in x["breakdown"]}
    # this audience loves horror-comedy and the lead
    assert terms["taste"]["points"] > 0 and terms["support"]["points"] > 0
    assert "buzz" not in terms
    assert terms["freshness"]["status"] == "off"
    assert x["basis"]["mode"] == "newest" and x["model"]["version"] is None
    segs = {g["id"]: g for g in x["segments"]}
    assert segs["young_urban"]["status"] == "ok" and segs["young_urban"]["rating"]
    assert x["split"]["text"]
    assert len(x["similar"]["loved"]) == 3 and x["similar"]["loved"][0]["why"]
    assert all("horror" in " ".join(f["why"]) for f in x["similar"]["loved"])
    assert x["similar"]["disliked"] == []  # its flops are nothing like this film
    assert [i["rank"] for i in x["improvements"]] == list(range(1, len(x["improvements"]) + 1))
    # stored with its inputs, and reused while they do not change
    n = _rows(psf)
    again = client.get(f"/api/movies/{film}/outlook", params={"persona": "tamil"}).json()
    assert again["persona_rating"]["id"] == x["id"] and _rows(psf) == n
    with psf() as s:
        row = s.get(PersonaRating, x["id"])
        assert row is not None and row.rating == rt["value"]
        assert row.inputs["facts"]["leads"] == ["Arulmozhi Varman"]
        assert row.inputs["weights"]["taste"]

    def get(**kw: str) -> int:
        return int(client.get(f"/api/movies/{film}/outlook", params=kw).status_code)

    assert get(persona="nobody") == 404
    assert get(persona="bollywood") == 409  # defined, disabled
    assert get(persona="tamil", before="later") == 422


def test_the_films_own_posts_do_not_support_it(
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
) -> None:
    lens = pr.Lens(psf, tax=tax)
    r = pr.rate(lens, film, "tamil")
    lead = next(t for t in r["breakdown"] if t["id"] == "support")["parts"][0]
    assert "are left out" in lead["why"]  # every post about the lead is about this very film


def test_before_release_never_sees_a_later_post_or_trait(
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    pg_schema: tuple[str, Engine],
) -> None:
    def run() -> dict[str, Any]:
        r = pr.rate(pr.Lens(psf, tax=tax), film, "tamil", before_release=True, refresh=True)
        return {k: v for k, v in r.items() if k not in ("id", "computed_at")}

    first = run()
    assert first["basis"] == {**first["basis"], "mode": "release", "as_of": "2026-11-20"}
    # a flood of late hate and a late flop with the same lead change nothing
    q = f'"{tax.source.schema_}"'
    with pg_schema[1].begin() as c:
        for i in range(60):
            c.execute(
                text(
                    f"INSERT INTO {q}.x_posts_all VALUES (:id, 'Thee Pidi', "
                    "'Arulmozhi Varman was terrible, horror comedy is dead', '2026-11-20 10:00', "
                    "'late', 'late', null, 'tamil', 'organic_opinion', 'general_public', "
                    "false, false, 'tamil_nadu', 'cast_performance', 'media.movie', 0, 0, 0, 0)"
                ),
                {"id": f"late{i}"},
            )
        c.execute(
            text(
                f"INSERT INTO {q}.india_movies_data_collection (id, movie_name, release_date, "
                "language, genre, rating_10, rating_range, hit_flop_avg, budget, lead_actor_1) "
                "VALUES ('ta_late', 'Late Flop', '2026-12-04', 'tamil', 'Horror, Comedy', 1.5, "
                "10000, 'flop', 1000000, 'Arulmozhi Varman')"
            )
        )
    assert run() == first


def test_a_film_already_in_the_data_is_rated_as_of_its_release(
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
) -> None:
    """The fixture's "Tamil Film 5" has a rating in the audience's data: it must not see it."""
    with psf.begin() as s:
        m = s.get(Movie, film)
        assert m is not None
        row = next(f for f in pr.Lens(psf, tax=tax).surroundings.films if f.title == "Tamil Film 5")
        m.title = row.title
        m.tmdb = m.tmdb | {"title": row.title, "release_date": row.release.isoformat()}
        m.social = {}
    r = pr.rate(pr.Lens(psf, tax=tax), film, "tamil")
    assert r["basis"]["mode"] == "release" and "own outcome" in r["basis"]["why"]
    assert r["basis"]["as_of"] == row.release.isoformat()
    assert all(x["title"] != row.title for x in r["similar"]["loved"] + r["similar"]["disliked"])


def test_every_persona_side_by_side(client: TestClient, film: int) -> None:
    r = client.get(f"/api/movies/{film}/personas")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["default"] == "tamil" and [x["persona"]["id"] for x in d["items"]] == PERSONAS
    ok = [x for x in d["items"] if x["status"] == "ok"]
    assert {"tamil", "telugu", "south_indian"} <= {x["persona"]["id"] for x in ok}
    # the fixture has no Kannada or Malayalam film: said, not guessed
    assert all(x["why"] for x in d["items"] if x["status"] != "ok")
    spreads = [x["spread"] for x in d["differences"]]
    assert spreads == sorted(spreads, reverse=True) and "tamil" in d["differences"][0]["points"]
    assert client.get("/api/movies/999999/personas").status_code == 404


def test_fit_is_stored_activated_used_and_rolled_back(
    client: TestClient,
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lens = pr.Lens(psf, tax=tax)
    seen: list[tuple[date, date]] = []
    real = ps.persona_traits

    def spy(prep: Any, *a: Any, **k: Any) -> Any:
        d = prep.data
        seen.append((d.as_of, max([f.release for f in d.films], default=date.min)))
        assert all(p.at.date() < d.as_of for p in d.posts)
        return real(prep, *a, **k)

    monkeypatch.setattr(ps, "persona_traits", spy)
    cases = fit.backtest(lens, [tax.persona("tamil")], ps.today())["tamil"]
    monkeypatch.undo()
    assert len(cases) >= 5 and all(last < day for day, last in seen)

    good = [
        fit.Case(**(c.__dict__ | {"rating": c.base + 1.4 * c.x["taste"] + 0.01 * i}))
        for i, c in enumerate(cases * 3)
    ]
    monkeypatch.setattr(pr, "load_personas", lambda: tax)
    monkeypatch.setattr(ps, "today", lambda: date(2026, 12, 22))
    monkeypatch.setattr(fit, "backtest", lambda *a, **k: {"tamil": good, "telugu": cases[:3]})
    by = {v.weights["persona"]: v for v in fit.fit(lens, ["tamil", "telugu"])}
    assert by["tamil"].status == "proposed" and by["tamil"].weights["accepted"]["rating"]
    assert by["telugu"].status == "insufficient"

    url = "/api/personas/tamil/calibration"
    d = client.get(url).json()
    assert d["active"] is None and d["using"] == "default"
    assert "waits to be activated" in d["text"]
    before = client.get(f"/api/movies/{film}/outlook?persona=tamil").json()["persona_rating"]
    d = client.post(f"{url}/{by['tamil'].id}/activate").json()
    assert d["active"]["id"] == by["tamil"].id and d["using"] == "fitted"
    after = client.get(f"/api/movies/{film}/outlook?persona=tamil").json()["persona_rating"]
    assert after["model"]["version"] == by["tamil"].version and after["id"] != before["id"]
    assert after["model"]["status"] == "fitted"
    assert client.post(f"{url}/{by['telugu'].id}/activate").status_code == 404
    tel = f"/api/personas/telugu/calibration/{by['telugu'].id}/activate"
    assert client.post(tel).status_code == 409  # it did not beat the base rate
    assert client.post(f"{url}/rollback").json()["active"] is None
    again = client.get(f"/api/movies/{film}/outlook?persona=tamil").json()["persona_rating"]
    assert again["model"]["version"] is None
    assert again["rating"]["value"] == before["rating"]["value"]


@pytest.mark.db
@pytest.mark.parametrize("release", [None, "2099-01-01"])
def test_an_unreleased_film_is_rated_with_fixes_and_no_real_score(
    client: TestClient,
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    release: str | None,
) -> None:
    """The main use: no Whistle, no IMDb, no TMDB page, only the film and its language."""
    with psf.begin() as s:
        m = s.get(Movie, film)
        assert m is not None
        m.languages, m.social = ["ta"], {}
        m.tmdb = {"release_date": release} if release else {}
        m.title = "A Film Nobody Has Seen"
    o = client.get(f"/api/movies/{film}/outlook", params={"persona": "tamil"}).json()
    assert o["truth"]["best"] is None
    r = o["persona_rating"]
    assert 1 <= r["rating"]["value"] <= 10
    assert o["improvements"] and r["improvements"] and "strengths" in o
    assert client.get(f"/api/movies/{film}/audience-check").json()["status"] == "not_released"
    films = client.get("/api/whistle").json()["watched"]["films"]
    assert film not in [f["movie_id"] for f in films]


def test_the_library_shows_the_main_language_rating(
    client: TestClient,
    film: int,
    psf: sessionmaker[Session],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def card() -> dict[str, Any]:
        items = client.get("/api/movies", params={"sort": "rating"}).json()["items"]
        return next(m for m in items if m["id"] == film)

    with psf.begin() as s:
        m = s.get(Movie, film)
        assert m is not None
        m.status = "analyzed"
    o = client.get(f"/api/movies/{film}/outlook", params={"persona": "tamil"}).json()
    main = card()["main_rating"]
    assert main["value"] == o["persona_rating"]["rating"]["value"]
    assert main["persona_id"] == "tamil" and main["persona_label"] == "Tamil"
    assert client.get(f"/api/movies/{film}").json()["main_rating"] == main

    # kept until an input changes
    calls: list[str] = []
    rate = pr.rate

    def counted(lens: pr.Lens, movie_id: int, persona: str) -> dict[str, Any]:
        calls.append(persona)
        return rate(lens, movie_id, persona)

    monkeypatch.setattr(pr, "rate", counted)
    assert card()["main_rating"] == main and calls == []
    with psf.begin() as s:
        m = s.get(Movie, film)
        assert m is not None
        m.tmdb = (m.tmdb or {}) | {"original_language": "te"}
    assert card()["main_rating"]["persona_id"] == "telugu" and calls == ["telugu"]
    # new rating rules count at once, without a restart
    monkeypatch.setattr(mr, "persona_rating_hash", lambda: "edited")
    assert card()["main_rating"]["persona_id"] == "telugu" and calls == ["telugu", "telugu"]
