"""The film judgement: what the model is shown, how its answer becomes scores, and the stage on a
synthetic film. The provider is a fake: no LLM is called."""

from __future__ import annotations

from dataclasses import fields
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import Settings
from amm.db.models import Movie
from amm.llm.provider import ImagePart, LLMResult, TextPart
from amm.pipeline.stage import StageError
from amm.services import film_judgement as fj
from amm.services.movie_scorecard import ELEMENTS, HALVES, JUDGED
from amm.services.story_evidence import FilmEvidence
from amm.stages import _llm
from amm.taxonomy.judgement import load_judgement
from amm.taxonomy.scorecard import load_scorecard
from tests.test_story_pipeline import _ctx, _run, make_film


def answer(
    score: float = 6.0, drop: str | None = None, frames: bool | None = None
) -> dict[str, Any]:
    tx = load_judgement() if frames is None else load_judgement().part(frames)
    ids = [f"{a}.{c}" for a, x in tx.aspects.items() for c in x.criteria]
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


def test_every_judged_aspect_is_in_the_rating_or_shown_beside_it() -> None:
    judged = set(load_judgement().aspects)
    assert judged == {*JUDGED, *ELEMENTS, *HALVES}
    assert set(JUDGED) <= set(load_scorecard().rating.weights)
    assert not {*ELEMENTS, *HALVES} & set(load_scorecard().rating.weights)


def test_a_film_is_scored_only_on_what_it_has() -> None:
    tx = load_judgement()

    def scene(kind: str, conf: float, sec: float) -> SimpleNamespace:
        return SimpleNamespace(
            start_s=0.0, end_s=sec, scene_types=[{"type": kind, "confidence": conf}]
        )

    def missing(scenes: list[Any], roles: list[str]) -> set[str]:
        ev = SimpleNamespace(scenes=scenes)
        story = {"roles": [{"role": r} for r in roles]}
        return set(fj.not_judged(ev, story, tx))  # type: ignore[arg-type]

    assert missing([], ["hero"]) == {"action", "comedy", "villain"}
    # an unsure label and a short scuffle are no action film
    assert "action" in missing([scene("fight", 0.3, 900)], [])
    assert "action" in missing([scene("fight", 0.9, 60)], [])
    full = [scene("chase", 0.5, 100), scene("fight", 0.9, 100), scene("comedy_track", 0.9, 200)]
    assert missing(full, ["hero", "secondary_villain"]) == set()
    assert "action" not in tx.without(["action"]).aspects


def test_the_judge_reads_the_whole_dialogue_without_the_songs() -> None:
    said = [
        {"kind": "dialogue", "en": "I know the house.", "text": "", "who": "Mani"},
        {"kind": "dialogue", "en": "I'll show you.", "text": "", "who": "Mani"},
        {"kind": "lyrics", "en": "la la", "text": "", "who": "song"},
        {"kind": "dialogue", "en": None, "text": "Vaa.", "who": "Surya"},
    ]
    ev = SimpleNamespace(
        scenes=[SimpleNamespace(start_s=0.0, end_s=10.0), SimpleNamespace(start_s=10, end_s=20)],
        lines_in=lambda a, b: said if a == 0 else [],
        speaker=lambda u: u["who"],
    )
    got = fj.dialogue(ev)  # type: ignore[arg-type]
    assert got == "S1\nMani: I know the house. / I'll show you. / Surya: Vaa."


def test_an_aspect_is_the_mean_of_its_criteria_and_every_criterion_is_needed() -> None:
    tx = load_judgement()
    data = answer(5.0)
    data["scores"][0]["score"] = 9.0  # story.premise, one of four
    model = fj.answer_model(tx)
    got = fj.aspects(model.model_validate(data), 10, tx)
    assert got["story"]["value"] == 60.0 and got["emotion"]["value"] == 50.0
    assert got["story"]["criteria"][0]["scenes"] == [1, 2]  # no scene 999
    with pytest.raises(ValidationError, match=r"story\.payoff"):
        model.model_validate(answer(drop="story.payoff"))
    # each call answers for its own aspects only
    assert set(tx.part(True).aspects) == {"direction", "visuals", "action"}
    fj.answer_model(tx.part(True)).model_validate(answer(frames=True))
    assert set(tx.part(False, half=True).aspects) == {"first_half", "second_half"}
    assert not {"first_half", "second_half"} & set(tx.part(False).aspects)
    wild = fj.CriterionScore(id="x", reason="", scenes=[], score=14)
    assert wild.score == 10.0


def test_the_judge_of_the_halves_is_told_where_the_break_is() -> None:
    scenes = [SimpleNamespace(start_s=i * 100.0, end_s=(i + 1) * 100.0) for i in range(5)]
    ev: Any = SimpleNamespace(scenes=scenes)
    got = fj.with_break("RECORD", ev, 210.0, "interval")
    assert got is not None and "S1-S2" in got and "S3-S5" in got and got.endswith("RECORD")
    assert "no interval was found" in str(fj.with_break("", ev, 250.0, "midpoint"))
    assert fj.with_break("", ev, 10.0, "interval") is None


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
    assert "story.premise" in system and "direction.vision" not in system
    system, user = fake.calls[1]  # the direction, with pictures
    assert "direction.vision" in system and "story.premise" not in system
    texts = [p.text for p in user if isinstance(p, TextPart)]
    assert title not in " ".join(texts) and "THE RECORD" in texts[-1]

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


def _film(tmp_path: Path, n_scenes: int = 30) -> FilmEvidence:
    """Scenes of 60 s with five shots each; black bars above and below every frame, and a white
    mark in the lower one in some."""
    shots = []
    for i in range(n_scenes * 5):
        im = np.zeros((90, 160, 3), np.uint8)
        im[15:75] = 60 + i % 100
        if i % 7 == 0:
            im[80:88] = 255
        name = f"k{i}.jpg"
        Image.fromarray(im).save(tmp_path / name)
        kf = [{"kind": "mid", "jpg": name, "t": i * 12.0 + 6}]
        shots.append({"idx": i, "start_s": i * 12.0, "end_s": i * 12.0 + 12, "keyframes": kf})
    scenes = [
        SimpleNamespace(start_s=i * 60.0, end_s=i * 60.0 + 60, region="titles" if i == 0 else None)
        for i in range(n_scenes)
    ]
    kw: dict[str, Any] = {f.name: [] for f in fields(FilmEvidence)}
    kw |= {"duration": n_scenes * 60.0, "movie_dir": tmp_path, "scenes": scenes, "shots": shots,
           "letterbox": (0.0, 1.0)}  # fmt: skip
    return FilmEvidence(**kw)


def _seg(kind: str, a: int, b: int) -> dict[str, Any]:
    return {"kind": kind, "start_scene": a, "end_scene": b,
            "start_s": a * 60.0, "end_s": (b + 1) * 60.0}  # fmt: skip


def test_the_sheets_show_the_key_scenes_and_fill_the_gaps(tmp_path: Path) -> None:
    ev = _film(tmp_path)
    story = {"key_segments": [_seg("climax", 27, 29), _seg("song", 5, 5), _seg("song", 8, 10),
                              _seg("interval_block", 14, 15)]}  # fmt: skip
    got = fj.pick_sheets(ev, story, 8, 1)
    labels = [s.label for s in got]
    assert len(got) == 8 and [s.start_s for s in got] == sorted(s.start_s for s in got)
    assert labels.count("song") == 1 and {"climax", "interval block", "opening"} <= set(labels)
    assert next(s for s in got if s.label == "song").scenes == (8, 10)  # the longest
    assert got[0].scenes == (1, 1)  # not the titles
    assert max(b.start_s - a.end_s for a, b in pairwise(got)) <= 420  # no long stretch unseen


def test_frames_are_cropped_to_the_picture(tmp_path: Path) -> None:
    ev = _film(tmp_path)
    top, bottom = fj.picture_area(ev, 160)
    assert (top, bottom) == pytest.approx((15 / 90, 75 / 90), abs=0.03)
    img = fj.sheet_image(ev, fj.Sheet("x", (1, 2), 60.0, 180.0), 9, 160, (top, bottom))
    assert img is not None and img.width == 3 * 152 and img.height == pytest.approx(180, abs=9)
    with Image.open(img.path) as im:
        assert np.asarray(im).max() < 200  # what a player writes in the bar is gone
    parts = fj.with_sheets("RECORD TEXT", ev, [fj.Sheet("climax", (1, 2), 60.0, 180.0)], 9, 160)
    assert sum(isinstance(p, ImagePart) for p in parts) == 1
    assert "S2-S3" in str(parts[1]) and "RECORD TEXT" in str(parts[-1])
