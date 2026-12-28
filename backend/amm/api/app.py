from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from amm import __version__
from amm.api import (
    archetypes,
    credits,
    emotion,
    faces,
    health,
    jobs,
    llm,
    movies,
    outlook,
    personas,
    predictor,
    report,
    scenes,
    scores,
    screening,
    setup,
    songs,
    speakers,
    studio,
    timeline,
    transcript,
    validation,
    visual,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """P23: check persona staleness at start-up and then daily (queues a job; workers run it)."""
    from amm.core.config import get_settings

    sched = None
    settings = get_settings()
    if settings.amm_persona_scheduler and settings.sqlalchemy_url:
        from amm.core.db import _session_factory
        from amm.services.personas import DailyScheduler

        sched = DailyScheduler(_session_factory)
        sched.start()
    yield
    if sched is not None:
        sched.shutdown()


def create_app() -> FastAPI:
    app = FastAPI(title="AuraMovieMetrics", version=__version__, lifespan=lifespan)
    app.include_router(health.router, prefix="/api")
    app.include_router(setup.router, prefix="/api")
    app.include_router(movies.router, prefix="/api")
    app.include_router(jobs.router, prefix="/api")
    app.include_router(timeline.router, prefix="/api")
    app.include_router(scenes.router, prefix="/api")
    app.include_router(transcript.router, prefix="/api")
    app.include_router(credits.router, prefix="/api")
    app.include_router(faces.router, prefix="/api")
    app.include_router(speakers.router, prefix="/api")
    app.include_router(emotion.router, prefix="/api")
    app.include_router(visual.router, prefix="/api")
    app.include_router(llm.router, prefix="/api")
    app.include_router(scores.router, prefix="/api")
    app.include_router(songs.router, prefix="/api")
    app.include_router(screening.router, prefix="/api")
    app.include_router(report.router, prefix="/api")
    app.include_router(validation.router, prefix="/api")
    app.include_router(predictor.router, prefix="/api")
    app.include_router(outlook.router, prefix="/api")
    app.include_router(personas.router, prefix="/api")
    app.include_router(archetypes.router, prefix="/api")
    app.include_router(studio.router, prefix="/api")
    return app


app = create_app()
