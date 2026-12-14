from __future__ import annotations

from fastapi import FastAPI

from amm import __version__
from amm.api import health


def create_app() -> FastAPI:
    app = FastAPI(title="AuraMovieMetrics", version=__version__)
    app.include_router(health.router, prefix="/api")
    return app


app = create_app()
