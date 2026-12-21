"""Ollama provider: context sizing and error mapping (no live server: urlopen is stubbed)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from typing import Any

import pytest

from amm.llm.provider import LLMError, LLMUnavailable, OllamaProvider


def test_context_holds_prompt_plus_output_budget() -> None:
    p = OllamaProvider("m", "http://x", max_ctx=32768)
    ctx, predict = p.context_size(text_chars=13185, images=4, max_tokens=16000)
    assert ctx == 24576  # the scene-understanding request that overflowed the 4096 default
    assert predict == 16000
    small, _ = p.context_size(text_chars=300, images=0, max_tokens=200)
    assert small == 8192  # never below the floor


def test_capped_context_shrinks_the_output_budget() -> None:
    p = OllamaProvider("m", "http://x", max_ctx=8192)
    ctx, predict = p.context_size(text_chars=15000, images=0, max_tokens=16000)
    assert ctx == 8192
    assert predict == 8192 - 5000


def _stub(monkeypatch: pytest.MonkeyPatch, fn: Any) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    def urlopen(req: urllib.request.Request, timeout: float | None = None) -> Any:
        sent.append(json.loads(req.data or b"{}"))  # type: ignore[arg-type]
        return fn(req)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return sent


def test_request_carries_num_ctx(monkeypatch: pytest.MonkeyPatch) -> None:
    class Resp(io.BytesIO):
        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *a: object) -> None:
            return None

    body = {"message": {"content": '{"a": 1}'}, "prompt_eval_count": 10, "eval_count": 3}
    sent = _stub(monkeypatch, lambda req: Resp(json.dumps(body).encode()))
    out = OllamaProvider("m", "http://x").complete_json("sys", "hi", {}, max_tokens=500)
    assert out.data == {"a": 1}
    assert sent[0]["options"]["num_ctx"] == 8192
    assert sent[0]["options"]["num_predict"] == 500


def test_http_refusal_is_an_error_with_the_reason_not_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(req: urllib.request.Request) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            400,
            "Bad Request",
            Message(),
            io.BytesIO(b'{"error":"Failed to tokenize"}'),
        )

    _stub(monkeypatch, refuse)
    with pytest.raises(LLMError, match="Failed to tokenize") as info:
        OllamaProvider("m", "http://x").complete_json("s", "u", {}, max_tokens=10)
    assert not isinstance(info.value, LLMUnavailable)


def test_connection_failure_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("connection refused")

    _stub(monkeypatch, down)
    with pytest.raises(LLMUnavailable):
        OllamaProvider("m", "http://x").complete_json("s", "u", {}, max_tokens=10)
