"""P24 `film_archetypes` (Sonnet, one call): the film's audience archetypes (archetypes.yaml) from
its P13 synthesis and scene understanding. The same prompt and taxonomy tag the historical films
from metadata (services/archetype_tags); a manual override (`archetype_overrides`) is never touched.
"""

from __future__ import annotations

import json
from typing import Any

from amm.llm.provider import LLMError
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import archetype_tags as at
from amm.stages import _llm
from amm.stages.story import _disabled, _llm_failure
from amm.taxonomy.archetypes import load_archetypes

ARCHETYPES_JSON = "story/archetypes.json"


class FilmArchetypesConfig(_llm.LLMStageConfig):
    pass


@register
class FilmArchetypesStage(Stage):
    name = "film_archetypes"
    version = "1"
    depends_on = ("movie_synthesis",)
    resource = "io"
    config_model = FilmArchetypesConfig
    label = "Film archetypes (LLM)"
    description = "What kind of film the audience will call it, with weights and reasons"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        atax = load_archetypes()
        return {
            **_llm.fingerprint("film_archetypes", taxonomies=False),
            "archetypes": f"{atax.version}:{atax.definitions_hash()}",
        }

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: FilmArchetypesConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            return _disabled(ctx, "LLM provider is 'none'")
        atax = load_archetypes()
        provider = _llm.make_provider(cfg, "movie_archetypes")
        assert ctx._sessions is not None
        try:
            res = at.tag_movie(ctx._sessions, ctx.movie.id, atax, provider, budget=_llm.budget(ctx))
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        if res["status"] == "no_synthesis":
            return _disabled(ctx, "the film has no synthesis")
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(ARCHETYPES_JSON) as tmp:
            tmp.write_text(json.dumps(res, indent=1, ensure_ascii=False))
        names = [f"{atax.label(t['id'])} {t['weight']:.0%}" for t in res["archetypes"]]
        ctx.log("archetypes: " + (", ".join(names) or "none fit"))
        return {
            "files": [ARCHETYPES_JSON],
            "archetypes": res["archetypes"],
            "metrics": {"archetypes": len(names), "cost_usd": round(res["cost_usd"], 4)},
        }
