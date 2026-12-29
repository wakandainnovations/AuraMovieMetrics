"""The film judgement: what the model is shown, how its answer becomes scores, and the stage on a
synthetic film. The provider is a fake: no LLM is called."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Movie
from amm.llm.provider import LLMResult
from amm.pipeline.stage import StageError
from amm.services import film_judgement as fj
from amm.stages import _llm
from amm.taxonomy.judgement import load_judgement
from amm.taxonomy.scorecard import load_scorecard
from tests.test_story_pipeline import _ctx, _run, make_film


def answer(score: float = 6.0, drop: str | None = None) -> dict[str, Any]:
    ids = [f"{a}.{c}" for a, x in load_judgement().aspects.items() for c in x.criteria]
    return {
        "scores": [
            {"id": i, "reason": f"because of {i}", "scenes": [1, 2, 999], "score": score}
            for i in ids
            if i != drop
        ]
    }


class FakeProvider:
    name = "fake"
    model = "fake-1"

    def __init__(self, data: dict[str, Any]) -> None:
        self.data, self.calls = data, []  # type: ignore[var-annotated]

    def complete_json(self, system: str, user: Any, schema: Any, **_: Any) -> LLMResult:
        self.calls.append((system, user))
        return LLMResult(
            data=self.data, provider=self.name, model=self.model, input_tokens=1, output_tokens=1,
            cost_usd=0.0,
        )  # fmt: skip


def test_every_judged_aspect_is_in_the_rating() -> None:
    assert set(load_judgement().aspects) <= set(load_scorecard().rating.weights)


def test_an_aspect_is_the_mean_of_its_criteria_and_every_criterion_is_needed() -> None:
    tx = load_judgement()
    data = answer(5.0)
    data["scores"][0]["score"] = 9.0  # story.premise, one of four
    got = fj.aspects(fj.Judgement.model_validate(data), 10, tx)
    assert got["story"]["value"] == 60.0 and got["emotion"]["value"] == 50.0
    assert got["story"]["criteria"][0]["scenes"] == [1, 2]  # no scene 999
    with pytest.raises(ValidationError, match=r"story\.payoff"):
        fj.Judgement.model_validate(answer(drop="story.payoff"))
    wild = fj.CriterionScore(id="x", reason="", scenes=[], score=14)
    assert wild.score == 10.0


@pytest.mark.db
def test_the_stage_judges_without_the_title_and_stores_the_result(
    sf: sessionmaker[Session], pipe_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    mid = make_film(sf, pipe_settings)
    fake = FakeProvider(answer(6.5))
    monkeypatch.setattr(_llm, "make_provider", lambda cfg, purpose: fake)
    out = _run("film_judgement", _ctx(sf, pipe_settings, mid, "film_judgement"))
    assert out["metrics"]["story"] == 65.0
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None
        assert m.story["judgement"]["aspects"]["direction"]["value"] == 65.0
        title = m.title
    system, user = fake.calls[0]
    assert title and title not in str(user) and title not in system
    assert "story.premise" in system

    # an answer with a hole fails the stage; without a model the old judgement is dropped
    fake.data = answer(drop="emotion.care")
    ctx = _ctx(sf, pipe_settings, mid, "film_judgement")
    for f in ctx.path("llm/film_judgement").glob("*.json"):
        f.unlink()  # else the first answer is used again
    with pytest.raises(StageError, match=r"emotion\.care"):
        _run("film_judgement", ctx)
    assert not list(ctx.path("llm/film_judgement").glob("*.json"))
    off = _run("film_judgement", _ctx(sf, pipe_settings, mid, "film_judgement", provider="none"))
    assert off["available"] is False
    with sf() as s:
        m = s.get(Movie, mid)
        assert m is not None and "judgement" not in (m.story or {})


def test_the_title_is_masked_however_it_is_written() -> None:
    text = "Kaala Samudram! KaalaSamudram, kaala-samudram. The samudram stays; Om stays."
    got = fj._mask(text, ["KaalaSamudram", "Om: Part Two"])
    assert got.lower().count("kaala") == 0 and got.count("[the title]") == 3
    assert "The samudram stays; Om stays." in got
