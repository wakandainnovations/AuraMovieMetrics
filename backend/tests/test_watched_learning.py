"""Learning from watched films (P26e): the correction, score shifts, points said, and the loop from
a Whistle to the next film's rating. No live LLM: a fake provider answers."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ModelVersion, Movie
from amm.llm.provider import LLMError, LLMResult
from amm.services import learned as ln
from amm.services import persona_rating as pr
from amm.services import rating_outlook as ro
from amm.services import watched_learning as wl
from amm.services import whistle as wh
from amm.taxonomy.learning import load_learning
from amm.taxonomy.outlook import load_outlook
from tests.test_persona_pipeline import _today, psf, src, tax  # noqa: F401  (fixtures)
from tests.test_persona_rating_api import client, film  # noqa: F401  (fixtures)
from tests.test_whistle import clean, entry, feed  # noqa: F401  (fixtures)

CFG = load_learning()
TAMIL = {"tamil": 1.0}


def lesson(i: int, miss: float, language: str = "tamil", va: float = 5.0, **kw: Any) -> ln.Lesson:
    return ln.Lesson(i, f"f{i}", f"Film {i}", language, 6.0 + miss, 6.0, {"va": va},
                     f"2026-12-{i % 28 + 1:02d}", **kw)  # fmt: skip


def points(films: list[ln.Lesson], kind: str = "level", va: float = 5.0) -> float:
    return sum(ln.predict(films, TAMIL, {"va": va}, kind, CFG.rating))


# -- the rating ----
def test_the_correction_closes_in_on_the_usual_miss() -> None:
    got = [points([lesson(i, 1.0) for i in range(n)]) for n in (0, 1, 3, 10, 60)]
    assert got == sorted(got) and got[0] == 0
    assert 0 < got[1] < 0.5  # one film proves little
    assert got[-1] == pytest.approx(1.0, abs=0.05)
    assert points([lesson(i, -1.0) for i in range(10)]) == pytest.approx(-got[3])
    # films of another language teach less, and nothing moves a rating without limit
    assert 0 < points([lesson(i, 1.0, "telugu") for i in range(3)]) < got[2]
    assert points([lesson(i, 4.0) for i in range(60)]) == pytest.approx(CFG.rating.cap)


def test_learning_is_off_when_it_does_not_help() -> None:
    assert ln.choose([lesson(0, 2.0)], CFG.rating)[0] == "none"  # nothing to test it on
    assert ln.choose([lesson(i, 1.0) for i in range(4)], CFG.rating)[0] == "level"
    mixed = [lesson(i, 1.0 if i % 2 else -1.0) for i in range(4)]
    kind, mae = ln.choose(mixed, CFG.rating)
    assert kind == "none" and mae["level"] > mae["none"]


def test_more_films_let_the_miss_depend_on_what_was_measured() -> None:
    va = np.linspace(3, 7, 12)
    films = [lesson(i, float(5 - v), va=float(v)) for i, v in enumerate(va)]
    kind, _ = ln.choose(films, CFG.rating)
    assert kind == "craft"
    assert points(films, kind, 3.0) > 0.5 and points(films, kind, 7.0) < -0.5
    assert ln.choose(films[:3], CFG.rating)[1].keys() == {"none", "level"}


def test_the_replay_uses_only_earlier_films() -> None:
    films = [lesson(i, 1.0) for i in range(6)]
    steps = ln.replay(films, CFG.rating)
    assert [x["learned_from"] for x in steps] == [0, 0, 2, 3, 4, 5]
    misses = [abs(x["miss"]) for x in steps]
    assert misses == sorted(misses, reverse=True) and misses[-1] < 0.4
    changed = [*films[:-1], lesson(5, -3.0)]
    assert ln.replay(changed, CFG.rating)[:-1] == steps[:-1]


# -- the scores ----
def with_score(i: int, value: float, liked: bool) -> ln.Lesson:
    return lesson(i, 0.0, scores={"interval": {"value": value, "liked": liked}})


def test_a_score_moves_to_the_audiences_side() -> None:
    def shift(*rows: tuple[float, bool]) -> float:
        got = ln.shifts([with_score(i, *r) for i, r in enumerate(rows)], 65.0, CFG)
        return float(got["interval"]["shift"]) if got else 0.0

    assert shift((55, True)) == 0  # one film is not enough
    few, many = shift((57, True), (57, True)), shift(*[(57, True)] * 12)
    assert 0 < few < many <= 8
    assert shift((80, False), (75, False)) < 0
    assert shift((80, True), (50, False)) == 0  # already right
    assert abs(shift(*[(10, True)] * 30)) == CFG.scores.cap


def test_fixes_and_strengths_read_the_score_as_learned() -> None:
    def fix(cid: str, current: float, impact: float) -> dict[str, Any]:
        return {"id": cid, "kind": "component", "current": current, "target": 65.0,
                "impact_va": impact, "impact_rating": impact, "rank": 0}  # fmt: skip

    def taught(shift: float) -> dict[str, dict[str, Any]]:
        return {"interval": {"shift": shift, "why": "Taught."}}

    items = [fix("interval", 55.0, 0.4), fix("songs", 50.0, 0.3)]
    out = ro.apply_lessons([dict(x) for x in items], taught(6), 70.0)
    assert [(x["id"], x["rank"]) for x in out] == [("songs", 1), ("interval", 2)]
    assert out[1]["impact_rating"] == 0.16 and out[1]["lesson"] == "Taught."
    assert out[0]["impact_rating"] == 0.3 and "lesson" not in out[0]
    assert ro.apply_lessons([dict(x) for x in items], {}, 70.0)[0]["impact_va"] == 0.4

    card = {"rating": {"components": {"interval": {"value": 62.0}}}}
    cfg = load_outlook()
    assert ro.strengths(card, cfg) == []
    assert ro.strengths(card, cfg, taught(9))[0]["value"] == 62.0  # our score is shown as it is
    assert ro.apply_lessons([fix("interval", 62.0, 0.1)], taught(9), 70.0) == []  # not both


# -- what the audience said ----
def aspect(name: str, audience: str, score: float | None, agree: bool | None) -> dict[str, Any]:
    line = [{"text": f"The {name}."}]
    liked = audience == "liked"
    return {"aspect": name, "label": name.capitalize(), "audience": audience, "score": score,
            "agree": agree, "liked": 9 if liked else 0, "disliked": 0 if liked else 9,
            "praise": line if liked else [], "criticism": [] if liked else line}  # fmt: skip


CHECK = {
    "aspects": [
        aspect("overall", "liked", None, None),
        aspect("climax", "liked", 72.0, True),
        aspect("interval_scene", "liked", 55.0, False),
        aspect("story", "liked", None, None),
        aspect("comedy", "disliked", None, None),
        aspect("music", "mixed", 58.0, None),
    ]
}
OURS = [
    {"id": "w1", "side": "works", "text": "A fresh story", "why": ""},
    {"id": "n1", "side": "needs_work", "text": "Trim the drag", "why": ""},
]


class Fake:
    name = model = "fake"

    def __init__(self, answers: list[dict[str, Any]] | None) -> None:
        self.answers, self.asked = answers, ""

    def complete_json(self, system: str, user: Any, schema: Any, **kw: Any) -> LLMResult:
        self.asked = str(user)
        if self.answers is None:
            raise LLMError("down")
        return LLMResult(data={"answers": self.answers}, provider="fake", model="fake")


def compare(provider: Any, tmp_path: Path) -> tuple[dict[str, str], dict[str, Any]]:
    d = wl.compare_points("A Film", CHECK, OURS, provider, tmp_path)
    return {x["aspect"]: x["status"] for x in d["items"]}, d


def test_points_the_audience_made_are_said_opposite_or_missed(tmp_path: Path) -> None:
    def ans(i: int, match: str, ours: str | None) -> dict[str, Any]:
        return {"audience": i, "match": match, "ours": ours, "reason": "Because."}

    fake = Fake([ans(1, "none", None), ans(2, "none", None), ans(3, "same", "w1"),
                 ans(4, "none", None)])  # fmt: skip
    got, d = compare(fake, tmp_path)
    assert "4. Comedy (disliked)" in fake.asked and "Overall" not in fake.asked
    # a measured score counts when no point was matched
    assert got == {"climax": "said", "interval_scene": "opposite", "story": "said",
                   "comedy": "missed"}  # fmt: skip
    assert (d["compared"], d["said"], d["opposite"], d["missed"]) == (4, 2, 1, 1)
    # the direction comes from the lists, not from the model; an unknown id is no match
    got, _ = compare(Fake([ans(3, "same", "n1"), ans(4, "same", "x9")]), tmp_path / "b")
    assert got["story"] == "opposite" and got["comedy"] == "missed"


def test_without_an_llm_only_the_scores_are_compared(tmp_path: Path) -> None:
    for provider in (None, Fake(None)):
        got, d = compare(provider, tmp_path)
        assert d["method"] == "scores" and d["compared"] == 2 and d["missed"] == 0
        assert got["story"] == got["comedy"] == "unknown"
    assert wl.score_lessons(CHECK) == {
        "climax": {"value": 72.0, "liked": True},
        "interval": {"value": 55.0, "liked": True},
    }


def test_points_follow_a_score_given_after_they_were_compared(tmp_path: Path) -> None:
    def none(i: int, reason: str) -> dict[str, Any]:
        return {"audience": i, "match": "none", "ours": None, "reason": reason}

    _, d = compare(Fake([none(3, "We do not mention the story."),
                         none(4, "OURS has no point about comedy.")]), tmp_path)  # fmt: skip
    why = {x["aspect"]: x["why"] for x in d["items"]}
    assert why["story"] == "We do not mention the story."
    assert why["comedy"] == ln.NOT_MENTIONED  # the prompt's own words are not for users
    assert (d["said"], d["opposite"], d["missed"]) == (1, 1, 2)

    scored = [aspect("comedy", "disliked", 44.0, True), aspect("climax", "liked", None, None)]
    now = ln.settle_points(d, scored)
    got = {x["aspect"]: (x["status"], x["why"]) for x in now["items"]}
    assert got["comedy"] == ("said", "Our score is 44.")
    assert got["climax"] == ("missed", ln.NOT_MENTIONED)
    assert got["story"][0] == "missed" and got["interval_scene"][0] == "opposite"
    assert (now["said"], now["opposite"], now["missed"]) == (1, 1, 2)


# -- the loop ----
@pytest.fixture
def fresh(psf: sessionmaker[Session], clean: None) -> Iterator[None]:  # noqa: F811
    def wipe() -> None:
        with psf.begin() as s:
            s.execute(delete(ModelVersion).where(ModelVersion.kind == ln.KIND))

    wipe()
    yield
    wipe()


@pytest.mark.db
def test_a_new_whistle_teaches_the_next_rating_but_not_its_own(
    fresh: None,
    client: TestClient,  # noqa: F811
    film: int,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tmp_path: Path,
) -> None:
    def rated() -> dict[str, Any]:
        r = client.get(f"/api/movies/{film}/outlook", params={"persona": "tamil"})
        return dict(r.json()["persona_rating"])

    lens = pr.Lens(psf, today=date(2026, 12, 25))
    assert wl.learn(lens)["status"] == "waiting"
    before = rated()
    assert before["rating"]["learned"] == 0

    wh.sync(psf, feed(tmp_path, entry("thee-pidi", 72)))
    assert wl.learn(lens)["status"] == "learned"
    assert wl.learn(lens)["status"] == "unchanged"
    assert rated()["rating"] == before["rating"]  # its own Whistle taught it nothing
    d = client.get("/api/whistle").json()["watched_learning"]
    assert d["films"] == 1 and d["kind"] == "none"

    # two other films we rated too low
    with psf.begin() as s:
        v = ln.newest(s)
        assert v is not None
        own = v.weights["lessons"][0]
        assert (own["whistle"], own["movie_id"]) == (7.2, film)
        others = [ln.to_json(lesson(900 + i, 1.5)) for i in range(2)]
        v.weights = {**v.weights, "kind": "level", "lessons": [own, *others], "digest": ""}
    after = rated()
    x = after["rating"]
    assert x["learned"] == pytest.approx(points([lesson(900, 1.5), lesson(901, 1.5)]), abs=1e-3)
    assert x["total"] == pytest.approx(before["rating"]["total"] + x["learned"], abs=2e-3)
    assert x["base"] + x["announced"] + x["watched"] + x["learned"] == pytest.approx(
        x["total"], abs=0.01
    )
    term = next(t for t in after["breakdown"] if t["id"] == "learned")
    assert term["points"] == pytest.approx(x["learned"]) and term["parts"][0]["why"]
    assert after["model"]["learned"]["films"] == 2
    f = client.get("/api/whistle").json()["watched"]["films"][0]
    assert f["plain"] == pytest.approx(before["rating"]["total"], abs=0.01)

    # learning again starts from the rating without learning, so it never feeds on itself
    assert wl.learn(lens)["status"] == "learned"
    with psf() as s:
        now = ln.newest(s)
        assert now is not None and now.weights["lessons"][0]["plain"] == own["plain"]
        q = select(ModelVersion).where(ModelVersion.kind == ln.KIND)
        assert sorted(v.status for v in s.scalars(q)) == ["active", "retired"]


@pytest.mark.db
def test_a_film_left_out_teaches_nothing_and_keeps_its_comparison(
    fresh: None,
    film: int,  # noqa: F811
    psf: sessionmaker[Session],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lens = pr.Lens(psf, today=date(2026, 12, 25))
    wh.sync(psf, feed(tmp_path, entry("thee-pidi", 72)))
    cfg = CFG.model_copy(update={"leave_out": {990_001: "a part of the film"}})
    monkeypatch.setattr(wl, "load_learning", lambda: cfg)
    with psf.begin() as s:
        s.execute(update(Movie).where(Movie.id == film).values(tmdb_id=990_001))
    try:
        assert wl.learn(lens)["status"] == "learned"
        assert wl.learn(lens)["status"] == "unchanged"
    finally:  # other tests share this film
        with psf.begin() as s:
            s.execute(update(Movie).where(Movie.id == film).values(tmdb_id=None))
    with psf() as s:
        v = ln.newest(s)
        assert v is not None and v.n_samples == 0 and "Left out:" in v.report["why"]
        assert ln.lessons_of(v) == []
        assert [g.movie_id for g in ln.left_out_of(v)] == [film]
