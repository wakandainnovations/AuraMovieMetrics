"""/api/movies: Library list + facets, analyze (submit), detail, rerun, and media files.

Media is served only from inside `AMM_DATA_DIR/<movie_id>/` (resolved, no dotfiles, no escapes),
with HTTP Range support for video seeking.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import func, literal, nulls_last, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, sessionmaker

from amm.api.deps import get_pipeline, get_registry, get_session, get_sessionmaker
from amm.core.config import Settings, get_settings
from amm.core.storage import UnsafePathError, movie_dir, safe_child
from amm.db.models import Job, Movie, MovieScorecard, StageRun
from amm.pipeline import Registry
from amm.pipeline.profiles import PipelineConfig
from amm.services import movies as svc
from amm.services.jobs import active_summaries, job_summary, realtime_history
from amm.services.main_rating import main_ratings
from amm.services.partial_film import partial

router = APIRouter(tags=["movies"])

MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".vtt": "text/vtt; charset=utf-8",
    ".json": "application/json",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".srt": "application/x-subrip; charset=utf-8",
    ".ass": "text/plain; charset=utf-8",
    ".mks": "video/x-matroska",
}


class AnalyzeBody(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)
    profile: Literal["fast", "standard", "deep"] = "standard"
    language_hint: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")
    tmdb_id: PositiveInt | None = None
    audio_stream: int | None = Field(default=None, ge=0)  # ffprobe stream index


class InspectBody(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)
    language_hint: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")


class RerunBody(BaseModel):
    stage: str
    downstream: bool = False
    # False: finished upstream stages are kept even if their settings changed since
    refresh_upstream: bool = False


def _field_error(field: str, msg: str) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": [{"loc": ["body", field], "msg": msg, "type": "value_error"}]},
    )


def _scorecards() -> Any:
    """Latest scorecard per movie (rating + verdict + top emotions)."""
    return (
        select(
            MovieScorecard.movie_id,
            MovieScorecard.overall_rating.label("rating"),
            MovieScorecard.metrics["verdict"].astext.label("verdict"),
            MovieScorecard.metrics["top_emotions"].label("top_emotions"),
        )
        .ext(distinct_on(MovieScorecard.movie_id))
        .order_by(MovieScorecard.movie_id, MovieScorecard.created_at.desc())
        .subquery()
    )


def _active_progress() -> Any:
    return (
        select(Job.movie_id, func.max(Job.progress).label("progress"))
        .where(Job.status.in_(("queued", "running")))
        .group_by(Job.movie_id)
        .subquery()
    )


def summary(
    m: Movie,
    rating: float | None = None,
    verdict: str | None = None,
    top_emotions: Any = None,
    progress: float | None = None,
    main_rating: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": m.id,
        "title": m.title,
        "original_title": m.original_title,
        "year": m.year,
        "languages": list(m.languages or []),
        "duration_s": m.duration_s,
        "partial": partial(m),
        "status": m.status,
        "analysis_profile": m.analysis_profile,
        "tmdb_id": m.tmdb_id,
        "poster_url": (
            f"/api/images/tmdb/{(m.tmdb or {})['poster_file']}"
            if (m.tmdb or {}).get("poster_file")
            else None
        ),
        "overall_rating": rating,
        "main_rating": main_rating,
        "verdict": verdict,
        "progress": progress if m.status in ("queued", "analyzing") else None,
        "top_emotions": top_emotions if isinstance(top_emotions, list) else [],
        "created_at": m.created_at.isoformat(),
        "updated_at": m.updated_at.isoformat(),
    }


@router.get("/movies")
def list_movies(
    q: str | None = None,
    status_: Literal["new", "queued", "analyzing", "analyzed", "failed"] | None = Query(
        None, alias="status"
    ),
    language: str | None = None,
    year: int | None = None,
    sort: Literal["recent", "title", "year", "rating", "runtime"] = "recent",
    order: Literal["asc", "desc"] | None = None,
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
) -> dict[str, Any]:
    card, active = _scorecards(), _active_progress()
    stmt = (
        select(Movie, card.c.rating, card.c.verdict, card.c.top_emotions, active.c.progress)
        .outerjoin(card, card.c.movie_id == Movie.id)
        .outerjoin(active, active.c.movie_id == Movie.id)
        .where(Movie.kind == "film")
    )
    if q and q.strip():
        pat = f"%{q.strip()}%"
        stmt = stmt.where(or_(Movie.title.ilike(pat), Movie.original_title.ilike(pat)))
    if status_:
        stmt = stmt.where(Movie.status == status_)
    if language:
        stmt = stmt.where(literal(language) == func.any(Movie.languages))
    if year:
        stmt = stmt.where(Movie.year == year)
    keys: dict[str, Any] = {
        "recent": Movie.created_at,
        "title": func.lower(Movie.title),
        "year": Movie.year,
        "rating": Movie.id,  # sorted below: the main-language rating is not a column
        "runtime": Movie.duration_s,
    }
    direction = order or ("asc" if sort == "title" else "desc")
    key = keys[sort]
    stmt = stmt.order_by(nulls_last(key.asc() if direction == "asc" else key.desc()), Movie.id)
    rows = session.execute(stmt).all()
    main = main_ratings(session, sf, [row[0] for row in rows])
    items = [summary(m, r, v, e, p, main.get(m.id)) for m, r, v, e, p in rows]
    if sort == "rating":  # what the Library shows; films without a rating come last
        sign = 1 if direction == "asc" else -1

        def by_rating(x: dict[str, Any]) -> tuple[bool, float, int]:
            v = x["main_rating"]["value"] if x["main_rating"] else x["overall_rating"]
            return (v is None, sign * (v or 0.0), x["id"])

        items.sort(key=by_rating)
    langs = session.scalars(
        select(func.unnest(Movie.languages)).where(Movie.kind == "film").distinct()
    ).all()
    years = session.scalars(
        select(Movie.year).where(Movie.year.is_not(None), Movie.kind == "film").distinct()
    ).all()
    return {
        "items": items,
        "total": len(items),
        "facets": {
            "languages": sorted(x for x in langs if x),
            "years": sorted((y for y in years if y is not None), reverse=True),
        },
    }


@router.post("/movies", status_code=status.HTTP_201_CREATED, response_model=None)
def analyze_movie(
    body: AnalyzeBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    try:
        sub = svc.submit_movie(
            session,
            settings,
            registry,
            pconfig,
            source_path=body.source_path,
            profile=body.profile,
            language_hint=body.language_hint,
            tmdb_id=body.tmdb_id,
            audio_stream=body.audio_stream,
        )
    except svc.SubmitError as exc:
        return _field_error(exc.field, exc.message)
    except svc.DuplicateMovieError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "movie_id": exc.movie_id},
        )
    session.commit()
    rows = list(session.scalars(select(StageRun).where(StageRun.job_id == sub.job.id)))
    return {
        "movie": summary(sub.movie, progress=0.0),
        "job": job_summary(sub.job, sub.movie, rows, realtime_history(session), pconfig),
    }


@router.post("/movies/inspect", response_model=None)
def inspect_movie(
    body: InspectBody,
    settings: Settings = Depends(get_settings),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    """Look at a file before adding it: audio tracks, anything unusual, disk space."""
    try:
        return svc.inspect_source(settings, pconfig, body.source_path, body.language_hint)
    except svc.SubmitError as exc:
        return _field_error(exc.field, exc.message)


def _get_movie(session: Session, movie_id: int) -> Movie:
    m = session.get(Movie, movie_id)
    if m is None:
        raise HTTPException(status_code=404, detail=f"Movie {movie_id} not found")
    return m


def latest_outputs(session: Session, movie_id: int) -> dict[str, dict[str, Any]]:
    """Outputs of the latest successful (done/skipped) run of each stage."""
    rows = session.scalars(
        select(StageRun)
        .where(StageRun.movie_id == movie_id, StageRun.status.in_(("done", "skipped")))
        .order_by(StageRun.stage, StageRun.finished_at.desc().nulls_last(), StageRun.id.desc())
        .ext(distinct_on(StageRun.stage))
    )
    return {r.stage: dict(r.outputs or {}) for r in rows}


def media_view(
    settings: Settings, movie_id: int, outs: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    base = movie_dir(settings.amm_data_dir, movie_id)
    prefix = f"/api/movies/{movie_id}/media/"

    def url(rel: str | None) -> str | None:
        return prefix + rel if rel and (base / rel).is_file() else None

    proxy, thumbs = outs.get("proxy", {}), outs.get("thumbnails", {})
    audio, wave, ing = outs.get("audio", {}), outs.get("waveform", {}), outs.get("ingest", {})
    return {
        "proxy": url(proxy.get("proxy")),
        "proxy_info": {k: proxy.get(k) for k in ("width", "height", "fps", "encoder", "bytes")}
        if proxy
        else None,
        "thumbnails_vtt": url(thumbs.get("vtt")),
        "thumbnails": {
            k: thumbs.get(k) for k in ("count", "interval_s", "tile_width", "tile_height")
        }
        if thumbs
        else None,
        "waveform": [{**lvl, "url": url(lvl.get("file"))} for lvl in wave.get("levels", [])],
        "audio": {
            "mono_16k": url(audio.get("mono_16k")),
            "stereo_44k": url(audio.get("stereo_44k")),
        },
        "stems": stems_view(outs, url),
        "subtitles": [
            {
                "language": s.get("language"),
                "title": s.get("title"),
                "kind": s.get("kind"),
                "default": s.get("default"),
                "forced": s.get("forced"),
                "url": url(s.get("vtt")),
            }
            for s in ing.get("subtitles", [])
        ],
        "chapters": ing.get("chapters", []),
    }


STEM_ORDER = ("dialogue", "music", "vocals", "drums", "bass", "other")


def stems_view(outs: dict[str, dict[str, Any]], url: Any) -> dict[str, Any] | None:
    """Servable stems (audio_separation + the dialogue stem from audio_segmentation), FLAC."""
    sep, seg = outs.get("audio_separation", {}), outs.get("audio_segmentation", {})
    files = {**(sep.get("stems") or {}), **(seg.get("stems") or {})}
    items = [{"name": n, "url": u} for n in STEM_ORDER if (u := url(files.get(n))) is not None]
    if not items:
        return None
    return {
        "sample_rate": sep.get("sample_rate"),
        "model": sep.get("model"),
        "approximate": bool(sep.get("approximate")),
        "items": items,
    }


@router.get("/movies/{movie_id}")
def get_movie(
    movie_id: int,
    session: Session = Depends(get_session),
    sf: sessionmaker[Session] = Depends(get_sessionmaker),
    settings: Settings = Depends(get_settings),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    card, active = _scorecards(), _active_progress()
    rating, verdict, emotions, progress = session.execute(
        select(card.c.rating, card.c.verdict, card.c.top_emotions, active.c.progress)
        .select_from(Movie)
        .outerjoin(card, card.c.movie_id == Movie.id)
        .outerjoin(active, active.c.movie_id == Movie.id)
        .where(Movie.id == movie_id)
    ).one()
    main = main_ratings(session, sf, [m]).get(m.id)
    jobs = active_summaries(session, pconfig, status="all", movie_id=movie_id, limit=10)
    outs = latest_outputs(session, movie_id)
    return {
        **summary(m, rating, verdict, emotions, progress, main),
        "source_path": m.source_path,
        "source_available": svc.source_exists(m),
        "file_size_bytes": m.file_size_bytes,
        "fps": m.fps,
        "width": m.width,
        "height": m.height,
        "codec_info": m.codec_info,
        "jobs": jobs,
        "latest_job_id": jobs[0]["id"] if jobs else None,
        "stages": {k: {"done": True} for k in outs},
        "media": media_view(settings, movie_id, outs),
    }


@router.post("/movies/{movie_id}/rerun", status_code=status.HTTP_201_CREATED, response_model=None)
def rerun(
    movie_id: int,
    body: RerunBody,
    session: Session = Depends(get_session),
    registry: Registry = Depends(get_registry),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    m = _get_movie(session, movie_id)
    try:
        job = svc.rerun_stage(
            session,
            registry,
            m,
            body.stage,
            downstream=body.downstream,
            refresh_upstream=body.refresh_upstream,
        )
    except svc.SubmitError as exc:
        return _field_error(exc.field, exc.message)
    except svc.ConflictError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "job_id": exc.job_id})
    session.commit()
    rows = list(session.scalars(select(StageRun).where(StageRun.job_id == job.id)))
    return job_summary(job, m, rows, realtime_history(session), pconfig)


@router.api_route("/movies/{movie_id}/media/{rel_path:path}", methods=["GET", "HEAD"])
def media(
    movie_id: int,
    rel_path: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    _get_movie(session, movie_id)
    if any(part.startswith(".") for part in Path(rel_path).parts):
        raise HTTPException(status_code=404, detail="Not found")
    base = movie_dir(settings.amm_data_dir, movie_id)
    try:
        target = safe_child(base, rel_path)
        # the data dir itself must also stay inside AMM_DATA_DIR (paranoia for symlinked dirs)
        safe_child(settings.amm_data_dir, target.relative_to(settings.amm_data_dir.resolve()))
    except (UnsafePathError, ValueError):
        raise HTTPException(status_code=404, detail="Not found") from None
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        target,
        media_type=MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "no-cache"},
    )
