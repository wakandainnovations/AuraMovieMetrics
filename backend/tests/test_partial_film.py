"""Films of which only a part was analysed."""

from __future__ import annotations

from typing import Any

import pytest

from amm.db.models import Movie
from amm.services.partial_film import partial, teaches
from amm.taxonomy.learning import load_learning

CFG = load_learning()


def movie(done: float | None, claimed: float | None = None, runtime: int | None = None) -> Movie:
    rate = 1_000_000
    size = None if claimed is None else int(claimed * rate / 8)
    info: dict[str, Any] = {} if claimed is None else {"bit_rate": rate}
    return Movie(
        title="x", source_path="/x", duration_s=done, file_size_bytes=size, codec_info=info,
        tmdb={"runtime": runtime}, tmdb_id=7,
    )  # fmt: skip


def test_a_cut_off_download_is_partial() -> None:
    got = partial(movie(1980, 7860, 132), CFG)
    assert got is not None and "stops early" in got["why"]
    assert (got["analysed_s"], got["full_s"]) == (1980, 7920)
    unknown = partial(movie(1980, 7860), CFG)  # not on TMDB: the file's own claim
    assert unknown is not None and unknown["full_s"] == pytest.approx(7860)


def test_a_file_much_shorter_than_the_running_time_is_partial() -> None:
    got = partial(movie(3000, 3000, 130), CFG)
    assert got is not None and "TMDB" in got["why"] and got["share"] == pytest.approx(0.385)


@pytest.mark.parametrize(
    "m",
    [movie(7070, 7070, 123), movie(7070), movie(7070, 7070, 0), movie(None, 7070, 123)],
)
def test_a_whole_film_or_an_unknown_length_is_not(m: Movie) -> None:
    assert partial(m, CFG) is None


def test_a_partial_film_teaches_nothing() -> None:
    assert teaches(movie(7800, 7800, 132), CFG)
    assert not teaches(movie(1980, 7860, 132), CFG)
    assert not teaches(movie(7800, 7800, 132), CFG.model_copy(update={"leave_out": {7: "why"}}))
