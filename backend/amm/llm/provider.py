"""LLM provider interface (P07 minimal version, extended in P13).

`complete_json(system, user, schema, *, max_tokens, effort)` -> a dict matching the JSON schema,
with usage. `user` is a string or a list of parts (`TextPart`, `ImagePart`), so a request can
interleave labelled keyframes with text. Providers:

- `claude`: Anthropic SDK, structured output (`output_config.format`), the system prompt cached
  (`cache_control` on the system block: the shared taxonomy and instructions are a stable prefix),
  server-side refusal fallback, streaming when `max_tokens` is large. Needs `ANTHROPIC_API_KEY`
  (or an `ant auth login` profile). The SDK retries 429/5xx/connection errors itself.
- `ollama`: a local model through Ollama's chat API with a JSON-schema `format` (images are sent
  as base64 for vision models).
- `fixture`: replays recorded responses from a directory, keyed by the request hash. Tests use
  it: they never call a live API.

`call_json` adds, around any provider: a content-hash cache on disk (per movie), Pydantic
validation with one corrective retry, client-side rate limiting, the per-movie budget gate, and
an `llm_calls` row per call (tokens, cost, latency, images, cache hits).
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import yaml

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlalchemy.orm import Session, sessionmaker

    from amm.core.config import Settings
    from amm.llm.budget import Budget

MODELS_FILE = Path(__file__).with_name("models.yaml")


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    pass


@dataclass(frozen=True)
class TextPart:
    text: str


@dataclass(frozen=True)
class ImagePart:
    """An image file (JPEG/PNG/WebP). `width`/`height` are used for the token estimate."""

    path: Path
    media_type: str = "image/jpeg"
    width: int = 0
    height: int = 0

    def digest(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def b64(self) -> str:
        return base64.standard_b64encode(self.path.read_bytes()).decode("ascii")


Part = TextPart | ImagePart
UserContent = str | Sequence[Part]


@dataclass
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    cached: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_json(
        self,
        system: str,
        user: UserContent,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult: ...


@lru_cache(maxsize=1)
def model_table() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(MODELS_FILE.read_text("utf-8"))
    return data


def purpose_config(purpose: str) -> dict[str, Any]:
    p: dict[str, Any] = model_table().get("purposes", {}).get(purpose, {})
    return p


def model_for(purpose: str, provider: str) -> str | None:
    m = purpose_config(purpose).get("model", {})
    return m.get(provider) if isinstance(m, dict) else None


def price(model: str, inp: int, out: int, cache_read: int, cache_write: int = 0) -> float:
    """`inp` = uncached input tokens (the API's `input_tokens` excludes cache reads/writes)."""
    p = model_table()["pricing"].get(model)
    if not p:
        return 0.0
    return (
        float(
            inp * p["input"]
            + out * p["output"]
            + cache_read * p.get("cache_read", p["input"])
            + cache_write * p.get("cache_write", p["input"] * 1.25)
        )
        / 1e6
    )


def _user_key(user: UserContent) -> Any:
    if isinstance(user, str):
        return user
    return [
        {"t": p.text} if isinstance(p, TextPart) else {"img": p.digest(), "mt": p.media_type}
        for p in user
    ]


def request_hash(
    provider: str, model: str, system: str, user: UserContent, schema: dict[str, Any]
) -> str:
    blob = json.dumps(
        {"p": provider, "m": model, "s": system, "u": _user_key(user), "schema": schema},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def user_text(user: UserContent) -> str:
    """The text of a request (images left out): for logs and fixture-miss messages."""
    if isinstance(user, str):
        return user
    return "\n".join(p.text if isinstance(p, TextPart) else f"[image {p.path.name}]" for p in user)


def n_images(user: UserContent) -> int:
    return 0 if isinstance(user, str) else sum(isinstance(p, ImagePart) for p in user)


# --------------------------------------------------------------------------------------------
# Claude
# --------------------------------------------------------------------------------------------
STREAM_ABOVE_TOKENS = 16000  # non-streaming requests above this risk the SDK's HTTP timeout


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
        # api_key None -> the SDK resolves ANTHROPIC_API_KEY / an `ant auth login` profile
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    @staticmethod
    def content(user: UserContent) -> str | list[dict[str, Any]]:
        if isinstance(user, str):
            return user
        blocks: list[dict[str, Any]] = []
        for p in user:
            if isinstance(p, TextPart):
                blocks.append({"type": "text", "text": p.text})
            else:
                blocks.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": p.media_type, "data": p.b64()},
                    }
                )
        return blocks

    def complete_json(
        self,
        system: str,
        user: UserContent,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult:
        a = self._anthropic
        t0 = time.monotonic()
        params: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": self.content(user)}],
            output_config={
                "effort": effort or self.effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        )
        try:
            if max_tokens > STREAM_ABOVE_TOKENS:
                with self._client.beta.messages.stream(**params) as stream:
                    resp = stream.get_final_message()
            else:
                resp = self._client.beta.messages.create(**params)
        except a.AuthenticationError as exc:
            raise LLMUnavailable(
                f"Claude authentication failed ({exc.message}): ANTHROPIC_API_KEY is invalid or "
                "expired. Create a new key at platform.claude.com/keys/api-keys and update .env"
            ) from exc
        except a.RateLimitError as exc:
            raise LLMError(f"Claude rate limit after SDK retries: {exc.message}") from exc
        except a.APIStatusError as exc:
            if "credit balance" in str(exc.message).lower():
                raise LLMUnavailable(
                    f"Claude API: {exc.message}. Add credits at platform.claude.com (Billing)"
                ) from exc
            raise LLMError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except a.APIConnectionError as exc:
            raise LLMError(f"Claude connection error: {exc}") from exc
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            cat = getattr(details, "category", None) if details else None
            raise LLMError(f"Claude declined the request{f' ({cat})' if cat else ''}")
        if resp.stop_reason == "max_tokens":
            raise LLMError("Claude hit max_tokens; batch is too large")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        u = resp.usage
        cache_read = int(getattr(u, "cache_read_input_tokens", 0) or 0)
        cache_write = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"Claude returned invalid JSON: {exc}") from exc
        model = str(resp.model)
        return LLMResult(
            data=data,
            provider=self.name,
            model=model,
            input_tokens=int(u.input_tokens),
            output_tokens=int(u.output_tokens),
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            cost_usd=price(
                model if model in model_table()["pricing"] else self.model,
                int(u.input_tokens),
                int(u.output_tokens),
                cache_read,
                cache_write,
            ),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )


# --------------------------------------------------------------------------------------------
# Ollama
# --------------------------------------------------------------------------------------------
class OllamaProvider:
    name = "ollama"

    # Rough prompt-size estimate used to size `num_ctx`: tokens per character of text, and a
    # flat allowance per image (a resized keyframe is a few hundred tokens).
    CHARS_PER_TOKEN = 3.0
    TOKENS_PER_IMAGE = 768
    CTX_STEP = 2048

    def __init__(
        self, model: str, base_url: str, timeout_s: float = 600.0, max_ctx: int = 32768
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_ctx = max_ctx

    def context_size(self, text_chars: int, images: int, max_tokens: int) -> tuple[int, int]:
        """(num_ctx, num_predict): a window that holds the estimated prompt plus the output
        budget, rounded up and capped; when capped, the output budget shrinks to fit."""
        prompt = int(text_chars / self.CHARS_PER_TOKEN) + images * self.TOKENS_PER_IMAGE
        want = -(-(prompt + max_tokens) // self.CTX_STEP) * self.CTX_STEP
        ctx = max(self.CTX_STEP * 4, min(self.max_ctx, want))
        return ctx, max(256, min(max_tokens, ctx - prompt))

    def complete_json(
        self,
        system: str,
        user: UserContent,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult:
        import urllib.error
        import urllib.request

        msg: dict[str, Any] = {"role": "user", "content": user_text(user)}
        if not isinstance(user, str):
            imgs = [p.b64() for p in user if isinstance(p, ImagePart)]
            if imgs:
                msg["images"] = imgs
        chars = len(system) + len(msg["content"]) + len(json.dumps(schema))
        num_ctx, num_predict = self.context_size(chars, len(msg.get("images", [])), max_tokens)
        body = json.dumps(
            {
                "model": self.model,
                "stream": False,
                "format": schema,
                "options": {"temperature": 0, "num_predict": num_predict, "num_ctx": num_ctx},
                "messages": [{"role": "system", "content": system}, msg],
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.base_url}/api/chat", body, {"Content-Type": "application/json"}
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                out = json.loads(r.read())
        except urllib.error.HTTPError as exc:
            # The server answered: a refusal (bad request, unknown model), not an outage.
            detail = exc.read().decode("utf-8", "replace")[:300].strip()
            raise LLMError(
                f"Ollama ({self.model}) refused the request: HTTP {exc.code} {detail}"
            ) from exc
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
    """Replays `<dir>/<request hash>.json` ({"data": ...}). A miss raises, naming the hash and
    the user prompt, so a new fixture can be recorded deliberately."""

    name = "fixture"

    def __init__(self, directory: Path, model: str = "fixture") -> None:
        self.directory = directory
        self.model = model

    def complete_json(
        self,
        system: str,
        user: UserContent,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult:
        h = request_hash(self.name, self.model, system, user, schema)
        f = self.directory / f"{h}.json"
        if not f.is_file():
            raise LLMError(f"no recorded fixture {f.name} for prompt:\n{user_text(user)[:500]}")
        rec = json.loads(f.read_text("utf-8"))
        u = rec.get("usage") or {}
        return LLMResult(
            data=rec["data"],
            provider=self.name,
            model=self.model,
            input_tokens=int(u.get("input_tokens", 0)),
            output_tokens=int(u.get("output_tokens", 0)),
            cost_usd=float(u.get("cost_usd", 0.0)),
        )


class RecordingProvider:
    """Records fixtures: forwards to a live provider and saves each answer where a
    `FixtureProvider(directory)` will look for it (its request hash, model "fixture"). Used once,
    by hand (`AMM_LLM_RECORD=1`), to make the recorded fixtures tests replay. A request that
    already has a fixture is replayed, so re-recording only pays for what changed."""

    name = "fixture"

    def __init__(self, inner: LLMProvider, directory: Path, model: str = "fixture") -> None:
        self.inner = inner
        self.directory = directory
        self.model = model

    def complete_json(
        self,
        system: str,
        user: UserContent,
        schema: dict[str, Any],
        *,
        max_tokens: int,
        effort: str | None = None,
    ) -> LLMResult:
        h = request_hash(self.name, self.model, system, user, schema)
        if (self.directory / f"{h}.json").is_file():  # record only what is missing
            return FixtureProvider(self.directory, self.model).complete_json(
                system, user, schema, max_tokens=max_tokens, effort=effort
            )
        res = self.inner.complete_json(system, user, schema, max_tokens=max_tokens, effort=effort)
        self.directory.mkdir(parents=True, exist_ok=True)
        rec = {
            "data": res.data,
            "recorded_from": res.model,
            "usage": {
                "input_tokens": res.input_tokens,
                "output_tokens": res.output_tokens,
                "cost_usd": round(res.cost_usd, 6),
            },
        }
        (self.directory / f"{h}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
        return LLMResult(**{**res.__dict__, "provider": self.name, "model": self.model})


@lru_cache(maxsize=8)
def _ollama_has(base_url: str, model: str, _minute: int) -> bool:
    """Is a local Ollama running with this model? Asked again at most once a minute."""
    import urllib.request

    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/tags", timeout=2) as r:
            return any(m.get("name") == model for m in json.load(r).get("models", []))
    except (OSError, ValueError):
        return False


def auto_provider(settings: Settings) -> str:
    """What `provider: auto` means everywhere: AMM_LLM_PROVIDER, except that `claude` without a key
    falls back to a local Ollama that has the model, else to `none` (those parts are skipped)."""
    if settings.amm_llm_provider != "claude":
        return settings.amm_llm_provider
    if settings.anthropic_api_key:
        return "claude"
    model = model_table()["defaults"]["ollama"]
    return "ollama" if _ollama_has(settings.ollama_base_url, model, _minute()) else "none"


def _minute() -> int:
    return int(time.monotonic() // 60)


def get_provider(
    name: str,
    settings: Settings,
    *,
    model: str | None = None,
    fixtures: Path | None = None,
    purpose: str | None = None,
) -> LLMProvider:
    table = model_table()["defaults"]
    if purpose and model is None:
        model = model_for(purpose, name)
    if name == "claude":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        return ClaudeProvider(model or table["claude"], key)
    if name == "ollama":
        return OllamaProvider(
            model or table["ollama"], settings.ollama_base_url, max_ctx=settings.ollama_max_ctx
        )
    if name == "fixture":
        if fixtures is None:
            raise LLMUnavailable("fixture provider needs a directory")
        return FixtureProvider(fixtures, model=model or "fixture")
    raise LLMUnavailable(f"unknown LLM provider {name!r}")


# --------------------------------------------------------------------------------------------
# Rate limiting (client side; the SDK still retries 429s with backoff)
# --------------------------------------------------------------------------------------------
class RateLimiter:
    """Sliding 60 s window over requests and input tokens. `acquire` sleeps until both fit."""

    def __init__(
        self,
        requests_per_min: float,
        input_tokens_per_min: float,
        clock: Any = time.monotonic,
        sleep: Any = time.sleep,
    ) -> None:
        self.rpm = float(requests_per_min)
        self.tpm = float(input_tokens_per_min)
        self._events: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()
        self._clock, self._sleep = clock, sleep

    def wait_s(self, tokens: int) -> float:
        now = float(self._clock())
        while self._events and now - self._events[0][0] >= 60.0:
            self._events.popleft()
        used = sum(t for _, t in self._events)
        if len(self._events) < self.rpm and (used + tokens <= self.tpm or not self._events):
            return 0.0
        return float(max(0.01, 60.0 - (now - float(self._events[0][0]))))

    def acquire(self, tokens: int) -> float:
        waited = 0.0
        with self._lock:
            while (w := self.wait_s(tokens)) > 0:
                self._sleep(w)
                waited += w
            self._events.append((self._clock(), int(tokens)))
        return waited


_LIMITERS: dict[str, RateLimiter] = {}


def limiter_for(provider: str) -> RateLimiter | None:
    cfg = model_table().get("rate_limits", {}).get(provider)
    if not cfg:
        return None
    if provider not in _LIMITERS:
        _LIMITERS[provider] = RateLimiter(cfg["requests_per_min"], cfg["input_tokens_per_min"])
    return _LIMITERS[provider]


# --------------------------------------------------------------------------------------------
# The cached, validated, budgeted call
# --------------------------------------------------------------------------------------------
def call_json(
    provider: LLMProvider,
    system: str,
    user: UserContent,
    schema: dict[str, Any],
    *,
    max_tokens: int,
    cache_dir: Path | None,
    purpose: str,
    movie_id: int | None,
    sessions: sessionmaker[Session] | None,
    effort: str | None = None,
    model_cls: type[BaseModel] | None = None,
    budget: Budget | None = None,
    stage: str | None = None,
    validation_retries: int = 1,
) -> LLMResult:
    """A cached call: a hit reads `<cache_dir>/<hash>.json`; every call (hit or not) is logged
    in `llm_calls` (cached hits cost 0). With `model_cls`, the answer must validate: a cached
    answer that no longer validates is discarded, and a fresh one that fails is asked again once
    with the validation error appended."""
    from pydantic import ValidationError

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
            if model_cls is not None:
                model_cls.model_validate(res.data)
        except (OSError, json.JSONDecodeError, KeyError, ValidationError):
            res = None
    imgs = n_images(user)
    if res is None:
        limiter = limiter_for(provider.name)
        attempt_user: UserContent = user
        for attempt in range(validation_retries + 1):
            if budget is not None:
                budget.check(
                    system,
                    attempt_user,
                    purpose=purpose,
                    model=provider.model,
                    provider=provider.name,
                )
            if limiter is not None:
                from amm.llm.budget import estimate_input_tokens

                limiter.acquire(estimate_input_tokens(system, attempt_user))
            try:
                kw: dict[str, Any] = {"effort": effort} if effort else {}
                res = provider.complete_json(
                    system, attempt_user, schema, max_tokens=max_tokens, **kw
                )
            except LLMError as exc:
                _log_call(sessions, movie_id, provider, purpose, h, None, str(exc), stage, imgs)
                raise
            if model_cls is None:
                break
            try:
                model_cls.model_validate(res.data)
                break
            except ValidationError as exc:
                _log_call(
                    sessions,
                    movie_id,
                    provider,
                    purpose,
                    h,
                    res,
                    f"invalid answer: {str(exc)[:500]}",
                    stage,
                    imgs,
                )
                if attempt >= validation_retries:
                    raise LLMError(f"answer failed validation: {exc}") from exc
                note = (
                    "\n\nYour previous answer did not validate against the schema:\n"
                    f"{str(exc)[:1500]}\nAnswer again, fixing these fields."
                )
                attempt_user = user + note if isinstance(user, str) else [*user, TextPart(note)]
        assert res is not None
        if f:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"data": res.data}, ensure_ascii=False))
            tmp.replace(f)
    _log_call(sessions, movie_id, provider, purpose, h, res, None, stage, imgs)
    return res


def _log_call(
    sessions: sessionmaker[Session] | None,
    movie_id: int | None,
    provider: LLMProvider,
    purpose: str,
    h: str,
    res: LLMResult | None,
    error: str | None,
    stage: str | None = None,
    images: int = 0,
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
                purpose=purpose[:64],
                prompt_hash=h,
                input_tokens=res.input_tokens if res else 0,
                output_tokens=res.output_tokens if res else 0,
                cache_read_tokens=res.cache_read_tokens if res else 0,
                cache_write_tokens=res.cache_write_tokens if res else 0,
                cost_usd=res.cost_usd if res else 0.0,
                latency_ms=res.latency_ms if res else None,
                cached=bool(res and res.cached),
                error=error,
                stage=stage,
                images=images,
            )
        )
