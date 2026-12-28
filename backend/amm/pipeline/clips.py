"""The clip version of the stage graph (P27) and which graph a movie runs through.

A Director Studio clip is a `movies` row of kind `clip`. It reuses the film stages, minus the ones
that need a whole film (credits, TMDB, story synthesis, scorecard, social, export), with a few
replaced by a declared version (`amm.stages.clips`). Video and audio-only files have a graph each.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.pipeline.registry import Registry

PROFILE = "clip"


@lru_cache(maxsize=2)
def clip_registry(media: str) -> Registry:
    from amm.pipeline import default_registry
    from amm.stages.clips import AUDIO_GRAPH, VIDEO_GRAPH, adapt

    base = default_registry()
    reg = Registry()
    for item in VIDEO_GRAPH if media == "video" else AUDIO_GRAPH:
        cls, deps = item if isinstance(item, tuple) else (item, None)
        if isinstance(cls, str):
            cls = base.get(cls)
        reg.register(cls if deps is None else adapt(cls, deps))
    return reg


def registry_for(session: Session, movie: Any, base: Registry) -> Registry:
    """`base` for a film, the clip graph of its media for a clip."""
    if movie is None or movie.kind != "clip":
        return base
    from amm.db.models import StudioClip

    media = session.scalar(select(StudioClip.media).where(StudioClip.movie_id == movie.id))
    return clip_registry(media or "video")
