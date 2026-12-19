"""P07 translation + the minimal LLM provider: no models, no network (recorded fixtures)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from amm.llm.provider import (
    ClaudeProvider,
    FixtureProvider,
    LLMError,
    LLMResult,
    UserContent,
    call_json,
    price,
    request_hash,
)
from amm.ml.asr import RawSegment, RawWord
from amm.services import translation as tl

FIXTURES = Path(__file__).parent / "fixtures" / "llm"
NAMES = {"ta": "Tamil", "te": "Telugu", "en": "English"}


def _utt(i: int, s: float, e: float, lang: str | None = "ta", kind: str = "dialogue") -> tl.Utt:
    return tl.Utt(i, s, e, kind, lang, "S1", f"line {i}")


def test_group_by_scene_and_needs_translation() -> None:
    utts = [_utt(1, 1, 2), _utt(2, 9, 11), _utt(3, 12, 13, "en")]
    groups = tl.group_by_scene(utts, [(0, 10), (10, 20)])
    assert [[u.id for u in g] for g in groups] == [[1], [2, 3]]  # 2's midpoint is in scene 2
    assert tl.needs_translation(utts[0]) and not tl.needs_translation(utts[2])
    assert tl.group_by_scene(utts, []) == [utts]


def test_plan_windows_respects_length_kind_and_language() -> None:
    utts = [_utt(1, 0, 10), _utt(2, 11, 21), _utt(3, 22, 30), _utt(4, 31, 33, "en"),
            _utt(5, 34, 36, kind="lyrics")]  # fmt: skip
    ws = tl.plan_windows(utts, max_s=28.0, gap_s=0.8, pad_s=0.2)
    assert [[u.id for u in w.utts] for w in ws] == [[1, 2], [3], [5]]  # English skipped
    w = ws[0]
    assert w.offsets[0] == pytest.approx((0.0, 10.4))
    assert w.offsets[1][0] == pytest.approx(10.4 + 0.8)
    audio = tl.window_audio(
        w, lambda u, a, b: np.ones(round((b - a) * 100), np.float32), 0.8, 0.2, 100
    )
    assert len(audio) == round(w.offsets[-1][1] * 100)


def test_map_words_by_midpoint() -> None:
    w = tl.Window([_utt(1, 0, 2), _utt(2, 5, 7)], [(0.0, 2.4), (3.2, 5.6)], "ta")
    seg = RawSegment(0.0, 5.6, "Hello friend. Where to?", -0.2, 0.01, 1.1, 0.0,
                     [RawWord(0.1, 0.8, " Hello", 0.9), RawWord(0.9, 2.0, " friend.", 0.9),
                      RawWord(3.4, 4.0, " Where", 0.9),
                      RawWord(4.0, 4.6, " to?", 0.9)])  # fmt: skip
    assert tl.map_words(w, [seg], gap_s=0.8) == {0: ["Hello", "friend."], 1: ["Where", "to?"]}


def test_clean_en_drops_whisper_boilerplate() -> None:
    assert tl._clean_en(["Hello", ",", "friend", "."]) == "Hello, friend."
    assert tl._clean_en(["Thank", "you", "for", "watching!"]) is None
    assert tl._clean_en([]) is None


def test_llm_translate_with_recorded_fixture(tmp_path: Path) -> None:
    u1 = tl.Utt(1, 10.0, 12.0, "dialogue", "ta", "S1", "வணக்கம் நண்பா", "vaṇakkam naṇpā")
    u2 = tl.Utt(2, 12.5, 14.0, "dialogue", "ta", "S2", "எங்கே போறீங்க?", "eṅkē pōṟīṅka?")
    u3 = tl.Utt(3, 15.0, 16.0, "dialogue", "en", "S1", "Okay.")
    out = tl.llm_translate(
        FixtureProvider(FIXTURES),
        [[u1, u2, u3]],
        language_names=NAMES,
        context_lines=6,
        max_lines=60,
        cache_dir=tmp_path,
        movie_id=None,
        sessions=None,
    )
    assert out[1].en == "Hello, friend." and out[2].en == "Where are you going?"
    assert 3 not in out  # English needs no translation
    assert out[1].info["source"] == "llm" and out[1].info["scene_group"] == 0
    assert len(list(tmp_path.glob("*.json"))) == 1  # cached for the rerun


def test_call_json_cache_hit_skips_the_provider(tmp_path: Path) -> None:
    class Counting:
        name, model = "counting", "m"
        calls = 0

        def complete_json(self, system: str, user: UserContent, schema: dict[str, Any], *,
                          max_tokens: int, effort: str | None = None) -> LLMResult:  # fmt: skip
            Counting.calls += 1
            return LLMResult(data={"ok": 1}, provider=self.name, model=self.model)

    p = Counting()
    kw: dict[str, Any] = dict(max_tokens=10, cache_dir=tmp_path, purpose="t", movie_id=None,
                              sessions=None)  # fmt: skip
    a = call_json(p, "s", "u", {}, **kw)
    b = call_json(p, "s", "u", {}, **kw)
    assert Counting.calls == 1 and not a.cached and b.cached and b.data == {"ok": 1}
    assert request_hash("x", "m", "s", "u", {}) != request_hash("x", "m", "s", "u2", {})


def test_fixture_provider_miss_is_loud(tmp_path: Path) -> None:
    with pytest.raises(LLMError, match="no recorded fixture"):
        FixtureProvider(tmp_path).complete_json("s", "u", {}, max_tokens=1)


def test_claude_provider_request_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """No network: a fake client checks the request (structured output, cached system prompt,
    server-side fallback) and the response handling."""
    sent: dict[str, Any] = {}

    def create(**params: Any) -> Any:
        sent.update(params)
        return SimpleNamespace(
            stop_reason="end_turn",
            model="claude-sonnet-5-5",
            content=[
                SimpleNamespace(type="thinking"),
                SimpleNamespace(type="text", text=json.dumps({"lines": []})),
            ],
            usage=SimpleNamespace(
                input_tokens=1000, output_tokens=100, cache_read_input_tokens=800
            ),
        )

    p = ClaudeProvider("claude-sonnet-5-5", "test-key")
    p._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))  # type: ignore[assignment]
    res = p.complete_json("sys", "user", tl.SCHEMA, max_tokens=500)
    assert sent["output_config"]["format"] == {"type": "json_schema", "schema": tl.SCHEMA}
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["fallbacks"] == "default" and sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert res.data == {"lines": []} and res.cache_read_tokens == 800
    assert res.cost_usd == pytest.approx(price("claude-sonnet-5-5", 1000, 100, 800))
    assert res.cost_usd > 0

    def refuse(**params: Any) -> Any:
        return SimpleNamespace(stop_reason="refusal", content=[], usage=None, model="m")

    p._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=refuse)))  # type: ignore[assignment]
    with pytest.raises(LLMError, match="declined"):
        p.complete_json("sys", "user", tl.SCHEMA, max_tokens=500)


def test_whisper_translate_repeats_are_dropped() -> None:
    from types import SimpleNamespace as NS

    segs = [
        NS(text="I need my life and my wife's life."),
        NS(text="I need my life and my wife's life."),
        NS(text="my wife's life"),
        NS(text="Don't ask me anything more."),
    ]
    assert [s.text for s in tl.drop_repeated_segments(segs)] == [
        "I need my life and my wife's life.",
        "Don't ask me anything more.",
    ]
    assert tl._clean_en(["I", "think", "he", "is", "scared.", "I", "think", "he", "is",
                         "scared."]) == "I think he is scared."  # fmt: skip
    assert tl._clean_en(["Go.", "Go", "now."]) == "Go. Go now."
