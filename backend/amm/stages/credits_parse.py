"""credits_parse: OCR cards → people in roles (`credits/parsed.json`).

The rules parser always runs (`amm.services.credits_parse`). With `parser: claude | ollama` (or
`auto` and an `ANTHROPIC_API_KEY`) the cards also go to an LLM through the provider interface,
in batches of `max_cards_per_call`, cached per request and logged in `llm_calls`; its credits are
kept only when the name is found in that card's OCR text, and merged with the rules' credits
(agreement raises confidence later). An LLM failure is logged and the rules result stands.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from amm.core.config import get_settings
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import credits_parse as cp
from amm.taxonomy.credits import credits_taxonomy_hash, load_credits_taxonomy

PARSED_JSON = "credits/parsed.json"


class CreditsParseConfig(StageConfig):
    parser: str  # auto | rules | claude | ollama | fixture
    model: str | None = None
    max_cards_per_call: int


def resolve_parser(name: str) -> str:
    if name == "auto":
        s = get_settings()
        return "claude" if s.amm_llm_provider == "claude" and s.anthropic_api_key else "rules"
    return name


@register
class CreditsParseStage(Stage):
    name = "credits_parse"
    version = "1"
    depends_on = ("credits_ocr",)
    resource = "cpu"
    overlap = True
    config_model = CreditsParseConfig
    label = "Credits parse"
    description = "Roles and names from the OCR cards (rules + optional LLM)"

    # tests point this at recorded responses (FixtureProvider)
    fixtures_dir: Path | None = None

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return {"credits.yaml": credits_taxonomy_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: CreditsParseConfig = ctx.config
        tax = load_credits_taxonomy()
        doc = json.loads(ctx.path(ctx.upstream["credits_ocr"]["ocr_json"]).read_text("utf-8"))
        cards: list[dict[str, Any]] = doc.get("cards") or []
        parser = resolve_parser(cfg.parser)
        llm_items: list[cp.Parsed] = []
        llm_note: dict[str, Any] = {"parser": parser}
        if parser != "rules" and cards:
            llm_items = self._llm(ctx, cfg, parser, cards, tax, llm_note)
        items = cp.parse_cards(cards, tax, llm_items)
        out = {
            "version": 1,
            "taxonomy": tax.version,
            "parser": llm_note,
            "credits": [p.to_json() for p in items],
        }
        with ctx.atomic(PARSED_JSON) as tmp:
            Path(tmp).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
        by_role: dict[str, int] = {}
        for p in items:
            by_role[p.role] = by_role.get(p.role, 0) + 1
        ctx.log(
            f"{len(items)} credits from {len(cards)} cards ({parser}): "
            + ", ".join(f"{k} {v}" for k, v in sorted(by_role.items(), key=lambda kv: -kv[1]))
        )
        return {
            "files": [PARSED_JSON],
            "parsed_json": PARSED_JSON,
            "parser": llm_note,
            "metrics": {"credits": len(items), "cards": len(cards), **by_role},
        }

    def _llm(
        self,
        ctx: StageContext,
        cfg: CreditsParseConfig,
        parser: str,
        cards: list[dict[str, Any]],
        tax: Any,
        note: dict[str, Any],
    ) -> list[cp.Parsed]:
        from amm.llm import LLMError, LLMUnavailable, get_provider
        from amm.llm.provider import call_json

        try:
            provider = get_provider(
                parser, get_settings(), model=cfg.model, fixtures=self.fixtures_dir
            )
        except LLMUnavailable as exc:
            note.update(status="unavailable", reason=str(exc))
            ctx.log(f"LLM parser unavailable ({exc}); using rules only", "warning")
            return []
        role_ids = [r.id for r in tax.roles]
        system = cp.LLM_SYSTEM.format(roles=", ".join(role_ids))
        schema = cp.llm_schema(role_ids)
        by_idx = {int(c["idx"]): c for c in cards}
        kept: list[cp.Parsed] = []
        rejected = calls = 0
        cost = 0.0
        for i in range(0, len(cards), cfg.max_cards_per_call):
            ctx.check_cancelled()
            batch = cards[i : i + cfg.max_cards_per_call]
            user = f"{cp.LLM_PROMPT_VERSION}\n\n" + cp.card_prompt(
                batch, tax.parse.min_line_confidence
            )
            try:
                res = call_json(
                    provider,
                    system,
                    user,
                    schema,
                    max_tokens=8000,
                    cache_dir=ctx.path("llm/credits"),
                    purpose="credits_parse",
                    movie_id=ctx.movie.id,
                    sessions=ctx._sessions,
                )
            except LLMError as exc:
                note.update(status="error", reason=str(exc))
                ctx.log(f"LLM parse failed on cards {i}+ ({exc}); rules only there", "warning")
                continue
            calls += 1
            cost += res.cost_usd
            got, bad = cp.from_llm(res.data, by_idx, tax)
            kept.extend(got)
            rejected += bad
            ctx.progress(min(1.0, (i + len(batch)) / len(cards)), "LLM parse")
        note.update(
            status=note.get("status", "ok"),
            provider=provider.name,
            model=provider.model,
            calls=calls,
            kept=len(kept),
            rejected=rejected,
            cost_usd=round(cost, 4),
        )
        if rejected:
            ctx.log(f"LLM: {rejected} credits rejected (name not on the card, or unknown role)")
        return kept
