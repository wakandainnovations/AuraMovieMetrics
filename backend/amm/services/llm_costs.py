"""LLM dry-run estimate per movie and the cost dashboard (P13).

`estimate_movie` builds the same requests the four LLM stages would send (keyframes included)
without calling anything, checks which are already cached, and prices the rest offline
(amm/llm/budget). It needs the film's scenes; for a movie that is not analysed yet,
`estimate_unanalysed` gives a rough figure from the runtime.

`dashboard` summarises `llm_calls`: totals, by movie / purpose / model / day, cache hit rate and
the most recent calls.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from amm.llm.budget import default_cap, expected_output, movie_cap, movie_spend
from amm.llm.provider import price, purpose_config

LLM_STAGES = ("refine_scenes", "scene_understanding", "roles", "movie_synthesis")


def _cfg(pconfig: Any, registry: Any, stage: str, profile: str) -> Any:
    return pconfig.stage_config(registry, stage, profile)


def estimate_movie(
    session: Any,
    sessions: Any,
    movie_dir: Path,
    movie_id: int,
    pconfig: Any,
    registry: Any,
    profile: str,
) -> dict[str, Any]:
    from amm.db.models import Movie, StageRun
    from amm.services import movie_synthesis as syn
    from amm.services import scene_refine as ref
    from amm.services import scene_understanding as su
    from amm.services import scenes as scenes_svc
    from amm.services import story_roles as ro
    from amm.services.story_evidence import FilmEvidence
    from amm.stages import _llm
    from amm.stages.refine_scenes import service_config
    from amm.stages.story import su_config

    m = session.get(Movie, movie_id)
    letterbox = None
    from sqlalchemy import select

    run = session.scalars(
        select(StageRun)
        .where(
            StageRun.movie_id == movie_id,
            StageRun.stage == "cinematography",
            StageRun.status == "done",
        )
        .order_by(StageRun.id.desc())
        .limit(1)
    ).first()
    if run is not None:
        letterbox = (run.outputs or {}).get("letterbox")
    ev = FilmEvidence.load(session, movie_dir, movie_id, letterbox=letterbox)
    if not ev.scenes:
        return estimate_unanalysed(session, m, pconfig, registry, profile)
    stages = []
    for name in LLM_STAGES:
        cfg = _cfg(pconfig, registry, name, profile)
        provider = _llm.resolve(cfg.provider)
        model = _llm.model_name(cfg, name)
        cdir = movie_dir / "llm" / name
        if provider == "none" or (name == "refine_scenes" and not cfg.enabled):
            stages.append(
                {
                    "stage": name,
                    "provider": provider,
                    "model": model,
                    "calls": 0,
                    "cached_calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "images": 0,
                    "cost_usd": 0.0,
                    "note": "disabled",
                }
            )
            continue
        if name == "refine_scenes":
            plan_f = movie_dir / scenes_svc.PLAN_JSON
            if not plan_f.is_file():
                continue
            plan = scenes_svc.ScenePlan.from_json(json.loads(plan_f.read_text()))
            e = ref.estimate(
                FilmEvidence.load(session, movie_dir, movie_id, with_characters=False),
                plan,
                _llm.prompt(name),
                service_config(cfg, plan),
                model,
                provider,
                cdir,
                sessions,
            )
        elif name == "scene_understanding":
            e = su.estimate(ev, _llm.prompt(name), su_config(cfg), model, provider, cdir, sessions)
        elif name == "roles":
            rc = ro.RolesConfig(
                cfg.max_characters, cfg.min_theme_cues, cfg.impact_min, cfg.min_confidence
            )
            e = ro.estimate(ev, _llm.prompt(name), rc, model, provider, cdir, sessions)
        else:
            e = syn.estimate(
                ev,
                dict(m.story or {}),
                _llm.prompt(name),
                syn.SynthesisConfig(cfg.lines_per_scene),
                model,
                provider,
                cdir,
                sessions,
            )
        if provider != "claude":
            e.cost_usd = 0.0
            e.note = (e.note + "; " if e.note else "") + f"{provider}: no API cost"
        stages.append(e.to_json())
    return _wrap(session, movie_id, stages, len(ev.scenes), exact=True)


def estimate_unanalysed(
    session: Any, m: Any, pconfig: Any, registry: Any, profile: str
) -> dict[str, Any]:
    """No scenes yet: ~1 scene per 140 s, 6 keyframes and ~2,500 evidence tokens per scene."""
    from amm.stages import _llm

    dur = float(m.duration_s or 0.0)
    n = max(1, round(dur / 140.0)) if dur else 0
    stages = []
    for name in LLM_STAGES:
        cfg = _cfg(pconfig, registry, name, profile)
        provider, model = _llm.resolve(cfg.provider), _llm.model_name(cfg, name)
        out_t = expected_output(name)
        if name == "scene_understanding":
            calls, inp, img = n, 2500 + 6 * 160, 6
        elif name == "refine_scenes":
            calls, inp, img = max(1, min(40, n // 3) // 6), 3000, 12
        else:
            calls, inp, img = 1, 3000 + 140 * n, 0
        cost = calls * price(model, inp, out_t, 3000, 0) if provider == "claude" else 0.0
        stages.append(
            {
                "stage": name,
                "provider": provider,
                "model": model,
                "calls": calls,
                "cached_calls": 0,
                "input_tokens": calls * inp,
                "output_tokens": calls * out_t,
                "images": calls * img,
                "cost_usd": round(cost, 4),
                "note": "rough: the film has no scenes yet",
            }
        )
    return _wrap(session, m.id, stages, n, exact=False)


def _wrap(
    session: Any, movie_id: int, stages: list[dict[str, Any]], scenes: int, exact: bool
) -> dict[str, Any]:
    total = round(sum(s["cost_usd"] for s in stages), 4)
    spent = round(movie_spend(session, movie_id), 4)
    cap = movie_cap(session, movie_id)
    return {
        "movie_id": movie_id,
        "scenes": scenes,
        "exact": exact,
        "stages": stages,
        "total_usd": total,
        "spent_usd": spent,
        "budget_usd": cap,
        "budget_default_usd": default_cap(),
        "within_budget": spent + total <= cap,
        "note": "Offline estimate: tokens from character counts and image sizes, output from the "
        "average of earlier calls. Cached requests cost nothing.",
    }


# --------------------------------------------------------------------------------------------
def dashboard(session: Any, days: int = 30, recent: int = 50) -> dict[str, Any]:
    from sqlalchemy import Date, cast, func, select

    from amm.db.models import LlmCall, Movie

    since = datetime.now(UTC) - timedelta(days=days)
    live = LlmCall.cached.is_(False)
    agg = (
        func.count(),
        func.coalesce(func.sum(LlmCall.cost_usd), 0.0),
        func.coalesce(func.sum(LlmCall.input_tokens), 0),
        func.coalesce(func.sum(LlmCall.output_tokens), 0),
        func.coalesce(func.sum(LlmCall.cache_read_tokens), 0),
        func.coalesce(func.sum(LlmCall.cache_write_tokens), 0),
        func.coalesce(func.sum(LlmCall.images), 0),
    )

    def row(r: Any) -> dict[str, Any]:
        return {
            "calls": int(r[0]),
            "cost_usd": round(float(r[1]), 4),
            "input_tokens": int(r[2]),
            "output_tokens": int(r[3]),
            "cache_read_tokens": int(r[4]),
            "cache_write_tokens": int(r[5]),
            "images": int(r[6]),
        }

    tot = session.execute(select(*agg)).one()
    hits = session.scalar(select(func.count()).where(LlmCall.cached.is_(True))) or 0
    errors = session.scalar(select(func.count()).where(LlmCall.error.is_not(None))) or 0
    total_calls = int(tot[0])
    titles = dict(session.execute(select(Movie.id, Movie.title)).all())
    caps = {mid: cap for mid, cap in session.execute(select(Movie.id, Movie.llm_budget_usd))}
    by_movie = []
    for r in session.execute(
        select(LlmCall.movie_id, *agg)
        .group_by(LlmCall.movie_id)
        .order_by(func.sum(LlmCall.cost_usd).desc())
    ):
        mid = r[0]
        by_movie.append(
            {
                "movie_id": mid,
                "title": titles.get(mid, "(deleted)") if mid else None,
                "budget_usd": float(caps[mid]) if caps.get(mid) is not None else default_cap(),
                **row(r[1:]),
            }
        )
    purpose_base = func.split_part(LlmCall.purpose, "-v", 1)
    by_purpose = [
        {"purpose": r[0], **row(r[1:])}
        for r in session.execute(
            select(purpose_base, *agg)
            .where(live)
            .group_by(purpose_base)
            .order_by(func.sum(LlmCall.cost_usd).desc())
        )
    ]
    by_model = [
        {"provider": r[0], "model": r[1], **row(r[2:])}
        for r in session.execute(
            select(LlmCall.provider, LlmCall.model, *agg)
            .where(live)
            .group_by(LlmCall.provider, LlmCall.model)
        )
    ]
    day = cast(LlmCall.created_at, Date)
    by_day = [
        {"day": r[0].isoformat(), **row(r[1:])}
        for r in session.execute(
            select(day, *agg).where(LlmCall.created_at >= since).group_by(day).order_by(day)
        )
    ]
    lat = session.execute(
        select(
            func.percentile_cont(0.5).within_group(LlmCall.latency_ms),
            func.percentile_cont(0.9).within_group(LlmCall.latency_ms),
        ).where(live, LlmCall.latency_ms.is_not(None))
    ).one()
    rec = [
        {
            "id": c.id,
            "at": c.created_at.isoformat() if c.created_at else None,
            "movie_id": c.movie_id,
            "title": titles.get(c.movie_id) if c.movie_id else None,
            "provider": c.provider,
            "model": c.model,
            "purpose": c.purpose,
            "stage": c.stage,
            "input_tokens": c.input_tokens,
            "output_tokens": c.output_tokens,
            "cache_read_tokens": c.cache_read_tokens,
            "images": c.images,
            "cost_usd": round(float(c.cost_usd or 0), 5),
            "latency_ms": c.latency_ms,
            "cached": c.cached,
            "error": c.error,
        }
        for c in session.scalars(select(LlmCall).order_by(LlmCall.id.desc()).limit(recent))
    ]
    return {
        "totals": {
            **row(tot),
            "cached_calls": int(hits),
            "errors": int(errors),
            "cache_hit_rate": round(hits / total_calls, 3) if total_calls else None,
            "latency_p50_ms": int(lat[0]) if lat[0] is not None else None,
            "latency_p90_ms": int(lat[1]) if lat[1] is not None else None,
        },
        "by_movie": by_movie,
        "by_purpose": by_purpose,
        "by_model": by_model,
        "by_day": by_day,
        "recent": rec,
        "budget_default_usd": default_cap(),
        "purposes": {p: purpose_config(p) for p in LLM_STAGES},
    }
