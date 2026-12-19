"""LLM layer + story (P13).

* `GET  /api/movies/{id}/llm/estimate`: dry-run cost of the four LLM stages (no API call), with
  what is already cached, the movie's spend so far and its budget.
* `PUT  /api/movies/{id}/llm/budget` `{budget_usd: float | null}`: the movie's cap (null = the
  default in `llm/models.yaml`).
* `POST /api/movies/{id}/llm/run` `{max_cost_usd?}`: queue the LLM stages (and any stale stage
  they need). Refused with 402 when the estimate would pass the budget, or 409 when it is above
  the `max_cost_usd` the user confirmed.
* `GET  /api/movies/{id}/story`: roles, BGM theme links, key segments and the synthesis.
* `GET  /api/llm/costs`: the cost dashboard (totals, by movie / purpose / model / day, recent
  calls).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from amm.api.deps import get_pipeline, get_registry, get_session, get_sessionmaker
from amm.api.movies import _get_movie, latest_outputs
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Character, StageRun
from amm.pipeline import Registry
from amm.pipeline.profiles import PipelineConfig
from amm.services import llm_costs
from amm.services.jobs import job_summary, realtime_history

router = APIRouter(tags=["llm"])


class BudgetBody(BaseModel):
    budget_usd: float | None = Field(None, ge=0, le=10000)


class RunBody(BaseModel):
    max_cost_usd: float | None = Field(None, ge=0, description="The estimate the user accepted")
    profile: str | None = None


@router.get("/movies/{movie_id}/llm/estimate")
def llm_estimate(
    movie_id: int,
    profile: str | None = Query(None),
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
    settings: Settings = Depends(get_settings),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    est = llm_costs.estimate_movie(
        session,
        sf,
        movie_dir(settings.amm_data_dir, movie_id),
        movie_id,
        pconfig,
        registry,
        profile or m.analysis_profile,
    )
    est["llm_key_set"] = settings.anthropic_api_key is not None
    return est


@router.put("/movies/{movie_id}/llm/budget")
def set_budget(
    movie_id: int, body: BudgetBody, session: Session = Depends(get_session)
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    m.llm_budget_usd = body.budget_usd
    session.commit()
    from amm.llm.budget import movie_cap, movie_spend

    return {
        "movie_id": movie_id,
        "budget_usd": movie_cap(session, movie_id),
        "custom": body.budget_usd is not None,
        "spent_usd": round(movie_spend(session, movie_id), 4),
    }


@router.post("/movies/{movie_id}/llm/run", status_code=status.HTTP_201_CREATED, response_model=None)
def run_llm(
    movie_id: int,
    body: RunBody,
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
    settings: Settings = Depends(get_settings),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    from amm.pipeline.queue import create_job
    from amm.services import movies as msvc

    m = _get_movie(session, movie_id)
    profile = body.profile or m.analysis_profile
    est = llm_costs.estimate_movie(
        session,
        sf,
        movie_dir(settings.amm_data_dir, movie_id),
        movie_id,
        pconfig,
        registry,
        profile,
    )
    if not est["within_budget"]:
        return JSONResponse(
            status_code=402,
            content={
                "detail": f"Estimated ${est['total_usd']:.2f} would take the spend "
                f"(${est['spent_usd']:.2f}) past the budget (${est['budget_usd']:.2f}). "
                "Raise the budget first.",
                "estimate": est,
            },
        )
    if body.max_cost_usd is not None and est["total_usd"] > body.max_cost_usd * 1.05 + 0.01:
        return JSONResponse(
            status_code=409,
            content={
                "detail": f"The estimate is now ${est['total_usd']:.2f}, above the "
                f"${body.max_cost_usd:.2f} you confirmed.",
                "estimate": est,
            },
        )
    try:
        msvc._no_active_job(session, m)
    except msvc.ConflictError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "job_id": exc.job_id})
    plan = registry.plan(["movie_synthesis"], downstream=False)
    job = create_job(session, m, kind="llm", stages=plan, force=[], profile=profile, priority=1)
    session.commit()
    rows = list(session.scalars(select(StageRun).where(StageRun.job_id == job.id)))
    return {"job": job_summary(job, m, rows, realtime_history(session), pconfig), "estimate": est}


@router.get("/movies/{movie_id}/story")
def story(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    outs = latest_outputs(session, movie_id)
    st = dict(m.story or {})
    chars: list[dict[str, Any]] = [
        {
            "id": c.id,
            "name": c.character_name,
            "story_role": c.story_role,
            "story": c.story,
            "lead_rank": c.lead_rank,
            "screen_time_s": c.screen_time_s,
            "actor": (c.stats or {}).get("actor"),
        }
        for c in session.scalars(select(Character).where(Character.movie_id == movie_id))
        if c.story_role
    ]
    order = {
        r: i
        for i, r in enumerate(
            (
                "hero",
                "heroine",
                "villain",
                "secondary_villain",
                "comic_relief",
                "mentor",
                "family",
                "sidekick",
            )
        )
    }
    chars.sort(key=lambda c: (order.get(str(c["story_role"]), 99), -float(c["screen_time_s"] or 0)))
    return {
        "movie_id": movie_id,
        "stages": {
            k: {"done": k in outs, "metrics": (outs.get(k) or {}).get("metrics")}
            for k in llm_costs.LLM_STAGES
        },
        "characters": chars,
        "roles": st.get("roles") or [],
        "themes": st.get("themes") or [],
        "key_segments": st.get("key_segments") or [],
        "synthesis": st.get("synthesis"),
    }


@router.get("/llm/costs")
def costs(
    days: int = Query(30, ge=1, le=365),
    recent: int = Query(50, ge=0, le=500),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return llm_costs.dashboard(session, days=days, recent=recent)
