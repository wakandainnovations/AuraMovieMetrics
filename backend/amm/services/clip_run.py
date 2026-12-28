"""Running a clip's review: load its measurements, build the reference pools, score, word it."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from amm.pipeline.stage import NonRetryableError, StageContext
from amm.services import clip_benchmark as cb
from amm.services import clip_measure as cm
from amm.services import clip_review as cr


def audience_params(profile: str) -> tuple[Any, float]:
    """The Virtual Audience parameters clips and references are measured with."""
    from amm.pipeline import default_registry
    from amm.pipeline.profiles import get_pipeline_config
    from amm.stages.audience_model import AudienceModelStage

    cfg = get_pipeline_config().stage_config(default_registry(), "audience_model", profile)
    return AudienceModelStage.params(cfg), float(cfg.shot_novelty_window_s)


def run_review(ctx: StageContext, assumptions: list[str]) -> dict[str, Any]:
    from amm.db.models import Scene, Song
    from amm.services.studio import cast_key
    from amm.stages.clips import load_clip
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    data_dir = ctx.movie_dir.parent
    params, window = audience_params(ctx.movie.profile)
    ctx.progress(0.05, "measuring the clip")
    with ctx.db() as s:
        clip, project = load_clip(s, ctx.movie.id)
        s.expunge(clip)
        bd = cm.load_bundle(s, ctx.movie_dir, ctx.movie.id)
        scene = s.scalar(select(Scene).where(Scene.movie_id == ctx.movie.id))
        st, end = clip.scene_type, bd.duration
        video = clip.media == "video"
        m = (
            cm.measure_scene(bd, scene, st, params, window)
            if video
            else cm.measure_cue(bd, 0.0, end, st)
        )
        groups: list[dict[str, Any]] = []
        pools: dict[str, cb.Pool] = {}

        def add(kind: str, rows: list[dict[str, Any]], pool: cb.Pool) -> None:
            pools[kind] = pool
            groups.append(cr.build_group(kind, rows, pool))

        if video:
            ctx.progress(0.2, "measuring the reference scenes")
            pool = cb.scene_pool(
                s, data_dir, ctx.movie.id, st, "scene", params, window,
                lambda f: ctx.progress(0.2 + 0.4 * f),
            )  # fmt: skip
            add("scene", cm.score_criteria(m.ctx, cm.criteria_for(st, "scene")), pool)
        if clip.content == "bgm":
            cue = m if not video else cm.measure_cue(bd, 0.0, end, st)
            pool = cb.scene_pool(s, data_dir, ctx.movie.id, st, "bgm", params, window)
            add("bgm", cm.score_criteria(cue.ctx, cm.criteria_for(st, "bgm")), pool)
        song = None
        if clip.content == "song":
            row = s.scalar(select(Song).where(Song.movie_id == ctx.movie.id))
            if row is not None and row.scores:
                parts = tuple(p for p in tax.song_subscores if video or p != "video")
                rows = cb.song_criteria(row.scores, parts)
                add("song", rows, cb.song_pool(s, ctx.movie.id, parts))
                song = {
                    "title": row.title,
                    "song_type": row.song_type,
                    "hook": row.scores.get("hook"),
                    "virality": row.scores.get("virality"),
                    "why_it_works": row.scores.get("why_it_works"),
                    "what_to_fix": row.scores.get("what_to_fix"),
                }
        language, cast = project.language, list(project.cast_list)
        summary = scene.summary if scene is not None and video else None
    review = cr.assemble(clip, m, groups, pools, song=song, assumptions=assumptions)
    review["cast_key"] = cast_key(cast)
    ctx.check_cancelled()
    ctx.progress(0.7, "writing the feedback")
    review["feedback"] = feedback(ctx, clip, review, m, pools, language, summary)
    return review


def feedback(
    ctx: StageContext,
    clip: Any,
    review: dict[str, Any],
    m: cm.Measured,
    pools: dict[str, cb.Pool],
    language: str | None,
    summary: str | None,
) -> dict[str, Any]:
    """The LLM's wording of the findings; the rule-based text without one, or when it fails."""
    from amm.llm.provider import LLMError, call_json, purpose_config
    from amm.services.story_evidence import tc
    from amm.stages import _llm
    from amm.taxonomy.studio import load_studio

    cfg = ctx.config
    fs, n = review["findings"], load_studio().findings.max_items
    rules = cr.rule_feedback(fs, n)
    if not fs or _llm.resolve(cfg.provider) == "none":
        return rules
    prompt = _llm.prompt(cr.PURPOSE)
    lines = [
        f"{tc(x['start'])} {x['character'] or '?'}: {x['en'] or x['text']}"
        for x in m.lines[: cfg.max_lines]
    ]
    what = f"{clip.scene_type.replace('_', ' ')}, {review['duration_s']:.0f} s, {clip.content}"
    if clip.intended_emotion:
        what += f", meant to make the audience feel {clip.intended_emotion}"
    if language:
        what += f", language {language}"
    if clip.notes:
        what += f". Director's note: {clip.notes}"
    key, role = review["key_moment"], load_studio().key_role.get(clip.scene_type)
    moment = f"{key['what']} at {tc(key['t'])}"
    if clip.media == "video" and role and "reveal" not in key["what"]:
        moment += f". There is no reveal of the {role} in this clip"
    who = ", ".join(
        f"{r['name'] or 'unnamed'} is the {r['role'].replace('_', ' ')}"
        for r in (ctx.upstream.get("roles") or {}).get("roles") or []
    )
    refs = "; ".join(
        f"{k}: {len(p.refs)} from {p.films} film(s), {cb.BASIS_LABEL[p.basis]}"
        for k, p in pools.items()
    )
    pc = purpose_config(cr.PURPOSE)
    try:
        res = call_json(
            _llm.make_provider(cfg, cr.PURPOSE),
            prompt.render_system(max_items=n),
            prompt.render_user(
                clip=what,
                moment=moment,
                roles=who or "not declared",
                references=refs or "none",
                story=summary or "(sound only)" if clip.media == "audio" else summary or "unknown",
                lines="\n".join(lines) or "(no dialogue)",
                findings=cr.evidence_text(cr.shortlist(fs, 2 * n)),
            ),
            cr.feedback_schema(),
            max_tokens=int(pc.get("max_tokens", 8000)),
            effort=pc.get("effort"),
            cache_dir=_llm.cache_dir(ctx, cr.PURPOSE),
            purpose=prompt.tag,
            movie_id=ctx.movie.id,
            sessions=ctx._sessions,
            model_cls=cr.FeedbackAnswer,
            budget=_llm.budget(ctx),
            stage=cr.PURPOSE,
        )
    except (LLMError, NonRetryableError) as exc:
        ctx.log(f"no LLM wording ({exc}); using the rule-based feedback", "warning")
        return rules
    out = cr.merge_feedback(cr.FeedbackAnswer.model_validate(res.data), fs, n)
    return {**out, "model": res.model, "prompt": prompt.tag, "cost_usd": round(res.cost_usd, 5)}
