"""Shared plumbing for the P13 LLM stages: provider choice, budget, cache dir, fingerprints.

`provider: auto` resolves to Claude when an Anthropic credential is set, else Ollama (the local
fallback). `none` turns the stage into a no-op that records `available: false`. `fixture` replays
recorded responses from `fixtures` (tests only; never a live API).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from amm.core.config import get_settings
from amm.llm.budget import Budget
from amm.llm.prompts import Prompt, load_prompt
from amm.llm.provider import LLMProvider, LLMUnavailable, get_provider, model_for
from amm.pipeline.stage import NonRetryableError, StageConfig, StageContext
from amm.taxonomy.loader import TAXONOMY_DIR
from amm.taxonomy.story import story_hash

ProviderName = Literal["auto", "claude", "ollama", "fixture", "none"]


class LLMStageConfig(StageConfig):
    provider: ProviderName
    model: str | None = None  # override models.yaml purposes.<p>.model.<provider>
    fixtures: str | None = None  # fixture provider: directory of recorded responses


def resolve(provider: str) -> str:
    if provider != "auto":
        return provider
    return "claude" if get_settings().anthropic_api_key else "ollama"


def model_name(cfg: LLMStageConfig, purpose: str) -> str:
    p = resolve(cfg.provider)
    if cfg.model:
        return cfg.model
    return model_for(purpose, p) or ("fixture" if p == "fixture" else "?")


def make_provider(cfg: LLMStageConfig, purpose: str) -> LLMProvider:
    name = resolve(cfg.provider)
    try:
        return get_provider(
            name,
            get_settings(),
            model=cfg.model,
            purpose=purpose,
            fixtures=Path(cfg.fixtures) if cfg.fixtures else None,
        )
    except LLMUnavailable as exc:
        raise NonRetryableError(str(exc)) from exc


def budget(ctx: StageContext) -> Budget:
    return Budget(ctx.movie.id, ctx._sessions)


def cache_dir(ctx: StageContext, purpose: str) -> Path:
    return ctx.path(f"llm/{purpose}")


def fingerprint(*prompts: str, taxonomies: bool = True) -> dict[str, str]:
    """What an LLM stage's answers depend on besides its config: its prompt files, the
    vocabularies it sends (story.yaml, scene_types.yaml; `taxonomies=False` for a stage that
    sends neither, so editing them does not re-run it and everything downstream), and whether a
    key is set (`auto` then switches between Claude and Ollama)."""
    import hashlib

    from amm.llm.prompts import prompt_fingerprint

    out = {
        "prompts": prompt_fingerprint(*prompts),
        "llm_key": "set" if get_settings().anthropic_api_key else "unset",
    }
    if taxonomies:
        out["story_taxonomy"] = story_hash()
        st = (TAXONOMY_DIR / "scene_types.yaml").read_bytes()
        out["scene_types"] = hashlib.sha256(st).hexdigest()[:16]
    return out


def prompt(name: str) -> Prompt:
    return load_prompt(name)
