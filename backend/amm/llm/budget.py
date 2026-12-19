"""Per-movie LLM budget cap and the offline (dry-run) cost estimate.

**Budget.** A movie's spend is the sum of `llm_calls.cost_usd` for it (cached hits cost 0, so
re-runs are free). Before each live call, `Budget.check` estimates that call's cost and refuses
it (`BudgetExceeded`, a non-retryable stage failure) if spend + estimate would pass the cap. The
cap is `movies.llm_budget_usd` when set, else `budget.default_per_movie_usd` in models.yaml.

**Estimate.** No API call: input tokens from character counts (ASCII and other scripts weigh
differently: Tamil/Telugu cost about 2.7x more tokens per character than English) and images by
the documented `width x height / 750`. Output tokens are the mean of earlier real calls of the
same purpose (>= 3 calls), else `purposes.<p>.expected_output`. The system prompt is priced as a
cache read after the first call of a run.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from amm.llm.provider import (
    ImagePart,
    LLMUnavailable,
    TextPart,
    UserContent,
    model_table,
    price,
    purpose_config,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker


class BudgetExceeded(LLMUnavailable):
    pass


def text_tokens(text: str) -> int:
    e = model_table()["estimate"]
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    other = len(text) - ascii_n
    return math.ceil(
        ascii_n * float(e["ascii_tokens_per_char"]) + other * float(e["other_tokens_per_char"])
    )


def image_tokens(width: int, height: int) -> int:
    if width <= 0 or height <= 0:
        width, height = 512, 288
    return math.ceil(width * height / float(model_table()["estimate"]["image_divisor"]))


def estimate_input_tokens(system: str, user: UserContent) -> int:
    n = text_tokens(system)
    if isinstance(user, str):
        return n + text_tokens(user)
    for p in user:
        n += text_tokens(p.text) if isinstance(p, TextPart) else 0
        if isinstance(p, ImagePart):
            n += image_tokens(p.width, p.height)
    return n


def expected_output(purpose: str, sessions: sessionmaker[Session] | None = None) -> int:
    base = int(purpose_config(purpose).get("expected_output", 2000))
    if sessions is None:
        return base
    from sqlalchemy import func, select

    from amm.db.models import LlmCall

    try:
        with sessions() as s:
            n, mean = s.execute(
                select(func.count(), func.avg(LlmCall.output_tokens)).where(
                    LlmCall.purpose.like(f"{purpose}-v%"),
                    LlmCall.cached.is_(False),
                    LlmCall.error.is_(None),
                    LlmCall.output_tokens > 0,
                )
            ).one()
    except Exception:
        return base
    return int(mean) if n and n >= 3 and mean else base


def estimate_cost(
    model: str, system_tokens: int, user_tokens: int, out_tokens: int, system_cached: bool
) -> float:
    if system_cached:
        return price(model, user_tokens, out_tokens, system_tokens, 0)
    return price(model, user_tokens, out_tokens, 0, system_tokens)


@dataclass
class CallEstimate:
    purpose: str
    model: str
    input_tokens: int
    output_tokens: int
    images: int
    cost_usd: float
    cached: bool = False  # a cached response exists: costs nothing


@dataclass
class StageEstimate:
    stage: str
    provider: str
    model: str
    calls: int = 0
    cached_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    images: int = 0
    cost_usd: float = 0.0
    note: str | None = None
    items: list[CallEstimate] = field(default_factory=list)

    def add(self, c: CallEstimate) -> None:
        self.calls += 1
        if c.cached:
            self.cached_calls += 1
            return
        self.input_tokens += c.input_tokens
        self.output_tokens += c.output_tokens
        self.images += c.images
        self.cost_usd += c.cost_usd

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "provider": self.provider,
            "model": self.model,
            "calls": self.calls,
            "cached_calls": self.cached_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "images": self.images,
            "cost_usd": round(self.cost_usd, 4),
            "note": self.note,
        }


def default_cap() -> float:
    return float(model_table()["budget"]["default_per_movie_usd"])


def movie_spend(session: Session, movie_id: int) -> float:
    from sqlalchemy import func, select

    from amm.db.models import LlmCall

    v = session.scalar(
        select(func.coalesce(func.sum(LlmCall.cost_usd), 0.0)).where(LlmCall.movie_id == movie_id)
    )
    return float(v or 0.0)


def movie_cap(session: Session, movie_id: int) -> float:
    from amm.db.models import Movie

    m = session.get(Movie, movie_id)
    cap = getattr(m, "llm_budget_usd", None) if m else None
    return float(cap) if cap is not None else default_cap()


class Budget:
    """The cap for one movie. `sessions=None` (tests, scripts) -> unlimited unless `cap_usd`
    and an in-memory `spent_usd` are given."""

    def __init__(
        self,
        movie_id: int | None,
        sessions: sessionmaker[Session] | None,
        cap_usd: float | None = None,
        spent_usd: float = 0.0,
    ) -> None:
        self.movie_id = movie_id
        self.sessions = sessions
        self._cap = cap_usd
        self._spent = spent_usd
        self._system_seen: set[str] = set()

    def cap(self) -> float | None:
        if self._cap is not None:
            return self._cap
        if self.sessions is None or self.movie_id is None:
            return None
        with self.sessions() as s:
            return movie_cap(s, self.movie_id)

    def spent(self) -> float:
        if self.sessions is None or self.movie_id is None:
            return self._spent
        with self.sessions() as s:
            return movie_spend(s, self.movie_id)

    def check(
        self, system: str, user: UserContent, *, purpose: str, model: str, provider: str
    ) -> float:
        """Raise BudgetExceeded when this call could take the movie over its cap. Returns the
        call's estimated cost."""
        base = purpose.split("-v")[0]
        sys_t = text_tokens(system)
        user_t = estimate_input_tokens("", user)
        cached = system in self._system_seen
        self._system_seen.add(system)
        est = estimate_cost(model, sys_t, user_t, expected_output(base, None), cached)
        cap = self.cap()
        if cap is None or provider != "claude":
            return est
        spent = self.spent()
        if spent + est > cap:
            raise BudgetExceeded(
                f"LLM budget for movie {self.movie_id} reached: spent ${spent:.2f} of "
                f"${cap:.2f}, the next {base} call is estimated at ${est:.3f}. Raise the budget "
                "in the Screening Room's LLM dialog (or PUT /api/movies/{id}/llm/budget)"
            )
        return est
