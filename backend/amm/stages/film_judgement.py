"""film_judgement (LLM, three calls, services/film_judgement.py): how well a film works.

1. Story, supporting cast, emotion, comedy and villain, read with the whole dialogue.
2. Direction, visuals and action, seen with contact sheets of the key scenes.
3. Story and emotion of each half.

To `movies.story.judgement`; `movie_scorecard` turns it into metrics and rating components.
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
from amm.services.movie_scorecard import break_at
from amm.stages import _llm
from amm.stages.story import _disabled, _evidence, _llm_failure
from amm.taxonomy.judgement import judgement_hash, load_judgement
from amm.taxonomy.scorecard import load_scorecard

AUDIENCE_SUMMARY = "audience/summary.json"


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
    version = "4"
    depends_on = ("movie_synthesis", "scene_scores")
    resource = "io"
    config_model = FilmJudgementConfig
    label = "Film judgement (LLM)"
    description = (
        "Scores story, direction, cast, emotion, visuals, action, comedy, villain and halves"
    )

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        prompts = _llm.fingerprint(fj.PURPOSE, fj.DIRECTION, fj.HALVES, taxonomies=False)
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
        try:
            film_info = json.loads(ctx.path(AUDIENCE_SUMMARY).read_text()).get("film") or {}
        except (OSError, json.JSONDecodeError):
            film_info = {}
        at, basis = break_at(
            film_info.get("interval_reset_s"), story.get("key_segments") or [], 0.0, ev.duration
        )
        halves = None
        if min(at, ev.duration - at) >= load_scorecard().second_half.min_half_s:
            halves = fj.with_break(full, ev, at, basis)
        budget = _llm.budget(ctx)

        def ask(
            purpose: str, evidence: str | list[Part], frames: bool, half: bool = False
        ) -> dict[str, Any]:
            provider = _llm.make_provider(cfg, purpose)
            ctx.progress(0.7 if half else 0.4 if frames else 0.1, f"{purpose} via {provider.model}")
            return fj.judge(
                evidence,
                len(ev.scenes),
                provider,
                _llm.prompt(purpose),
                tx.part(frames, half),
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
            ctx.check_cancelled()
            by_half = ask(fj.HALVES, halves, False, half=True) if halves else None
        except LLMError as exc:
            raise _llm_failure(exc) from exc
        both = film["aspects"] | direction["aspects"] | (by_half["aspects"] if by_half else {})
        cost = sum(x["meta"]["cost_usd"] for x in (film, direction, by_half) if x)
        n_sheets = sum(isinstance(p, ImagePart) for p in seen)
        if not n_sheets:
            ctx.log("no frames: the direction is judged from the record alone", "warning")
        data = {
            "aspects": {k: both[k] for k in tx.aspects if k in both},
            "not_judged": skipped,
            "meta": {
                **film["meta"],
                "cost_usd": round(cost, 5),
                "direction": {**direction["meta"], "sheets": n_sheets},
                "halves": by_half["meta"] if by_half else None,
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
