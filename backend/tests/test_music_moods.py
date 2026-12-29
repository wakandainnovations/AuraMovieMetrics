"""How the background score's mood is compared with what the audience feels."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from amm.services.scene_scores import bgm_fit
from amm.taxonomy.loader import load_emotions
from amm.taxonomy.music_moods import MusicMoods, load_music_moods


def fit(music: dict[str, float], audience: dict[str, float]) -> Any:
    src = {"music": {"families": music, "share": 0.5, "detail": {"coverage": 1.0}}}
    ctx: Any = SimpleNamespace(expressed={"sources": src}, audience={"families": audience})
    return bgm_fit(ctx)["value"]


def test_related_moods_fit_better_than_unrelated_ones() -> None:
    same = fit({"tension": 1.0}, {"tension": 1.0})
    near = fit({"heroism": 1.0}, {"tension": 1.0})
    off = fit({"joy": 1.0}, {"sadness": 1.0})
    assert same == pytest.approx(100) and off < 10 and 50 < near < 70


def test_feelings_music_has_no_mood_for_are_left_out() -> None:
    assert fit({"joy": 1.0}, {"joy": 0.4, "boredom": 0.4, "surprise": 0.2}) == pytest.approx(100)
    assert fit({"joy": 1.0}, {"boredom": 1.0}) is None


def test_the_moods_are_known_and_the_matrix_is_a_similarity() -> None:
    tax = load_music_moods()
    known = {f.id for f in load_emotions().families}
    names = {x for a, b, _ in tax.related for x in (a, b)}
    assert names | set(tax.not_in_music) <= known | {"neutral"}
    m = tax.matrix(sorted(names))
    assert np.allclose(m, m.T) and np.linalg.eigvalsh(m).min() > -1e-9
    with pytest.raises(ValidationError, match="twice"):
        MusicMoods(version="1", not_in_music=[],
                   related=[("joy", "love", 0.5), ("love", "joy", 0.4)])  # fmt: skip
