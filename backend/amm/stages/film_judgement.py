"""film_judgement (LLM, one call): how well the story, the direction, the supporting cast and the
emotion work, criterion by criterion (services/film_judgement.py). Written to
`movies.story.judgement`; `movie_scorecard` turns it into rating components.

Without a language model the stage is skipped and the rating goes without these four.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from amm.db.models import Movie, Scene
from amm.llm.provider import LLMError
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import film_judgement as fj
from amm.stages import _llm
from amm.stages.story import _disabled, _evidence, _llm_failure
from amm.taxonomy.judgement import judgement_hash, load_judgement


class FilmJudgementConfig(_llm.LLMStageConfig):
    lines_per_scene: int


def _store(ctx: StageContext, data: dict[str, Any] | None) -> None:
    with ctx.db() as s:
        m = s.get(Movie, ctx.movie.id)
        assert m is not None
        story = {k: v for k, v in (m.story or {}).items() if k != "judgement"}
        m.story = story if data is None else {**story, "judgement": data}


@register
class FilmJudgementStage(Stage):
    name = "film_judgement"
    version = "1"
    depends_on = ("movie_synthesis", "scene_scores")
    resource = "io"
    config_model = FilmJudgementConfig
    label = "Film judgement (LLM)"
    description = "Scores the story, direction, supporting cast and emotion of the whole film"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        return _llm.fingerprint(fj.PURPOSE, taxonomies=False) | {"judgement": judgement_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: FilmJudgementConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            _store(ctx, None)  # an older judgement may be of an older cut
            return _disabled(ctx, "LLM provider is 'none'")
        prompt, tx = _llm.prompt(fj.PURPOSE), load_judgement()
        provider = _llm.make_provider(cfg, fj.PURPOSE)
        ev = _evidence(ctx)
        with ctx.db() as s:
            m = s.get(Movie, ctx.movie.id)
            assert m is not None
            story = dict(m.story or {})
            tmdb = m.tmdb or {}
            names = (m.title, m.original_title, tmdb.get("title"), tmdb.get("original_title"))
            titles = [str(t) for t in names if t]
            scores = [
                x or {}
                for x in s.scalars(
                    select(Scene.scores).where(Scene.movie_id == ctx.movie.id).order_by(Scene.idx)
                )
            ]
        ctx.progress(0.1, f"judging the film via {provider.model}")
        try:
            data = fj.judge(
                fj.evidence_text(ev, story, scores, cfg.lines_per_scene, titles),
                len(ev.scenes),
                provider,
                prompt,
                tx,
                movie_id=ctx.movie.id,
                cache_dir=_llm.cache_dir(ctx, fj.PURPOSE),
                budget=_llm.budget(ctx),
                sessions=ctx._sessions,
            )
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        _store(ctx, data)
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(fj.JUDGEMENT_JSON) as tmp:
            tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        values = {k: a["value"] for k, a in data["aspects"].items()}
        ctx.log(", ".join(f"{k} {v:.0f}" for k, v in values.items()))
        return {
            "files": [fj.JUDGEMENT_JSON],
            "available": True,
            "metrics": {**values, **{k: data["meta"][k] for k in ("cost_usd", "model")}},
        }
