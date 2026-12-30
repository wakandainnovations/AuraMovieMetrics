"""film_judgement (LLM, two calls): how well the story, the supporting cast, the emotion, the comedy
and the villain work, read with the whole dialogue, and, seen with contact sheets of the key scenes,
the direction, the visuals and the action (services/film_judgement.py). To `movies.story.judgement`;
`movie_scorecard` turns it into metrics and rating components.

Without a language model the stage is skipped and the rating goes without them.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from amm.db.models import Movie, Scene
from amm.llm.provider import ImagePart, LLMError, Part
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageContext
from amm.services import film_judgement as fj
from amm.stages import _llm
from amm.stages.story import _disabled, _evidence, _llm_failure
from amm.taxonomy.judgement import judgement_hash, load_judgement


class FilmJudgementConfig(_llm.LLMStageConfig):
    lines_per_scene: int
    sheets: int
    sheet_songs: int
    sheet_frames: int
    sheet_cell: int


def _store(ctx: StageContext, data: dict[str, Any] | None) -> None:
    with ctx.db() as s:
        m = s.get(Movie, ctx.movie.id)
        assert m is not None
        story = {k: v for k, v in (m.story or {}).items() if k != "judgement"}
        m.story = story if data is None else {**story, "judgement": data}


@register
class FilmJudgementStage(Stage):
    name = "film_judgement"
    version = "3"
    depends_on = ("movie_synthesis", "scene_scores")
    resource = "io"
    config_model = FilmJudgementConfig
    label = "Film judgement (LLM)"
    description = "Scores story, direction, cast, emotion, visuals, action, comedy and villain"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        prompts = _llm.fingerprint(fj.PURPOSE, fj.DIRECTION, taxonomies=False)
        return prompts | {"judgement": judgement_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: FilmJudgementConfig = ctx.config
        if _llm.resolve(cfg.provider) == "none":
            _store(ctx, None)  # an older judgement may be of an older cut
            return _disabled(ctx, "LLM provider is 'none'")
        tx = load_judgement()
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
        skipped = fj.not_judged(ev, story, tx)
        tx = tx.without(skipped)
        text = fj.evidence_text(ev, story, scores, cfg.lines_per_scene, titles)
        full = fj.evidence_text(ev, story, scores, cfg.lines_per_scene, titles, whole_dialogue=True)
        sheets = fj.pick_sheets(ev, story, cfg.sheets, cfg.sheet_songs)
        seen = fj.with_sheets(text, ev, sheets, cfg.sheet_frames, cfg.sheet_cell)
        budget = _llm.budget(ctx)

        def ask(purpose: str, evidence: str | list[Part], frames: bool) -> dict[str, Any]:
            provider = _llm.make_provider(cfg, purpose)
            ctx.progress(0.5 if frames else 0.1, f"{purpose} via {provider.model}")
            return fj.judge(
                evidence,
                len(ev.scenes),
                provider,
                _llm.prompt(purpose),
                tx.part(frames),
                movie_id=ctx.movie.id,
                cache_dir=_llm.cache_dir(ctx, purpose),
                budget=budget,
                sessions=ctx._sessions,
                purpose=purpose,
            )

        try:
            film = ask(fj.PURPOSE, full, False)
            ctx.check_cancelled()
            direction = ask(fj.DIRECTION, seen, True)
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        both = film["aspects"] | direction["aspects"]
        n_sheets = sum(isinstance(p, ImagePart) for p in seen)
        if not n_sheets:
            ctx.log("no frames: the direction is judged from the record alone", "warning")
        data = {
            "aspects": {k: both[k] for k in tx.aspects},
            "not_judged": skipped,
            "meta": {
                **film["meta"],
                "cost_usd": round(film["meta"]["cost_usd"] + direction["meta"]["cost_usd"], 5),
                "direction": {**direction["meta"], "sheets": n_sheets},
            },
        }
        _store(ctx, data)
        ctx.path("story").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(fj.JUDGEMENT_JSON) as tmp:
            tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        values = {k: a["value"] for k, a in data["aspects"].items()}
        ctx.log(", ".join(f"{k} {v:.0f}" for k, v in values.items()))
        for k, why in skipped.items():
            ctx.log(f"{k} not scored: {why}")
        return {
            "files": [fj.JUDGEMENT_JSON],
            "available": True,
            "metrics": {**values, **{k: data["meta"][k] for k in ("cost_usd", "model")}},
        }
