"""Whistle: the feed, matching, the calibration and its use in a rating. No live site or TMDB."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ModelVersion, Movie, RatingTruth, WhistleScore
from amm.services import persona_rating as pr
from amm.services import rating_outlook as ro
from amm.services import whistle as wh
from amm.services import whistle_fit as wf
from amm.services.persona_terms import Facts
from amm.taxonomy.outlook import load_outlook
from amm.taxonomy.persona_rating import FITTED, load_persona_rating
from amm.taxonomy.whistle import load_whistle
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_persona_rating_api import client, film  # noqa: F401  (fixtures)

CFG, TAX = load_persona_rating(), load_whistle()


def scored(i: int, lang: str, y: float, taste: float = 0.0, plain: float = 6.0) -> wh.Scored:
    x = dict.fromkeys(map(str, FITTED), 0.0) | {"taste": taste}
    return wh.Scored(f"f{i}", f"Film {i}", lang, date(2026, 12, 4), y, x, plain)


# -- the maths ----
def test_a_language_level_is_pulled_towards_all_films() -> None:
    fs = [scored(0, "tamil", 8), scored(1, "tamil", 8), scored(2, "telugu", 5)]
    assert wh.level(fs, "tamil", 0) == 8
    assert 7 < wh.level(fs, "tamil", 2) < 8
    assert wh.level(fs, "kannada", 2) == pytest.approx(7)


def test_a_films_own_score_never_enters_its_prediction() -> None:
    def use(own: float) -> wh.Applied | None:
        fs = [scored(i, "tamil", 6 + i % 3, i % 3 / 5) for i in range(9)] + [
            scored(99, "tamil", own, 0.4)
        ]
        cal = wh.Calibration("v", fs, 1.0, 2.0, fitted=True)
        return cal.without("f99", {"tamil": 1.0}, CFG)

    assert use(1.0) == use(10.0)
    got = use(1.0)
    assert got is not None and got.left_out and len(got.peers) == 9
    cal = wh.Calibration("v", [scored(0, "tamil", 7)], 1.0, 2.0, fitted=False)
    assert cal.without("f0", {"tamil": 1.0}, CFG) is None  # nothing else to learn from


def test_level_and_term_weights_are_judged_separately() -> None:
    rng = np.random.default_rng(3)
    base = {"tamil": 7.5, "telugu": 5.0}
    langs = [("tamil", "telugu")[i % 2] for i in range(40)]
    xs = rng.normal(0, 0.8, 40)

    def films(slope: float) -> list[wh.Scored]:
        return [
            scored(i, q, base[q] + slope * x + rng.normal(0, 0.1), float(x))
            for i, (q, x) in enumerate(zip(langs, xs, strict=True))
        ]

    rep = wf.judge(films(1.8), CFG, TAX)
    assert rep["accepted"] and rep["use"] == "fitted" and rep["weights"]["taste"] > 1.2
    rep = wf.judge(films(0.6), CFG, TAX)  # the defaults are already right
    assert rep["accepted"] and rep["use"] == "default" and rep["weights"] == CFG.weights
    # nothing to learn: the scores are the same everywhere and the old rating is already good
    flat = [scored(i, q, 6 + rng.normal(0, 0.5)) for i, q in enumerate(langs)]
    assert not wf.judge(flat, CFG, TAX)["accepted"]
    assert wf.judge(flat[:4], CFG, TAX)["status"] == "insufficient"


def test_before_the_release_there_is_no_rating() -> None:
    row = WhistleScore(slug="a", title="A", language="tamil", score=69.0,
                       release_date=date(2026, 12, 4))  # fmt: skip
    assert wh.rating_of(row, date(2026, 12, 4)) == 6.9
    assert wh.rating_of(row, date(2026, 12, 3)) is None
    row.score = None
    assert wh.rating_of(row, date(2026, 12, 9)) is None


def test_unwatched_keeps_only_what_was_announced() -> None:
    f = Facts(
        title="A", release=None, language="tamil", genres=["Drama"], leads=["Star A"], runtime=140,
        has_songs=True, cbfc="UA", cbfc_note="Ours.", tags=[{"id": "x", "weight": 1.0}],
        themes={"politics": {"strength": 1.0}}, emotions={"joy": 1.0}, scores={"songs": 50},
        craft_points=-0.4,
    )  # fmt: skip
    g = pr.unwatched(f)
    assert (g.genres, g.leads, g.runtime) == (["Drama"], ["Star A"], 140)
    assert g.craft_points is None and g.has_songs is None and g.cbfc is None
    assert not (g.tags or g.themes or g.emotions or g.scores)
    f.cbfc_note = ""  # the board's own certificate is public
    assert pr.unwatched(f).cbfc == "UA"


# -- the database ----
def feed(tmp_path: Path, *films: dict[str, Any]) -> str:
    p = tmp_path / "whistle-scores.json"
    p.write_text(json.dumps({"generatedAt": "2026-12-23T08:50:22.901Z", "films": list(films)}))
    return str(p)


def entry(slug: str, whistle: float | None = 72, **kw: Any) -> dict[str, Any]:
    return {"slug": slug, "auraId": 7, "auraName": "Thee Pidi", "title": "Thee Pidi", "aka": [],
            "language": "Tamil", "releaseDate": "2026-11-20", "whistle": whistle} | kw  # fmt: skip


@pytest.fixture
def clean(psf: sessionmaker[Session]) -> Iterator[None]:  # noqa: F811
    def wipe() -> None:
        with psf.begin() as s:
            s.execute(delete(WhistleScore))
            s.execute(delete(ModelVersion).where(ModelVersion.kind == wh.KIND))

    wipe()
    yield
    wipe()


@pytest.mark.db
def test_sync_mirrors_the_feed(
    clean: None,
    psf: sessionmaker[Session],  # noqa: F811
    tmp_path: Path,
) -> None:
    res = wh.sync(psf, feed(tmp_path, entry("a"), entry("b", None), entry("c", 140)))
    assert (res["films"], res["scored"], res["skipped"]) == (2, 1, 1)
    wh.sync(psf, feed(tmp_path, entry("a", 65)))  # b was withdrawn
    with psf() as s:
        rows = list(s.scalars(select(WhistleScore)))
        assert [(r.slug, r.score, r.language) for r in rows] == [("a", 65.0, "tamil")]
    wh.sync(psf, feed(tmp_path))
    with psf() as s:
        assert len(list(s.scalars(select(WhistleScore)))) == 1  # an empty feed deletes nothing
    with pytest.raises(wh.FeedError):
        wh.read_feed(str(tmp_path / "missing.json"))


@pytest.mark.db
def test_whistle_is_the_first_truth_and_the_calibration_leaves_the_film_out(
    clean: None,
    client: TestClient,  # noqa: F811
    film: int,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = f"/api/movies/{film}/outlook"
    before = client.get(url, params={"persona": "tamil"}).json()
    assert client.get("/api/whistle").json()["watched"]["n"] == 0  # no Whistle yet
    assert before["truth"]["best"] is None or before["truth"]["best"]["source"] != "whistle"

    wh.sync(psf, feed(tmp_path, entry("thee-pidi", 72)))
    with psf() as s:  # matched by title, language and release; the id is another film's
        m = s.get(Movie, film)
        assert m is not None
        row = wh.find(s, m)
        assert row is not None and row.slug == "thee-pidi"
        best = ro.best_truth(ro.truth_candidates(s, m, load_outlook()))
        assert best is not None and (best["source"], best["value"]) == ("whistle", 7.2)

    day = date(2026, 12, 4)
    films = [scored(i, "tamil", 8.0 + (i % 3) / 10) for i in range(20)]
    films += [scored(50 + i, "telugu", 5.0) for i in range(10)]
    others = list(films)
    films.append(wh.Scored("thee-pidi", "Thee Pidi", "tamil", day, 1.0, films[0].x, 6.0))
    monkeypatch.setattr(wf, "collect", lambda *a, **k: (films, ["Lost: not in tracked_releases"]))
    lens = pr.Lens(psf, today=day + timedelta(days=19))
    v = wf.fit(lens)
    assert v.status == "proposed" and v.report["skipped"]
    d = client.get("/api/whistle").json()
    assert d["calibration"]["status"] == "proposed" and d["scored"] == 1
    with psf.begin() as s:
        wf.activate(s, v.id)

    o = client.get(url, params={"persona": "tamil"}).json()
    r = o["persona_rating"]
    assert o["truth"]["best"]["value"] == 7.2
    assert r["model"]["status"] == "whistle" and "own score is left out" in r["model"]["note"]
    assert r["rating"]["scale"] == "whistle" and r["rating"]["films"] == 20
    assert r["rating"]["base"] == pytest.approx(  # its own 1.0 is not in it
        wh.level(others, "tamil", TAX.calibration.level_films), abs=1e-3
    )
    d = client.get("/api/whistle").json()
    assert d["new_since_fit"] == 0
    # the accuracy counts only the film we watched, not the 31 of the starting level
    w = d["watched"]
    assert (w["n"], w["needed"], w["range"]) == (1, 8, None)
    assert w["films"][0]["movie_id"] == film
    assert w["films"][0]["predicted"] == r["rating"]["value"]
    assert w["mae"] == pytest.approx(abs(r["rating"]["value"] - 7.2), abs=0.01)
    x = r["rating"]
    assert x["base"] + x["announced"] + x["watched"] == pytest.approx(x["total"], abs=0.01)

    # a film with only an IMDb rating is compared with that, and never counts as Whistle's
    with psf.begin() as s:
        s.execute(delete(WhistleScore))
        s.merge(RatingTruth(movie_id=film, imdb_rating=8.0, imdb_votes=50_000))
    w = client.get("/api/whistle").json()["watched"]
    assert (w["n"], w["mae"], w["imdb_n"]) == (0, None, 1)
    assert w["films"][0]["whistle"] is None and w["films"][0]["miss"] is None
    assert w["imdb_mae"] == pytest.approx(8.0 - w["films"][0]["predicted"], abs=0.01)
    with psf.begin() as s:
        s.execute(delete(RatingTruth).where(RatingTruth.movie_id == film))

    with psf.begin() as s:
        wf.rollback(s)
        with pytest.raises(ValueError):
            wf.activate(s, 10**9)
    r = client.get(url, params={"persona": "tamil"}).json()["persona_rating"]
    assert r["rating"]["scale"] == "imdb" and r["id"] == before["persona_rating"]["id"]
