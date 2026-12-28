"""Movie submission, rerun and retry: the logic behind POST /api/movies, `amm analyze`, `amm rerun`.

Submitting validates the path (absolute, exists, readable, a real video per ffprobe), fast-hashes it
for dedup, creates the `movies` row and queues an `analyze` job over every registered stage.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from amm.core.config import Settings
from amm.db.models import Job, Movie, StageRun
from amm.pipeline.clips import registry_for
from amm.pipeline.failures import free_gb
from amm.pipeline.profiles import PROFILE_NAMES, PipelineConfig
from amm.pipeline.queue import active_job, create_job
from amm.pipeline.registry import Registry
from amm.services import formats
from amm.services.media import (
    MediaError,
    NotAVideoError,
    SourcePathError,
    assert_video,
    audio_streams,
    fast_hash,
    ffprobe,
    is_side_track,
    pick_audio_stream,
    probe_duration,
    title_from_path,
    validate_source_path,
)


class SubmitError(ValueError):
    """Invalid input; `field` names the request field (for 422 `loc`)."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


class DuplicateMovieError(Exception):
    def __init__(self, movie: Movie) -> None:
        super().__init__(f"Already in the library as “{movie.title}” (#{movie.id})")
        self.movie_id = movie.id
        self.title = movie.title


class ConflictError(Exception):
    """The request can't be done in the current state (e.g. a job is already active)."""

    def __init__(self, message: str, job_id: int | None = None) -> None:
        super().__init__(message)
        self.job_id = job_id


@dataclass
class Submitted:
    movie: Movie
    job: Job


def disk_need_gb(pconfig: PipelineConfig, profile: str, duration_s: float) -> float:
    """Roughly what an analysis writes (proxy, audio mixes and stems, keyframes, series)."""
    per_min = pconfig.settings.disk_mb_per_min.get(profile, 60.0)
    return per_min * duration_s / 60 / 1024


def check_room(
    settings: Settings, pconfig: PipelineConfig, profile: str, duration_s: float
) -> None:
    need = disk_need_gb(pconfig, profile, duration_s) + pconfig.settings.min_free_gb
    free = free_gb(settings.amm_data_dir)
    if free < need:
        raise SubmitError(
            "disk",
            f"Not enough disk space: this film needs about {need:.1f} GB with the {profile} "
            f"profile and {settings.amm_data_dir} has {free:.1f} GB free",
        )


def open_source(settings: Settings, source_path: str) -> tuple[Path, dict[str, Any]]:
    """The validated path and its ffprobe data, or a SubmitError on `source_path`."""
    try:
        path = validate_source_path(source_path, settings.amm_data_dir)
        probe = ffprobe(path, timeout=30)
        assert_video(probe)
    except NotAVideoError as exc:
        raise SubmitError("source_path", f"Not a video file ({exc})") from exc
    except (SourcePathError, MediaError) as exc:
        raise SubmitError("source_path", str(exc)) from exc
    return path, probe


def inspect_source(
    settings: Settings,
    pconfig: PipelineConfig,
    source_path: str,
    language_hint: str | None = None,
) -> dict[str, Any]:
    """What the Analyze dialog shows before the film is added. Nothing is stored."""
    path, probe = open_source(settings, source_path)
    video = assert_video(probe)
    duration = probe_duration(probe) or 0.0
    picked = pick_audio_stream(probe, language_hint)
    return {
        "title": title_from_path(path)[0],
        "duration_s": duration,
        "width": video.get("width"),
        "height": video.get("height"),
        "audio": [
            {
                "index": s.get("index"),
                "label": formats.audio_label(s) or f"Track {n}",
                "language": s.get("tags", {}).get("language"),
                "channels": s.get("channels"),
                "commentary": is_side_track(s),
            }
            for n, s in enumerate(audio_streams(probe), 1)
        ],
        "picked_audio": picked.get("index") if picked else None,
        "notes": formats.notes(probe, video),
        "disk": {
            "free_gb": round(free_gb(settings.amm_data_dir), 1),
            "need_gb": {p: round(disk_need_gb(pconfig, p, duration) + pconfig.settings.min_free_gb,
                                 1) for p in PROFILE_NAMES},
        },
    }  # fmt: skip


def submit_movie(
    session: Session,
    settings: Settings,
    registry: Registry,
    pconfig: PipelineConfig,
    *,
    source_path: str,
    profile: str = "standard",
    language_hint: str | None = None,
    tmdb_id: int | None = None,
    audio_stream: int | None = None,
) -> Submitted:
    if profile not in PROFILE_NAMES:
        raise SubmitError("profile", "Choose fast, standard or deep")
    path, probe = open_source(settings, source_path)
    if audio_stream is not None and audio_stream not in {
        s.get("index") for s in audio_streams(probe)
    }:
        raise SubmitError("audio_stream", f"This file has no audio track {audio_stream}")

    check_room(settings, pconfig, profile, probe_duration(probe) or 0.0)

    ingest_cfg = pconfig.raw_stage_config("ingest", profile)
    digest = fast_hash(path, int(ingest_cfg["hash_chunk_bytes"]), int(ingest_cfg["hash_chunks"]))
    same_film = select(Movie).where(Movie.file_hash == digest, Movie.kind == "film")
    existing = session.scalars(same_film).first()
    if existing is not None:
        raise DuplicateMovieError(existing)

    title, year = title_from_path(path)
    movie = Movie(
        title=title,
        year=year,
        source_path=str(path),
        file_hash=digest,
        file_size_bytes=path.stat().st_size,
        languages=[language_hint] if language_hint else [],
        tmdb_id=tmdb_id,
        status="queued",
        analysis_profile=profile,
        # read by the ingest stage, which fills in the rest
        codec_info={} if audio_stream is None else {"audio_choice": audio_stream},
    )
    session.add(movie)
    try:
        session.flush()
    except IntegrityError as exc:  # a concurrent submit of the same file won the race
        session.rollback()
        dup = session.scalars(same_film).first()
        if dup is not None:
            raise DuplicateMovieError(dup) from exc
        raise
    job = create_job(session, movie, kind="analyze", stages=registry.names, profile=profile)
    return Submitted(movie, job)


def rerun_stage(
    session: Session,
    registry: Registry,
    movie: Movie,
    stage: str,
    *,
    downstream: bool = False,
    profile: str | None = None,
    refresh_upstream: bool = False,
) -> Job:
    """Force `stage` (and, with downstream, everything that depends on it) to run again.

    Upstream stages that finished before are kept as they are, even when their settings or code
    changed since; missing ones are built. `refresh_upstream` re-runs the stale ones too."""
    registry = registry_for(session, movie, registry)
    if stage not in registry:
        raise SubmitError("stage", f"Unknown stage {stage!r}. Known: {', '.join(registry.names)}")
    _no_active_job(session, movie)
    forced = {stage} | (registry.downstream(stage) if downstream else set())
    plan = registry.plan([stage], downstream=downstream)
    return create_job(
        session,
        movie,
        kind="rerun_stage",
        stages=plan,
        force=registry.order(forced),
        profile=profile,
        priority=1,
        keep_upstream=not refresh_upstream,
    )


def retry_job(session: Session, registry: Registry, job: Job) -> Job:
    """New job with the same plan. Stages that already finished are skipped (resume)."""
    if job.status not in ("failed", "cancelled"):
        raise ConflictError(f"Job #{job.id} is {job.status}; only failed or cancelled jobs retry")
    from amm.services import personas

    if job.kind == personas.JOB_KIND:  # P23 system job: same personas, same date
        if personas.active_job(session) is not None:
            raise ConflictError("A persona rebuild is already queued or running")
        p = job.params or {}
        from datetime import date

        return personas.queue_job(
            session,
            list(p.get("personas") or []),
            as_of=date.fromisoformat(p["as_of"]) if p.get("as_of") else None,
            force=bool(p.get("force")),
            reason=f"retry of job #{job.id}",
        )
    movie = session.get(Movie, job.movie_id) if job.movie_id else None
    if movie is None:
        raise ConflictError("The movie for this job no longer exists")
    registry = registry_for(session, movie, registry)
    _no_active_job(session, movie)
    finished = set(
        session.scalars(
            select(StageRun.stage).where(StageRun.job_id == job.id, StageRun.status == "done")
        )
    )
    stages = [s for s in job.params.get("stages", []) if s in registry]
    force = [s for s in job.params.get("force", []) if s in registry and s not in finished]
    return create_job(
        session,
        movie,
        kind=job.kind,
        stages=stages,
        force=force,
        profile=job.params.get("profile"),
        priority=job.priority,
    )


def _no_active_job(session: Session, movie: Movie) -> None:
    current = active_job(session, movie.id)
    if current is not None:
        raise ConflictError(
            f"“{movie.title}” already has job #{current.id} {current.status}; "
            "wait for it or cancel it first",
            job_id=current.id,
        )


def source_exists(movie: Movie) -> bool:
    return Path(movie.source_path).is_file()
