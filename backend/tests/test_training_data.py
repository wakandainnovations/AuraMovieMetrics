"""Training data (P26d): the outcome history, frozen samples and the dataset. No network."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Movie, OutcomeObservation, TrainingSample
from amm.services import persona_rating as pr
from amm.services import training_data as td
from amm.services import whistle as wh
from amm.taxonomy.personas import PersonaTaxonomy
from amm.taxonomy.predictor import load_predictor
from amm.taxonomy.training import load_training
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_persona_rating_api import film  # noqa: F401  (fixture)
from tests.test_predictor_pipeline import export
from tests.test_whistle import clean, entry  # noqa: F401  (fixture)


# -- the maths ----
def test_resample_leaves_gaps_empty_and_ignores_the_credits() -> None:
    t = np.arange(0, 100, 1.0)
    v = np.where(t < 10, 99.0, t)  # the first 10 s are credits
    v[(t >= 50) & (t < 60)] = np.nan
    got = td.resample(t, v, 10, 100, 9)
    assert got[0] == pytest.approx(14.5) and got[4] is None and got[8] == pytest.approx(94.5)
    st = td.curve_stats(got)
    assert st["slope"] is not None and st["slope"] > 0 and st["end"] == pytest.approx(94.5)
    assert set(td.curve_stats([None, 1.0]).values()) == {None}


def test_a_score_is_read_at_the_same_age_for_every_film() -> None:
    rel = date(2026, 11, 20)
    seen = [(date(2026, 11, 18), 9.9), (date(2026, 11, 26), 7.0), (date(2026, 12, 20), 6.0)]
    assert td.at_age(seen, rel, 7, 3) == 7.0
    assert td.at_age(seen, rel, 30, 3) == 6.0
    assert td.at_age(seen, rel, 14, 3) is None  # nobody looked then
    assert td.at_age(seen, rel, 1, 3) is None  # before the release it is buzz


def test_every_excluded_input_exists() -> None:
    assert set(load_training().exclude) <= set(load_predictor().keys())


def test_readiness_reports_what_a_model_would_learn_by_mistake() -> None:
    def one(i: int, version: str) -> TrainingSample:
        return TrainingSample(
            movie_id=i, title=f"F{i}", language="tamil", version="1", schema_version="1",
            inputs={"features": {"a": 1.0, "b": None}},
            lineage={"stages": {"shots": {"version": version}}, "llm": {}},
        )  # fmt: skip

    ys: dict[int, dict[str, Any]] = {1: {"y_whistle": 7.2}, 2: {"y_whistle": None}}
    r = td.readiness([one(1, "1"), one(2, "2")], ys, load_training())
    assert (r["watched"], r["labelled"], r["unfilled"]) == (2, 1, ["b"])
    assert any("shots differs" in w for w in r["warnings"])
    assert td.readiness([one(1, "1")], ys, load_training())["warnings"] == []


# -- the database ----
@pytest.fixture
def empty(psf: sessionmaker[Session]) -> Iterator[None]:  # noqa: F811
    def wipe() -> None:
        with psf.begin() as s:  # rows cannot be deleted
            s.execute(text("TRUNCATE training_samples, outcome_observations"))

    wipe()
    yield
    wipe()


def feed(tmp_path: Path, day: str, *films: dict[str, Any]) -> str:
    p = tmp_path / "feed.json"
    p.write_text(json.dumps({"generatedAt": f"{day}T08:00:00Z", "films": list(films)}))
    return str(p)


@pytest.mark.db
def test_the_history_outlives_the_feed(
    empty: None,
    clean: None,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wh.sync(psf, feed(tmp_path, "2026-11-27", entry("a", 80), entry("b", None)))
    wh.sync(psf, feed(tmp_path, "2026-11-28", entry("a", 70)))
    wh.sync(psf, feed(tmp_path, "2026-11-28", entry("a", 71)))  # the same day again
    wh.sync(psf, feed(tmp_path, "2026-11-29", entry("c", 50)))  # a left the feed
    with psf() as s:
        q = select(OutcomeObservation).order_by(OutcomeObservation.observed_on)
        got = [(o.film_ref, o.observed_on.day, o.value) for o in s.scalars(q)]
    assert got == [("a", 27, 80.0), ("a", 28, 71.0), ("c", 29, 50.0)]

    monkeypatch.setattr(td, "load_personas", lambda: tax)
    assert td.observe_feedback(psf) == 3
    assert td.observe_feedback(psf) == 0  # nothing changed
    with psf() as s:
        o = s.scalars(select(OutcomeObservation).where(OutcomeObservation.metric == "pacing")).one()
        assert (o.film_ref, o.value, o.n) == ("77", -1.0, 12)


@pytest.mark.db
def test_analysis_freezes_a_sample_and_build_joins_the_labels(
    empty: None,
    clean: None,  # noqa: F811
    film: int,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tax: PersonaTaxonomy,  # noqa: F811
    pipe_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(td, "load_personas", lambda: tax)
    data = pipe_settings.amm_data_dir
    export(psf, pipe_settings, film)  # the last stage of an analysis
    with psf() as s:
        x = s.scalars(select(TrainingSample)).one()
    post = {f.key for f in load_predictor().features() if f.avail == "post"}
    assert x.language == "tamil" and not (post | set(load_training().exclude)) & set(
        x.inputs["features"]
    )
    assert x.inputs["features"]["engagement_mean"] is not None and x.inputs["scenes"]
    assert td.snapshot(psf, film, data) == (x.id, False)

    with pytest.raises(DBAPIError, match="frozen"), psf.begin() as s:
        s.execute(text("UPDATE training_samples SET title = 'x'"))
    with pytest.raises(DBAPIError, match="frozen"), psf.begin() as s:
        s.execute(text("DELETE FROM training_samples"))

    with psf.begin() as s:
        m = s.get(Movie, film)
        assert m is not None
        m.status = "analyzed"
        m.tmdb = m.tmdb | {"vote_average": 1.0, "vote_count": 9999}  # reception is not an input
    assert td.snapshot(psf, film, data) == (x.id, False)

    wh.sync(psf, feed(tmp_path, "2026-11-27", entry("thee-pidi", 90)))
    wh.sync(psf, feed(tmp_path, "2026-12-20", entry("thee-pidi", 72)))
    got = td.build(psf, data, lens=pr.Lens(psf, tax=tax))
    out = Path(got["dir"])
    assert (got["watched"], got["labelled"], got["problems"]) == (1, 1, [])
    [row] = pq.read_table(out / "films.parquet").to_pylist()
    assert (row["y_whistle"], row["y_whistle_d7"], row["y_whistle_d14"]) == (7.2, 9.0, None)
    assert row["p_taste"] > 0 and "x_engagement_mean" in row
    assert not any(k.startswith(("x_social", "x_tmdb_vote")) for k in row)

    market = pq.read_table(out / "market.parquet").to_pylist()
    assert market and "Thee Pidi" not in {r["title"] for r in market}
    man = json.loads((out / "manifest.json").read_text())
    roles = {c["column"]: c["role"] for c in man["dictionary"] if c["table"] == "films"}
    assert roles["y_whistle"] == "label" and roles["p_taste"] == roles["x_genres"] == "input"
    st = td.status(psf)
    assert st["not_captured"] == [] and st["history"]["whistle"] == {"days": 2, "films": 1}
