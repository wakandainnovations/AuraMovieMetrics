"""P26: forward predictions (frozen before release), their scoring against Whistle, the baseline,
drift alerts, the fit with forward films, the API and the CLI. Fixture rows only: no LLM, no live
site, offline TMDB."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from amm.api.app import app
from amm.api.deps import get_sessionmaker
from amm.core.config import Settings
from amm.db.models import ModelVersion, Movie, PersonaPrediction, WhistleScore
from amm.services import persona_fit as fit
from amm.services import persona_forward as fw
from amm.services import persona_rating as pr
from amm.services import persona_record as rec
from amm.services import personas as ps
from amm.services import whistle_fit as wf
from amm.taxonomy.forward import load_forward
from amm.taxonomy.persona_rating import FITTED, load_persona_rating
from amm.taxonomy.personas import PersonaTaxonomy
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_report_api import make_film, run_stage

CFG = load_forward()
OUT = date(2027, 1, 8)  # the fixture film's release


# --------------------------------------------------------------------------------------------
# The maths
# --------------------------------------------------------------------------------------------
def entry(
    i: int, month: str, miss: float | None, base_miss: float | None = 1.0, **kw: Any
) -> rec.Entry:
    """A film predicted at 6.0 (5-7) whose Whistle came out `miss` below that."""
    actual = None if miss is None else 6.0 - miss
    values: dict[str, Any] = {
        "id": i, "film_key": f"f{i}", "title": f"Film {i}", "language": "tamil",
        "release": date.fromisoformat(f"{month}-10"), "predicted_at": "2026-12-01T00:00:00+00:00",
        "persona_version": "2026-12", "model_version": None, "movie_id": None, "watched": False,
        "rating": 6.0, "low": 5.0, "high": 7.0, "actual": actual, "slug": f"s{i}",
        "baseline": None if base_miss is None or actual is None else actual + base_miss,
        "segments": [{"id": "mass", "label": "Mass", "share": 0.5, "rating": 6.5}],
    }  # fmt: skip
    return rec.Entry(**values | kw)


def test_scores_against_the_result_and_the_baseline_on_the_same_films() -> None:
    es = [entry(1, "2027-01", 0.5), entry(2, "2027-01", -1.5, 0.5), entry(3, "2027-02", None)]
    s = rec.stats(es)
    assert (s["n"], s["mae"], s["bias"], s["coverage"]) == (2, 1.0, -0.5, 0.5)
    assert s["baseline_mae"] == 0.75 and s["gain"] == -0.25  # the average was the better guess
    # a film without a baseline counts for the miss, not for the comparison
    s = rec.stats([*es, entry(4, "2027-01", 4.0, None)])
    assert s["mae"] == 2.0 and s["baseline_mae"] == 0.75 and s["gain"] == -0.25
    assert rec.stats([])["mae"] is None and rec.stats([])["gain"] is None
    # a sub-audience is judged by its own rating (6.5), against the film's Whistle
    [g] = rec.segment_stats(es)
    assert g["id"] == "mass" and g["n"] == 2 and g["mae"] == 1.0 and g["bias"] == 0.0
    assert g["coverage"] == 1.0


def test_months_roll_over_six_and_keep_the_empty_ones() -> None:
    es = [entry(1, "2027-01", 1.0), entry(2, "2027-03", 0.2), entry(3, "2027-07", 0.4)]
    rows = {r["month"]: r for r in rec.monthly(es, CFG)}
    assert list(rows) == [f"2027-0{i}" for i in range(1, 8)]
    assert rows["2027-02"]["n"] == 0 and rows["2027-02"]["rolling"]["n"] == 1
    assert rows["2027-06"]["rolling"]["mae"] == 0.6
    assert rows["2027-07"]["rolling"]["mae"] == pytest.approx(0.3)  # January rolled out
    assert rec._months("2026-11", "2027-02") == ["2026-11", "2026-12", "2027-01", "2027-02"]


def test_alerts_on_a_worsening_trend_or_a_better_baseline() -> None:
    day = date(2027, 4, 15)

    def months(*misses: float, n: int = 8, base: float = 9.0) -> list[rec.Entry]:
        return [
            entry(100 * m + i, f"2027-0{m + 1}", x, base)
            for m, x in enumerate(misses)
            for i in range(n)
        ]

    def kinds(es: list[rec.Entry], on: date = day) -> list[str]:
        return [a["kind"] for a in rec.alerts(es, CFG, on)]

    assert kinds(months(0.4, 0.8, 1.2)) == ["drift"]
    assert "0.40 → 0.60 → 0.80" in rec.alerts(months(0.4, 0.8, 1.2), CFG, day)[0]["text"]
    assert kinds(months(0.4, 0.8, 0.4)) == []  # worse once only
    assert kinds(months(0.4, 0.41, 0.42)) == []  # too small to count
    assert kinds(months(0.4, 0.8, 1.2), date(2027, 3, 20)) == []  # March is not over
    assert kinds(months(0.4, 0.8, 1.2, n=2)) == []  # too few films to say anything
    assert kinds(months(1.0, base=0.5)) == ["below_baseline"]
    assert kinds(months(1.0, base=0.5, n=7)) == []
    assert kinds([]) == []


def test_the_outlook_line_counts_watched_films_and_waits_for_eight() -> None:
    announced = [entry(i, "2027-01", 0.6) for i in range(20)]
    a = rec.accuracy(announced, CFG)
    assert a["status"] == "not_enough" and a["n"] == 0 and a["mae"] is None
    assert a["text"].startswith("Not enough forward films yet: 0 of 8")
    seven = [entry(50 + i, "2027-01", 0.6, watched=True) for i in range(7)]
    assert rec.accuracy(announced + seven, CFG)["status"] == "not_enough"
    a = rec.accuracy([*announced, *seven, entry(60, "2027-01", 0.6, watched=True)], CFG)
    assert a["text"] == "Persona accuracy: ±0.6 over 8 watched forward films"
    every = CFG.model_copy(update={"outlook_basis": "all"})
    assert rec.accuracy(announced, every)["text"] == "Persona accuracy: ±0.6 over 20 forward films"


def test_a_miss_names_the_terms_that_pushed_it_the_wrong_way() -> None:
    def t(tid: str, pts: float) -> dict[str, Any]:
        return {"id": tid, "label": tid.title(), "points": pts, "parts": [{"label": f"{tid} part"}]}

    terms = [t("taste", 0.2), t("hype", -0.5), t("support", 0.3), t("context", 0.0)]
    miss = entry(1, "2027-01", 2.0, terms=terms)  # predicted 2 too high
    assert [d["id"] for d in rec.drivers(miss)] == ["support", "taste"]
    assert rec.drivers(miss)[0]["top"] == "support part"
    hit = entry(2, "2027-01", 0.1, terms=terms)
    assert [d["id"] for d in rec.drivers(hit)] == ["hype", "support", "taste"]


def test_a_day_starts_in_india() -> None:
    late = datetime(2027, 1, 7, 18, 29, tzinfo=UTC)
    assert fw.day_of(late, CFG) == date(2027, 1, 7)
    assert fw.day_of(late + timedelta(minutes=1), CFG) == OUT


def test_a_forward_film_replaces_its_reconstruction() -> None:
    def case(title: str, rating: float) -> fit.Case:
        f = wf.announced_film(title, title, "tamil", OUT, {"genres": None, "runtime": None}, {})
        return fit.Case(f, dict.fromkeys(map(str, FITTED), 0.0), 6.0, rating, 1.0, False, None, 0)

    got = fit.merge_forward([case("A", 5.0), case("B", 5.0)], [case("B", 7.0)])
    assert [(c.film.title, c.rating) for c in got] == [("A", 5.0), ("B", 7.0)]


# --------------------------------------------------------------------------------------------
# The database
# --------------------------------------------------------------------------------------------
Clock = Any


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch, _today: None) -> Clock:  # noqa: F811
    """`clock(day)` moves the forward checks to noon in India on that day."""

    def go(day: date) -> None:
        t = datetime(day.year, day.month, day.day, 6, 30, tzinfo=UTC)
        monkeypatch.setattr(fw, "now", lambda: t)

    return go


@pytest.fixture
def built(
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    pg_schema: tuple[str, Engine],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[list[ps.BuildResult]]:
    """Upcoming releases in the source, then the monthly rebuild on 2026-12-22."""

    def wipe() -> None:
        with psf.begin() as s:
            s.execute(text("TRUNCATE persona_predictions, persona_prediction_scores"))
            s.execute(delete(WhistleScore))
            s.execute(delete(ModelVersion))

    for mod in ("amm.services.persona_forward", "amm.services.persona_rating", "amm.api.personas"):
        monkeypatch.setattr(f"{mod}.load_personas", lambda: tax)
    q = f'"{tax.source.schema_}"'
    with pg_schema[1].begin() as c:
        c.execute(text(f"ALTER TABLE {q}.tracked_releases ADD excluded boolean, ADD runtime int"))
        for i, (name, lang, out, excluded) in enumerate(
            [
                ("Vaanam Thodu", "tamil", OUT, False),
                ("Pothana Returns", "telugu", date(2027, 1, 14), None),
                ("Out Today", "tamil", date(2026, 12, 22), False),
                ("Too Far", "tamil", date(2027, 2, 21), False),
                ("Hindi Film", "hindi", date(2027, 1, 8), False),
                ("Postponed", "tamil", date(2027, 1, 1), True),
            ]
        ):
            c.execute(
                text(
                    f"INSERT INTO {q}.tracked_releases (id, entity_name, title, language, "
                    "release_date, genres, excluded) "
                    "VALUES (:i, :n, :n, :l, :d, 'Horror,Comedy', :x)"
                ),
                {"i": 100 + i, "n": name, "l": lang, "d": out, "x": excluded},
            )
        # the film table knows one of them too, and one film nobody tracks
        for key, name, lead in (("ta_v", "Vaanam Thodu", "Arulmozhi Varman"),
                                ("ta_n", "Nadu Nisi", "Karikalan Chola")):  # fmt: skip
            c.execute(
                text(
                    f"INSERT INTO {q}.india_movies_data_collection (id, movie_name, release_date, "
                    "language, genre, rating_10, rating_range, budget, lead_actor_1) VALUES "
                    "(:k, :n, '2027-01-08', 'tamil', 'Horror, Comedy', 9.9, 99999, 2000000, :l)"
                ),
                {"k": key, "n": name, "l": lead},
            )
    wipe()
    yield ps.rebuild(psf, tax=tax, as_of=ps.today(), tag_provider=None, profile_provider=None,
                     archetype_provider=None, data_dir=tmp_path)  # fmt: skip
    wipe()


def rows(sf: sessionmaker[Session], persona: str = "tamil") -> list[PersonaPrediction]:
    with sf() as s:
        q = select(PersonaPrediction).where(PersonaPrediction.persona_id == persona)
        return list(s.scalars(q.order_by(PersonaPrediction.title, PersonaPrediction.id)))


def whistle(sf: sessionmaker[Session], score: float | None, **kw: Any) -> None:
    row = {
        "slug": "vaanam-thodu", "aura_name": "Vaanam Thodu", "title": "Vaanam Thodu", "aka": [],
        "language": "tamil", "release_date": OUT, "score": score,
        "generated_at": datetime(2027, 1, 12, tzinfo=UTC),
    } | kw  # fmt: skip
    with sf.begin() as s:
        s.merge(WhistleScore(**row))


@pytest.mark.db
def test_a_rebuild_predicts_the_coming_releases(
    built: list[ps.BuildResult],
    clock: Clock,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
) -> None:
    assert {r.status for r in built} == {"built"}
    ps_ = rows(psf)
    # not today's, not beyond 60 days, not another language, not a postponed one
    assert [p.title for p in ps_] == ["Nadu Nisi", "Vaanam Thodu"]
    assert [p.title for p in rows(psf, "telugu")] == ["Pothana Returns"]
    assert len(rows(psf, "south_indian")) == 3
    p = ps_[1]
    assert p.persona_version == "2026-12" and p.release_date == OUT and not p.watched
    assert p.low <= p.rating <= p.high and p.movie_id is None
    terms = {t["id"]: t for t in p.terms}
    # announced facts only: the cast came from the film table, and nothing measured
    assert p.inputs["facts"]["leads"] == ["Arulmozhi Varman"]
    assert terms["support"]["points"] > 0 and terms["taste"]["points"] > 0
    assert terms["craft"]["points"] == 0 and p.inputs["facts"]["craft_points"] is None
    assert "9.9" not in str(p.inputs)  # what the table claims about its rating is not read
    assert p.inputs["rating"]["watched"] == 0
    assert {"young_urban", "mass"} <= {g["id"] for g in p.segments}
    # the same day again changes nothing; the daily run skips what this version has predicted
    again = fw.predict(psf, tax=tax, provider=None)
    assert again["new"] == 0 and again["unchanged"] == 6 and len(rows(psf)) == 2
    assert fw.predict(psf, tax=tax, provider=None, only_new=True)["unchanged"] == 0
    # a past build predicts nothing: it would not be a forward check
    n = len(rows(psf))
    ps.rebuild(psf, tax=tax, persona="tamil", as_of=date(2026, 11, 30), tag_provider=None,
               profile_provider=None, archetype_provider=None)  # fmt: skip
    assert len(rows(psf)) == n


@pytest.mark.db
def test_a_prediction_is_frozen(
    built: list[ps.BuildResult],
    psf: sessionmaker[Session],  # noqa: F811
) -> None:
    for stmt in ("UPDATE persona_predictions SET rating = 9", "DELETE FROM persona_predictions"):
        with pytest.raises(DBAPIError, match="frozen"), psf.begin() as s:
            s.execute(text(stmt))
    # nor can one be written on the release day (18:30 UTC is midnight in India)
    p = rows(psf)[1]
    row = {c.key: getattr(p, c.key) for c in PersonaPrediction.__table__.columns if c.key != "id"}
    late = datetime(2027, 1, 7, 18, 30, tzinfo=UTC)
    with pytest.raises(IntegrityError, match="before_release"), psf.begin() as s:
        s.add(PersonaPrediction(**row | {"inputs_hash": "x", "predicted_at": late}))
    with psf.begin() as s:
        s.add(PersonaPrediction(
            **row | {"inputs_hash": "x", "predicted_at": late - timedelta(minutes=1)}
        ))  # fmt: skip


@pytest.mark.db
def test_scoring_waits_for_the_whistle_then_follows_it(
    built: list[ps.BuildResult],
    clock: Clock,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
) -> None:
    frozen = rows(psf)[1]
    whistle(psf, 88.0, generated_at=datetime(2027, 1, 5, tzinfo=UTC))
    clock(date(2027, 1, 5))
    assert fw.score(psf)["new"] == 0  # not out: that number is buzz
    clock(OUT)
    r = fw.score(psf)
    assert r["new"] == 0 and r["waiting"] >= 1  # the same number, still from before the release
    whistle(psf, None)
    clock(date(2027, 1, 12))
    assert fw.score(psf)["new"] == 0  # out, but too few people have posted
    whistle(psf, 72.0)
    r = fw.score(psf)
    assert r["new"] == 2 and r["films"] == ["Vaanam Thodu"]  # Tamil and South Indian
    assert fw.score(psf)["updated"] == 0

    def one() -> rec.Entry:
        with psf() as s:
            return next(e for e in rec.load_entries(s, "tamil") if e.title == "Vaanam Thodu")

    e = one()
    assert e.actual == 7.2 and e.error == pytest.approx(frozen.rating - 7.2)
    whistle(psf, 65.0, generated_at=datetime(2027, 1, 20, tzinfo=UTC))
    clock(date(2027, 1, 20))
    assert fw.score(psf)["updated"] == 2
    e = one()
    assert (e.first_actual, e.actual, e.rating) == (7.2, 6.5, frozen.rating)

    # it had really come out before the prediction: not a forward check
    with psf.begin() as s:
        s.execute(text("TRUNCATE persona_prediction_scores"))
    whistle(psf, 65.0, release_date=date(2026, 12, 22))
    r = fw.score(psf)
    assert r["new"] == 0 and r["not_forward"] == 2


@pytest.mark.db
def test_the_last_prediction_before_release_counts_and_the_baseline_is_of_its_day(
    built: list[ps.BuildResult],
    clock: Clock,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    tmp_path: Path,
) -> None:
    assert rows(psf)[1].baseline is None  # no released film had a Whistle yet
    for i, (y, lang) in enumerate([(60, "tamil"), (80, "tamil"), (20, "telugu")]):
        whistle(psf, y, slug=f"old{i}", title=f"Old {i}", aura_name=None, language=lang,
                release_date=date(2026, 12, 4))  # fmt: skip
    ps.rebuild(psf, tax=tax, persona=["tamil", "south_indian"], as_of=ps.today(), force=True,
               tag_provider=None, profile_provider=None, archetype_provider=None,
               data_dir=tmp_path)  # fmt: skip
    mine = [p for p in rows(psf) if p.title == "Vaanam Thodu"]
    assert [p.persona_version for p in mine] == ["2026-12", "2026-12.2"]
    assert mine[1].baseline == 7.0
    south = [p for p in rows(psf, "south_indian") if p.title == "Vaanam Thodu"][-1]
    w = tax.language_weights(tax.persona("south_indian"))
    want = (w["tamil"] * 7.0 + w["telugu"] * 2.0) / (w["tamil"] + w["telugu"])
    assert south.baseline == pytest.approx(want, abs=1e-3)
    clock(date(2027, 1, 12))
    whistle(psf, 72.0)
    assert fw.score(psf)["new"] == 4
    with psf() as s:
        es = [e for e in rec.load_entries(s, "tamil") if e.actual is not None]
    assert len(es) == 1 and es[0].persona_version == "2026-12.2" and es[0].earlier == 1
    assert rec.stats(es)["baseline_mae"] == pytest.approx(0.2)


@pytest.mark.db
def test_a_film_we_analysed_is_predicted_with_its_craft(
    built: list[ps.BuildResult],
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    pipe_settings: Settings,
) -> None:
    mid = make_film(psf, pipe_settings, "Vaanam Thodu", 0.0)
    run_stage(psf, pipe_settings, mid)
    with psf.begin() as s:
        m = s.get(Movie, mid)
        assert m is not None
        m.tmdb = m.tmdb | {"original_language": "ta", "release_date": OUT.isoformat()}
        m.social = {"match": {"entity_name": "Vaanam Thodu"}}
    res = fw.predict(psf, ["tamil"], tax=tax, provider=None)
    assert res["new"] == 1  # the other film's facts did not change
    p = [p for p in rows(psf) if p.title == "Vaanam Thodu"][-1]
    assert p.watched and p.movie_id == mid
    craft = next(t for t in p.terms if t["id"] == "craft")
    assert craft["status"] == "ok" and p.inputs["facts"]["craft_points"] is not None
    assert p.inputs["offset"] == pytest.approx(
        p.inputs["rating"]["base"] + sum(t["points"] for t in p.terms if t["id"] in fw.NOT_FITTED),
        abs=0.01,
    )


@pytest.mark.db
def test_scored_films_join_the_fit_as_a_proposal_only(
    built: list[ps.BuildResult],
    clock: Clock,
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    whistle(psf, 72.0)
    clock(date(2027, 1, 12))
    seen: dict[str, Any] = {}
    real = fit.backtest

    def spy(*a: Any, **k: Any) -> Any:
        out = real(*a, **k)
        seen.update(out)
        # enough clean films that the fit is accepted
        extra = [fit.Case(**(c.__dict__ | {"rating": c.base + 1.4 * c.x["taste"]}))
                 for c in out["tamil"]]  # fmt: skip
        return {"tamil": extra * 3}

    monkeypatch.setattr(fit, "backtest", spy)
    small = CFG.model_copy(update={"refit": CFG.refit.model_copy(update={"new_films": 1})})
    monkeypatch.setattr(fw, "load_forward", lambda: small)
    monkeypatch.setattr(tax.__class__, "enabled", property(lambda self: [self.persona("tamil")]))
    res = fw.track(psf, tax=tax, provider=None)
    assert res["scored"]["new"] == 2 and "weight sets tested" in res["summary"]
    own = [c for c in seen["tamil"] if c.film.key == "vaanam-thodu"]
    assert len(own) == 1 and own[0].rating == 7.2 and own[0].x["taste"] > 0
    with psf() as s:
        [v] = pr.model_versions(s, "tamil")
        assert v.status == "proposed" and v.activated_at is None
        assert v.report["forward"] == {"n": 1, "films": ["vaanam-thodu"]}
        assert pr.persona_model(s, "tamil", load_persona_rating()).status == "default"
        assert fw.refit_due(s, "tamil", small) == 0  # until more films are scored
    assert fw.track(psf, tax=tax, provider=None)["fits"] == []


@pytest.mark.db
def test_api_and_cli(
    built: list[ps.BuildResult],
    clock: Clock,
    psf: sessionmaker[Session],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    whistle(psf, 20.0)  # far below any prediction
    clock(date(2027, 1, 12))
    fw.score(psf)
    app.dependency_overrides[get_sessionmaker] = lambda: psf
    try:
        with TestClient(app) as c:
            d = c.get("/api/personas/tamil/track-record").json()
            groups = {g["id"]: g for g in d["groups"]}
            assert (
                groups["all"]["n"] == groups["announced"]["n"] == 1 and not groups["watched"]["n"]
            )
            assert d["accuracy"]["status"] == "not_enough" and d["proposal"] is None
            # Nadu Nisi came out the same day and has no Whistle yet
            assert d["pending"] == {"upcoming": 0, "waiting": 1, "next_release": None,
                                    "last_release": None}  # fmt: skip
            assert d["hits"] == [] and d["misses"][0]["title"] == "Vaanam Thodu"
            assert d["misses"][0]["error"] > 0 and not d["misses"][0]["covered"]
            assert all(t["points"] > 0 for t in d["misses"][0]["drivers"])
            assert [m["month"] for m in d["months"]] == ["2027-01"]
            items = c.get("/api/personas/tamil/predictions").json()["items"]
            assert {x["status"] for x in items} == {"scored", "waiting"} and items[0]["terms"]
            url = "/api/personas/telugu/predictions"
            assert len(c.get(url, params={"status": "pending"}).json()["items"]) == 1
            assert c.get(url, params={"status": "nope"}).status_code == 422
            assert c.get("/api/personas/nobody/track-record").status_code == 404
            cards = {x["id"]: x for x in c.get("/api/personas").json()["items"]}
            assert cards["tamil"]["alerts"] == []
    finally:
        app.dependency_overrides.clear()

    from amm.cli import app as cli

    monkeypatch.setattr("amm.core.db._session_factory", lambda: psf)
    run = CliRunner()
    out = run.invoke(cli, ["persona", "track-record", "tamil"])
    assert out.exit_code == 0, out.output
    assert "Not enough forward films yet" in out.output and "Vaanam Thodu" in out.output
    out = run.invoke(cli, ["persona", "score", "--no-sync"])
    assert out.exit_code == 0 and "0 predictions scored" in out.output
    clock(date(2026, 12, 23))
    with psf() as s:
        n = s.scalar(select(func.count()).select_from(PersonaPrediction))
    out = run.invoke(cli, ["persona", "predict", "--persona", "telugu", "--no-llm"])
    assert out.exit_code == 0 and "already predicted" in out.output
    with psf() as s:
        assert s.scalar(select(func.count()).select_from(PersonaPrediction)) == n
    assert run.invoke(cli, ["persona", "predict", "--persona", "nobody"]).exit_code == 2
    assert run.invoke(cli, ["persona", "track-record", "nobody"]).exit_code == 2
    both = ["persona", "fit", "--include-forward", "--activate"]
    assert run.invoke(cli, both).exit_code == 2
