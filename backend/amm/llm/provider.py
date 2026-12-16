"""A minimal LLM provider interface (P07; P13 extends it with images, rate limits and budgets).

`complete_json(system, user, schema)` → a dict that matches the JSON schema, with usage.
Providers:

- `claude`: Anthropic SDK, structured output (`output_config.format`), the system prompt cached,
  server-side refusal fallback. Needs `ANTHROPIC_API_KEY` (or an `ant auth login` profile).
- `ollama`: a local model through Ollama's chat API with a JSON-schema `format`.
- `fixture`: replays recorded responses from a directory, keyed by the request hash. Tests use
  it: they never call a live API.

`call_json` adds a content-hash cache on disk (per movie) and an `llm_calls` row per call.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import yaml

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from amm.core.config import Settings

MODELS_FILE = Path(__file__).with_name("models.yaml")


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    pass


@dataclass
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    cached: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int
    ) -> LLMResult: ...


@lru_cache(maxsize=1)
def model_table() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(MODELS_FILE.read_text("utf-8"))
    return data


def price(model: str, inp: int, out: int, cache_read: int) -> float:
    p = model_table()["pricing"].get(model)
    if not p:
        return 0.0
    return (
        float(inp * p["input"] + out * p["output"] + cache_read * p.get("cache_read", p["input"]))
        / 1e6
    )


def request_hash(provider: str, model: str, system: str, user: str, schema: dict[str, Any]) -> str:
    blob = json.dumps(
        {"p": provider, "m": model, "s": system, "u": user, "schema": schema},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


# --------------------------------------------------------------------------------------------
# Claude
# --------------------------------------------------------------------------------------------
class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str, api_key: str | None, effort: str = "low") -> None:
        try:
            import anthropic
        except ImportError as exc:
            raise LLMUnavailable("anthropic SDK not installed") from exc
        self.model = model
        self.effort = effort
        self._anthropic = anthropic
        # api_key None → the SDK resolves ANTHROPIC_API_KEY / an `ant auth login` profile
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int
    ) -> LLMResult:
        a = self._anthropic
        t0 = time.monotonic()
        try:
            params: dict[str, Any] = dict(
                model=self.model,
                max_tokens=max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
            )
            resp = self._client.beta.messages.create(**params)
        except a.AuthenticationError as exc:
            raise LLMUnavailable(
                f"Claude authentication failed ({exc.message}): ANTHROPIC_API_KEY is invalid or "
                "expired. Create a new key at platform.claude.com/keys/api-keys and update .env"
            ) from exc
        except a.APIStatusError as exc:
            if "credit balance" in str(exc.message).lower():
                raise LLMUnavailable(
                    f"Claude API: {exc.message}. Add credits at platform.claude.com (Billing)"
                ) from exc
            raise LLMError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except a.APIConnectionError as exc:
            raise LLMError(f"Claude connection error: {exc}") from exc
        if resp.stop_reason == "refusal":
            raise LLMError("Claude declined the request")
        if resp.stop_reason == "max_tokens":
            raise LLMError("Claude hit max_tokens; batch is too large")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        u = resp.usage
        cache_read = int(getattr(u, "cache_read_input_tokens", 0) or 0)
        return LLMResult(
            data=json.loads(text),
            provider=self.name,
            model=str(resp.model),
            input_tokens=int(u.input_tokens),
            output_tokens=int(u.output_tokens),
            cache_read_tokens=cache_read,
            cost_usd=price(self.model, int(u.input_tokens), int(u.output_tokens), cache_read),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )


# --------------------------------------------------------------------------------------------
# Ollama
# --------------------------------------------------------------------------------------------
class OllamaProvider:
    name = "ollama"

    def __init__(self, model: str, base_url: str, timeout_s: float = 300.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int
    ) -> LLMResult:
        import urllib.error
        import urllib.request

        body = json.dumps(
            {
                "model": self.model,
                "stream": False,
                "format": schema,
                "options": {"temperature": 0, "num_predict": max_tokens},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.base_url}/api/chat", body, {"Content-Type": "application/json"}
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                out = json.loads(r.read())
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMUnavailable(f"Ollama at {self.base_url} unreachable: {exc}") from exc
        try:
            data = json.loads(out["message"]["content"])
        except (KeyError, json.JSONDecodeError) as exc:
            raise LLMError(f"Ollama returned invalid JSON: {exc}") from exc
        return LLMResult(
            data=data,
            provider=self.name,
            model=self.model,
            input_tokens=int(out.get("prompt_eval_count") or 0),
            output_tokens=int(out.get("eval_count") or 0),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )


# --------------------------------------------------------------------------------------------
# Recorded fixtures (tests)
# --------------------------------------------------------------------------------------------
class FixtureProvider:
    """Replays `<dir>/<request hash>.json` ({"data": …}). A miss raises, naming the hash and
    the user prompt, so a new fixture can be recorded deliberately."""

    name = "fixture"

    def __init__(self, directory: Path, model: str = "fixture") -> None:
        self.directory = directory
        self.model = model

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int
    ) -> LLMResult:
        h = request_hash(self.name, self.model, system, user, schema)
        f = self.directory / f"{h}.json"
        if not f.is_file():
            raise LLMError(f"no recorded fixture {f.name} for prompt:\n{user[:500]}")
        return LLMResult(
            data=json.loads(f.read_text("utf-8"))["data"], provider=self.name, model=self.model
        )


def get_provider(
    name: str, settings: Settings, *, model: str | None = None, fixtures: Path | None = None
) -> LLMProvider:
    table = model_table()["defaults"]
    if name == "claude":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        return ClaudeProvider(model or table["claude"], key)
    if name == "ollama":
        return OllamaProvider(model or table["ollama"], settings.ollama_base_url)
    if name == "fixture":
        if fixtures is None:
            raise LLMUnavailable("fixture provider needs a directory")
        return FixtureProvider(fixtures)
    raise LLMUnavailable(f"unknown LLM provider {name!r}")


def call_json(
    provider: LLMProvider,
    system: str,
    user: str,
    schema: dict[str, Any],
    *,
    max_tokens: int,
    cache_dir: Path | None,
    purpose: str,
    movie_id: int | None,
    sessions: sessionmaker[Session] | None,
) -> LLMResult:
    """A cached call: a hit reads `<cache_dir>/<hash>.json`; every call (hit or not) is logged
    in `llm_calls` (cached hits cost 0)."""
    h = request_hash(provider.name, provider.model, system, user, schema)
    f = cache_dir / f"{h}.json" if cache_dir else None
    res: LLMResult | None = None
    if f and f.is_file():
        try:
            res = LLMResult(
                data=json.loads(f.read_text("utf-8"))["data"],
                provider=provider.name,
                model=provider.model,
                cached=True,
            )
        except (OSError, json.JSONDecodeError, KeyError):
            res = None
    err: str | None = None
    if res is None:
        try:
            res = provider.complete_json(system, user, schema, max_tokens=max_tokens)
        except LLMError as exc:
            err = str(exc)
            _log_call(sessions, movie_id, provider, purpose, h, None, err)
            raise
        if f:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"data": res.data}, ensure_ascii=False))
            tmp.replace(f)
    _log_call(sessions, movie_id, provider, purpose, h, res, None)
    return res


def _log_call(
    sessions: sessionmaker[Session] | None,
    movie_id: int | None,
    provider: LLMProvider,
    purpose: str,
    h: str,
    res: LLMResult | None,
    error: str | None,
) -> None:
    if sessions is None:
        return
    from amm.db.models import LlmCall

    with sessions.begin() as s:
        s.add(
            LlmCall(
                movie_id=movie_id,
                provider=provider.name,
                model=(res.model if res else provider.model)[:64],
                purpose=purpose,
                prompt_hash=h,
                input_tokens=res.input_tokens if res else 0,
                output_tokens=res.output_tokens if res else 0,
                cache_read_tokens=res.cache_read_tokens if res else 0,
                cost_usd=res.cost_usd if res else 0.0,
                latency_ms=res.latency_ms if res else None,
                cached=bool(res and res.cached),
                error=error,
            )
        )
