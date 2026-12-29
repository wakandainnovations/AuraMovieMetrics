"""Predicting how much of the audience praises the direction."""

from __future__ import annotations

import numpy as np
import pytest

from amm.services import direction_appeal as da
from amm.taxonomy.direction_appeal import load_direction_appeal
from amm.taxonomy.reception import load_reception

CFG = load_direction_appeal()
SHARES = {i: 80.0 + i for i in range(10)}


def test_a_film_is_never_judged_by_its_own_summary() -> None:
    films = [da.Known(1, 1, "A", 50.0, 81.0), da.Known(2, 2, "B", 60.0, 82.0)]
    judged = {1: 50.0, 2: 60.0}
    a = da.appeal(1, 1, 50.0, films, judged, SHARES)
    films[0] = da.Known(1, 1, "A", 50.0, 0.0)
    assert da.appeal(1, 1, 50.0, films, judged, SHARES | {1: 0.0}) == a
    assert a["films"] == 1 and a["usual_films"] == 9


def test_an_ordinary_film_gets_the_usual_praise_and_only_a_weak_one_is_disliked() -> None:
    judged = {i: 50.0 for i in range(2, 8)}
    ordinary = da.appeal(1, None, 50.0, [], judged, SHARES)
    assert ordinary["value"] == pytest.approx(ordinary["usual"], abs=0.1) and ordinary["liked"]
    assert da.appeal(1, None, 65.0, [], judged, SHARES)["value"] > ordinary["value"]
    assert not da.appeal(1, None, 25.0, [], judged, SHARES)["liked"]


def test_it_works_before_there_is_any_film_to_compare_with() -> None:
    d = da.appeal(1, None, 50.0, [], {1: 50.0}, {})
    assert d["value"] == 50.0 and d["errors"] == {} and not d["learned"]


def _films(n: int, slope: float, noise: float = 0.0) -> list[da.Known]:
    rng = np.random.default_rng(3)
    out = []
    for i in range(n):
        x = float(rng.uniform(30, 70))
        z = 1.0 + slope * (x - 50) / 10 + float(rng.normal(0, noise))
        out.append(da.Known(i, i, f"F{i}", x, 100 / (1 + float(np.exp(-z)))))
    return out


def test_it_learns_only_from_enough_films_and_only_when_that_is_better() -> None:
    def ask(films: list[da.Known]) -> dict:  # type: ignore[type-arg]
        return da.appeal(99, None, 60.0, films, {f.movie_id: f.score for f in films},
                         {f.entity_id: f.share for f in films})  # fmt: skip

    few = ask(_films(CFG.fit.min_films - 1, 1.8))
    assert not few["learned"] and "learned" not in few["errors"]
    many = ask(_films(CFG.fit.min_films + 5, 1.8))
    assert many["learned"] and many["errors"]["learned"] < many["errors"]["set"]
    even = [da.Known(i, i, f"F{i}", 50.0, 50.0) for i in range(CFG.fit.min_films + 5)]
    assert not ask(even)["learned"]  # nothing to gain


def test_liked_means_the_same_here_as_in_the_audience_check() -> None:
    k = load_reception().summaries
    assert (
        CFG.liked_from == pytest.approx(50 * (1 + k.clear_net)) and CFG.min_posts == k.clear_posts
    )
