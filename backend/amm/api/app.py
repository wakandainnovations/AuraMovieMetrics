from __future__ import annotations

from fastapi import FastAPI

from amm import __version__
from amm.api import (
    credits,
    emotion,
    faces,
    health,
    jobs,
    llm,
    movies,
    outlook,
    predictor,
    report,
    scenes,
    scores,
    screening,
    songs,
    speakers,
    timeline,
    transcript,
    validation,
    visual,
)


def create_app() -> FastAPI:
    app = FastAPI(title="AuraMovieMetrics", version=__version__)
    app.include_router(health.router, prefix="/api")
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
    return app


app = create_app()
