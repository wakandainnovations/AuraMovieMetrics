"""Core tables (PLAN.md §3). JSONB holds evolving detail; dense per-frame series live in parquet
and are indexed by `metric_series`. Every score column is JSONB so it can carry its inputs and a
short rationale (explainability rule)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from amm.db.base import Base, TimestampMixin
from amm.db.types import Embedding


def _movie_fk() -> Mapped[int]:
    return mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), index=True, nullable=False
    )


class Movie(Base, TimestampMixin):
    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    original_title: Mapped[str | None] = mapped_column(Text)
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(16)), server_default="{}")
    year: Mapped[int | None] = mapped_column(Integer)
    source_path: Mapped[str] = mapped_column(Text)  # read only; never modified
    file_hash: Mapped[str | None] = mapped_column(String(128))
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    duration_s: Mapped[float | None] = mapped_column(Float)
    fps: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    codec_info: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    tmdb_id: Mapped[int | None] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(32), server_default="new")
    analysis_profile: Mapped[str] = mapped_column(String(16), server_default="standard")
    # TMDB details (P08): poster/backdrop paths + cached files, genres, keywords, release date…
    tmdb: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P13: LLM spend cap (None = models.yaml default) and the story: roles, key segments, synthesis
    llm_budget_usd: Mapped[float | None] = mapped_column(Float)
    story: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P18: the AuraSocialMediaService match (tracked_release / managed_entity ids, method,
    # confidence, candidates; `manual` when a person picked it)
    social: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P27: film (the library) | clip (a Director Studio take, song or cue, see StudioClip). Queries
    # over "every film" must filter on it: a clip is never a film.
    kind: Mapped[str] = mapped_column(String(8), server_default="film", index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Dedup: one film per source file content (fast hash, see amm.services.media.fast_hash).
    __table_args__ = (
        Index(
            "uq_movies_file_hash",
            "file_hash",
            unique=True,
            postgresql_where=text("file_hash IS NOT NULL AND kind = 'film'"),
        ),
    )


class Job(Base, TimestampMixin):
    """Postgres-backed queue: workers claim with SELECT … FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32))  # analyze | rerun_stage | export | studio
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, server_default="0")
    params: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    worker_id: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, server_default="false")

    __table_args__ = (Index("ix_jobs_status_priority", "status", "priority", "id"),)


class StageRun(Base, TimestampMixin):
    __tablename__ = "stage_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="SET NULL"), index=True
    )
    movie_id: Mapped[int] = _movie_fk()
    stage: Mapped[str] = mapped_column(String(64))
    stage_version: Mapped[str] = mapped_column(String(32))
    config_hash: Mapped[str] = mapped_column(String(64))
    # pending | waiting | running | done | skipped | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    message: Mapped[str | None] = mapped_column(Text)  # latest progress note
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # runtime, memory…
    outputs: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (
        Index("ix_stage_runs_movie_stage", "movie_id", "stage"),
        UniqueConstraint("job_id", "stage"),
    )


class JobEvent(Base, TimestampMixin):
    """Append-only job log (log lines + stage transitions), streamed over SSE by id."""

    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16))  # log | stage | job
    level: Mapped[str] = mapped_column(String(8), server_default="info")
    stage: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (Index("ix_job_events_job_id_id", "job_id", "id"),)


class Shot(Base):
    __tablename__ = "shots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    idx: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    keyframes: Mapped[list[float]] = mapped_column(ARRAY(Float), server_default="{}")
    shot_type: Mapped[str | None] = mapped_column(String(32))
    camera_motion: Mapped[str | None] = mapped_column(String(32))
    motion_energy: Mapped[float | None] = mapped_column(Float)
    brightness: Mapped[float | None] = mapped_column(Float)
    saturation: Mapped[float | None] = mapped_column(Float)
    color_palette: Mapped[list[Any]] = mapped_column(server_default="[]")
    aesthetic_score: Mapped[float | None] = mapped_column(Float)
    clip_tags: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P05: how the shot begins (start | cut | dissolve | fade), the transition's length, the
    # detector's confidence for that boundary, Laplacian sharpness, keyframe images
    # [{kind, t, jpg, webp}] and basic stats (luma/saturation mean+std, dark/text fractions…)
    transition_in: Mapped[str | None] = mapped_column(String(16))
    transition_s: Mapped[float | None] = mapped_column(Float)
    boundary_confidence: Mapped[float | None] = mapped_column(Float)
    sharpness: Mapped[float | None] = mapped_column(Float)
    keyframe_files: Mapped[list[Any]] = mapped_column(server_default="[]")
    stats: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P12: scale, angle, camera motion, colour, lighting, composition, aesthetics, slow-mo and
    # hero-shot scores, each with its inputs and rationale (stage `cinematography`)
    cinematography: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (UniqueConstraint("movie_id", "idx"),)


class Scene(Base):
    __tablename__ = "scenes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    idx: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    shot_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), server_default="{}")
    location: Mapped[str | None] = mapped_column(Text)
    time_of_day: Mapped[str | None] = mapped_column(String(32))
    scene_types: Mapped[list[Any]] = mapped_column(server_default="[]")  # [{type, confidence}]
    genre_mix: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    summary: Mapped[str | None] = mapped_column(Text)
    llm_analysis: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    expressed_emotion: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    audience_emotion: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    engagement: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    scores: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    human_feedback: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P05: confidence of the boundary that starts this scene, its signals + rationale, who made
    # it (auto | refined | human), and the region it lies in (opening_credits, end_credits…)
    confidence: Mapped[float | None] = mapped_column(Float)
    boundary: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    source: Mapped[str] = mapped_column(String(16), server_default="auto")
    region: Mapped[str | None] = mapped_column(String(32))
    # P12: tags, palette, grading consistency, cut rate, shot-scale mix, visual mood
    visual: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (UniqueConstraint("movie_id", "idx"),)


class Region(Base):
    """Marked stretches of the film: opening_credits, title_card, end_credits (P05; P08 reads
    them for credits OCR)."""

    __tablename__ = "regions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    kind: Mapped[str] = mapped_column(String(32))
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16), server_default="auto")
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Person(Base, TimestampMixin):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(Text, index=True)
    known_for: Mapped[str | None] = mapped_column(String(64))
    profile_path: Mapped[str | None] = mapped_column(Text)
    popularity: Mapped[float | None] = mapped_column(Float)
    track_record: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P08: native-script name, aliases (TMDB also_known_as + OCR variants), cached photo, gender
    original_name: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")


class Credit(Base):
    __tablename__ = "credits"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    person_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="SET NULL"), index=True
    )
    raw_name: Mapped[str | None] = mapped_column(Text)  # as read from OCR, before resolution
    role: Mapped[str] = mapped_column(String(48))
    character: Mapped[str | None] = mapped_column(Text)
    billing_order: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16))  # ocr | tmdb | manual
    confidence: Mapped[float | None] = mapped_column(Float)
    # P08: every source that supports the credit, a review status, the role's department and the
    # evidence (OCR lines + timecodes, TMDB credit id, match scores, conflicts, rationale)
    sources: Mapped[list[str]] = mapped_column(ARRAY(String(16)), server_default="{}")
    status: Mapped[str] = mapped_column(String(16), server_default="auto")
    department: Mapped[str | None] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (Index("ix_credits_movie_role", "movie_id", "role"),)


class Character(Base):
    __tablename__ = "characters"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    cluster_id: Mapped[int | None] = mapped_column(Integer)
    person_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="SET NULL"), index=True
    )
    character_name: Mapped[str | None] = mapped_column(Text)
    screen_time_s: Mapped[float] = mapped_column(Float, server_default="0")
    is_lead: Mapped[bool] = mapped_column(Boolean, server_default="false")
    lead_rank: Mapped[int | None] = mapped_column(Integer)
    first_appearance_s: Mapped[float | None] = mapped_column(Float)
    stats: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P13: story role (hero / heroine / villain / comic_relief…) with confidence + rationale
    story_role: Mapped[str | None] = mapped_column(String(32))
    story: Mapped[dict[str, Any]] = mapped_column(server_default="{}")


class FaceTrack(Base):
    __tablename__ = "face_tracks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    track_id: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    cluster_id: Mapped[int | None] = mapped_column(Integer, index=True)
    person_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="SET NULL"), index=True
    )
    character_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("characters.id", ondelete="SET NULL")
    )
    embedding: Mapped[list[float] | None] = mapped_column(Embedding)
    bbox_series_path: Mapped[str | None] = mapped_column(Text)
    quality: Mapped[float | None] = mapped_column(Float)
    # P09: the shot the track lies in, its detection count, and detail (thumb, best face time and
    # box, max quality, embedded faces, mean face height)
    shot_idx: Mapped[int | None] = mapped_column(Integer)
    n_dets: Mapped[int] = mapped_column(Integer, server_default="0")
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (
        UniqueConstraint("movie_id", "track_id"),
        Index("ix_face_tracks_movie_start", "movie_id", "start_s"),
        Index("ix_face_tracks_movie_character", "movie_id", "character_id"),
    )


class Utterance(Base):
    __tablename__ = "utterances"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    speaker_cluster: Mapped[str | None] = mapped_column(String(32))
    person_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="SET NULL")
    )
    character: Mapped[str | None] = mapped_column(Text)
    text_original: Mapped[str] = mapped_column(Text)
    text_en: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(16))
    words: Mapped[list[Any]] = mapped_column(server_default="[]")
    speech_emotion: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    prosody: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    text_emotion: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    impact: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P07
    idx: Mapped[int] = mapped_column(Integer, server_default="0")
    kind: Mapped[str] = mapped_column(String(16), server_default="dialogue")  # dialogue | lyrics
    text_roman: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), server_default="asr")  # asr | subtitle
    confidence: Mapped[float | None] = mapped_column(Float)
    overlap: Mapped[bool] = mapped_column(Boolean, server_default="false")
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (
        Index("ix_utterances_movie_start", "movie_id", "start_s"),
        Index("ix_utterances_movie_kind_start", "movie_id", "kind", "start_s"),
    )


class Song(Base):
    __tablename__ = "songs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    title: Mapped[str | None] = mapped_column(Text)
    singers: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    lyricist: Mapped[str | None] = mapped_column(Text)
    composer: Mapped[str | None] = mapped_column(Text)
    song_type: Mapped[str | None] = mapped_column(String(32))
    audio_features: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    lyrics: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    video_features: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    scores: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    # P15 (migration 0011)
    idx: Mapped[int | None] = mapped_column(Integer)
    presentation: Mapped[str | None] = mapped_column(String(16))  # performance|background|mixed
    confidence: Mapped[float | None] = mapped_column(Float)
    sources: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # field → source
    placement: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # evidence + rationale

    __table_args__ = (Index("ix_songs_movie_start", "movie_id", "start_s"),)


class AudioEvent(Base):
    __tablename__ = "audio_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(64))  # curated category id (taxonomy/audio.yaml)
    confidence: Mapped[float] = mapped_column(Float)
    source: Mapped[str | None] = mapped_column(String(16))  # mix | music | both
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (Index("ix_audio_events_movie_start", "movie_id", "start_s"),)


class AudioSegment(Base):
    """One run of a single audio class: speech, singing, music, speech_over_music, effects or
    silence (P06 `audio_segmentation`)."""

    __tablename__ = "audio_segments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Float)
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (Index("ix_audio_segments_movie_start", "movie_id", "start_s"),)


class BgmCue(Base):
    __tablename__ = "bgm_cues"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    theme_id: Mapped[int | None] = mapped_column(Integer)
    associated_character_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("characters.id", ondelete="SET NULL")
    )
    theme_role: Mapped[str | None] = mapped_column(String(32))  # hero / villain / romance…
    energy: Mapped[float | None] = mapped_column(Float)
    mood: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    confidence: Mapped[float | None] = mapped_column(Float)  # how well the cue fits its theme
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # drops, rationale…

    __table_args__ = (Index("ix_bgm_cues_movie_start", "movie_id", "start_s"),)


class MetricSeries(Base, TimestampMixin):
    __tablename__ = "metric_series"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    series_key: Mapped[str] = mapped_column(String(96))
    resolution_hz: Mapped[float] = mapped_column(Float)
    parquet_path: Mapped[str] = mapped_column(Text)
    stage_version: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (UniqueConstraint("movie_id", "series_key"),)


class MovieScorecard(Base, TimestampMixin):
    __tablename__ = "movie_scorecards"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    version: Mapped[str] = mapped_column(String(32))
    metrics: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    segment_rubrics: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    overall_rating: Mapped[float | None] = mapped_column(Float)
    rationale: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("movie_id", "version"),)


class RatingTruth(Base, TimestampMixin):
    """A film's real audience rating (P22), entered by a user: the target the rating outlook is
    calibrated to. AuraPredictor's rating_10 and TMDB's vote average are read live instead."""

    __tablename__ = "rating_truths"

    movie_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True
    )
    imdb_rating: Mapped[float | None] = mapped_column(Float)
    imdb_votes: Mapped[int | None] = mapped_column(Integer)
    imdb_id: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PredictorFeatures(Base, TimestampMixin):
    """One movie's AuraPredictor features for one schema version (P19 `predictor_export`):
    `features` is the flat record (taxonomy/predictor.yaml), `provenance` its source stage and
    rationale per key, `validation` the schema check, `prediction` the last AuraPredictor call.
    The view `predictor_features_flat` has one row per movie and feature."""

    __tablename__ = "predictor_features"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    schema_version: Mapped[str] = mapped_column(String(32))
    features: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    stage_version: Mapped[str | None] = mapped_column(String(32))
    provenance: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    validation: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    prediction: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (UniqueConstraint("movie_id", "schema_version"),)


class PredictorSceneFeatures(Base, TimestampMixin):
    __tablename__ = "predictor_scene_features"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    schema_version: Mapped[str] = mapped_column(String(32))
    scene_idx: Mapped[int] = mapped_column(Integer)
    features: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (UniqueConstraint("movie_id", "schema_version", "scene_idx"),)


class PredictorSongFeatures(Base, TimestampMixin):
    __tablename__ = "predictor_song_features"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    schema_version: Mapped[str] = mapped_column(String(32))
    song_idx: Mapped[int] = mapped_column(Integer)
    features: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (UniqueConstraint("movie_id", "schema_version", "song_idx"),)


class PredictorFeatureCatalog(Base):
    """predictor.yaml as rows, per schema version: what each feature in the flat view means."""

    __tablename__ = "predictor_feature_catalog"

    schema_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    level: Mapped[str] = mapped_column(String(8), primary_key=True)
    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    feature_group: Mapped[str] = mapped_column(String(32))
    type: Mapped[str] = mapped_column(String(16))
    unit: Mapped[str | None] = mapped_column(Text)
    range_min: Mapped[float | None] = mapped_column(Float)
    range_max: Mapped[float | None] = mapped_column(Float)
    availability: Mapped[str] = mapped_column(String(8))
    source_stage: Mapped[str] = mapped_column(String(48))
    aura_name: Mapped[str | None] = mapped_column(String(96))
    definition: Mapped[str] = mapped_column(Text)


class SocialPost(Base, TimestampMixin):
    """A snapshot of one read-only AuraSocialMediaService post used for a movie (P18): the text
    excerpt, engagement, the sentiment and emotion mix we derived, and its reception weight."""

    __tablename__ = "social_posts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), nullable=False
    )
    source_table: Mapped[str] = mapped_column(String(48))  # x_posts, youtube_comments, …
    source_post_id: Mapped[str] = mapped_column(String(160))
    platform: Mapped[str] = mapped_column(String(16))  # x | instagram | reddit | youtube
    kind: Mapped[str] = mapped_column(String(16))  # post | comment | video | feedback
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)
    permalink: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(16))
    intent: Mapped[str | None] = mapped_column(String(32))  # organic_opinion, official_promo…
    aspect: Mapped[str | None] = mapped_column(String(32))  # mentions.review_aspect_category
    weight: Mapped[float] = mapped_column(Float, server_default="1")  # reception weight
    eng_weight: Mapped[float] = mapped_column(Float, server_default="1")  # engagement weight
    engagement: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    sentiment: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    emotions: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "movie_id",
            "source_table",
            "source_post_id",
            name="uq_social_posts_movie_id_source_table_source_post_id",
        ),
        Index("ix_social_posts_movie_posted", "movie_id", "posted_at"),
    )


class SocialLink(Base, TimestampMixin):
    """Links a post in a read-only AuraSocialMediaService table to one of our targets.
    `target_key` is the target id as text, or a segment key (first_half, climax, songs…)."""

    __tablename__ = "social_links"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    post_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("social_posts.id", ondelete="CASCADE")
    )
    source_table: Mapped[str] = mapped_column(String(48))  # x_posts, youtube_comments, …
    source_post_id: Mapped[str] = mapped_column(String(160))
    # movie | segment | scene | song | character | utterance
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    target_key: Mapped[str | None] = mapped_column(String(64))
    link_method: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Float)
    sentiment: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # link-level
    evidence: Mapped[dict[str, Any]] = mapped_column(server_default="{}")

    __table_args__ = (
        UniqueConstraint(
            "movie_id",
            "source_table",
            "source_post_id",
            "target_type",
            "target_key",
            name="uq_social_links_post_target",
        ),
        Index("ix_social_links_target", "movie_id", "target_type", "target_id"),
        Index("ix_social_links_post", "post_id"),
    )


class ValidationResult(Base, TimestampMixin):
    """Predicted vs observed for one target and metric (P18 `social_validation`)."""

    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    target_key: Mapped[str | None] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(Text)
    metric: Mapped[str] = mapped_column(String(64))
    predicted: Mapped[float | None] = mapped_column(Float)
    observed: Mapped[float | None] = mapped_column(Float)
    n_posts: Mapped[int] = mapped_column(Integer, server_default="0")
    details: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    model_version: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index("ix_validation_results_movie_target", "movie_id", "target_type", "metric"),
    )


class ModelVersion(Base, TimestampMixin):
    """A version of the tuned weights (P18 tuner): proposed → active → retired. `baseline` holds
    the YAML values at fit time and `report` the before/after metrics."""

    __tablename__ = "model_versions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    version: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), server_default="proposed")
    weights: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    baseline: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    report: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    n_samples: Mapped[int] = mapped_column(Integer, server_default="0")
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("version", name="uq_model_versions_version"),)


class Annotation(Base, TimestampMixin):
    """Human corrections; ground truth for calibration."""

    __tablename__ = "annotations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = _movie_fk()
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    at_s: Mapped[float | None] = mapped_column(Float)
    field: Mapped[str] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(16))  # confirm | correct
    old_value: Mapped[dict[str, Any] | None] = mapped_column()
    new_value: Mapped[dict[str, Any] | None] = mapped_column()
    note: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(64))


class Benchmark(Base, TimestampMixin):
    """An analysed movie marked as a reference for rubric targets and novelty (P14). `label` is
    hit | average | flop | unknown, from AuraPredictor's box-office data (`source`
    aurapredictor) or set by hand (`manual`); `outcome` keeps what it was derived from."""

    __tablename__ = "benchmarks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    note: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")

    __table_args__ = (UniqueConstraint("movie_id"),)


class LlmCall(Base, TimestampMixin):
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str | None] = mapped_column(String(64))
    prompt_hash: Mapped[str] = mapped_column(String(64), index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 6, asdecimal=False), server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cached: Mapped[bool] = mapped_column(Boolean, server_default="false")
    error: Mapped[str | None] = mapped_column(Text)
    # P13
    stage: Mapped[str | None] = mapped_column(String(64))
    images: Mapped[int] = mapped_column(Integer, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, server_default="0")

    __table_args__ = (Index("ix_llm_calls_created_at", "created_at"),)


class WhistleScore(Base):
    """The latest audience score of a film on whistle-site, in percent (services/whistle.py): the
    target every rating is judged against. Null until enough people have posted."""

    __tablename__ = "whistle_scores"

    slug: Mapped[str] = mapped_column(String(160), primary_key=True)
    aura_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    aura_name: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    aka: Mapped[list[Any]] = mapped_column(server_default="[]")
    language: Mapped[str] = mapped_column(String(32))
    release_date: Mapped[date | None] = mapped_column(Date)
    score: Mapped[float | None] = mapped_column(Float)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ALL_TABLES = sorted(Base.metadata.tables)


class PersonaVersion(Base, TimestampMixin):
    """One immutable build of an audience persona (P23): its traits for the 3-year window ending
    `as_of`. A ready row is never edited (a DB trigger refuses it); a rebuild adds a new row and
    records its `diff` from the previous ready one."""

    __tablename__ = "persona_versions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    persona_id: Mapped[str] = mapped_column(String(32), index=True)
    version: Mapped[str] = mapped_column(String(32))  # e.g. 2026-12, 2026-12.2 (forced)
    taxonomy_version: Mapped[str] = mapped_column(String(16))
    as_of: Mapped[date] = mapped_column(Date)
    window_start: Mapped[date] = mapped_column(Date)
    window_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), server_default="building")
    traits: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    coverage: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    input_hashes: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    diff: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    error: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[int | None] = mapped_column(BigInteger)
    built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("persona_id", "version", name="uq_persona_versions_persona_id"),
    )


class FilmArchetypes(Base):
    """One film's archetypes under one taxonomy version (P24): the tagging cache. `film_key` is
    AuraPredictor's film id for a historical film, `movie:<id>` for a film we analysed."""

    __tablename__ = "film_archetypes"

    film_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    taxonomy_version: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(16))  # metadata | analysis
    movie_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), index=True
    )
    tmdb_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(Date)
    language: Mapped[str | None] = mapped_column(String(32))
    # [{id, weight, confidence, reason}], highest weight first; [] = tagged, nothing fits
    archetypes: Mapped[list[Any]] = mapped_column(server_default="[]")
    evidence: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    model: Mapped[str | None] = mapped_column(String(64))
    cost_usd: Mapped[float] = mapped_column(Float, server_default="0")
    tagged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ArchetypeOverride(Base):
    """A person's correction of a film's archetypes (P24). Wins over every tag, in every
    taxonomy version."""

    __tablename__ = "archetype_overrides"

    film_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE")
    )
    archetypes: Mapped[list[Any]] = mapped_column(server_default="[]")
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PersonaPostSignal(Base):
    """What a persona build derived from one post's text, captured while the text existed (P23).
    AuraSocialMediaService deletes post text after 28 days but keeps its labels and metadata, so
    the text-derived signals are kept here. Never the text itself."""

    __tablename__ = "persona_post_signals"

    uid: Mapped[str] = mapped_column(String(200), primary_key=True)  # platform:post_id
    platform: Mapped[str] = mapped_column(String(16))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), index=True)
    entity: Mapped[str | None] = mapped_column(Text)
    extractor: Mapped[str] = mapped_column(String(32))  # hash of the rules that made it
    words: Mapped[int] = mapped_column(Integer, server_default="0")
    text_polarity: Mapped[float | None] = mapped_column(Float)  # lexicon, when unlabelled
    people: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # {name: how}
    kw: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # themes, emotions, rules
    tags: Mapped[dict[str, Any]] = mapped_column(server_default="{}")  # LLM tags
    burst: Mapped[dict[str, Any] | None] = mapped_column()  # {key, target, direction, low}
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PersonaRating(Base):
    """A film's rating under one audience persona (P25), with everything it was computed from.
    One row per set of inputs: a new persona version, model, scorecard or taxonomy adds a row."""

    __tablename__ = "persona_ratings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("movies.id", ondelete="CASCADE"))
    persona_id: Mapped[str] = mapped_column(String(32))
    persona_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("persona_versions.id", ondelete="SET NULL")
    )
    model_version: Mapped[str | None] = mapped_column(String(48))
    taxonomy_version: Mapped[str] = mapped_column(String(16))
    before: Mapped[date | None] = mapped_column(Date)  # traits cut at this date; null = newest
    inputs_hash: Mapped[str] = mapped_column(String(64))
    rating: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    result: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    inputs: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("movie_id", "persona_id", "inputs_hash", name="uq_persona_ratings_inputs"),
    )


class PersonaPrediction(Base, TimestampMixin):
    """A persona's rating of a film, frozen before its release (P26). A DB trigger refuses every
    update and delete, so ids of other tables are plain numbers, not foreign keys. A film predicted
    again by a later persona version gets another row; the track record counts the last one."""

    __tablename__ = "persona_predictions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    persona_id: Mapped[str] = mapped_column(String(32), index=True)
    persona_version_id: Mapped[int] = mapped_column(BigInteger)
    persona_version: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str | None] = mapped_column(String(48))
    taxonomy_version: Mapped[str] = mapped_column(String(16))
    film_key: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text)
    entity: Mapped[str | None] = mapped_column(Text)  # its name in tracked_releases
    language: Mapped[str] = mapped_column(String(32))
    release_date: Mapped[date] = mapped_column(Date)  # as announced then
    movie_id: Mapped[int | None] = mapped_column(BigInteger)
    watched: Mapped[bool] = mapped_column(Boolean)  # we had analysed it: craft is in the terms
    rating: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    # the audience's average Whistle on that day: the naive guess to beat
    baseline: Mapped[float | None] = mapped_column(Float)
    segments: Mapped[list[Any]] = mapped_column(server_default="[]")
    terms: Mapped[list[Any]] = mapped_column(server_default="[]")
    inputs: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    inputs_hash: Mapped[str] = mapped_column(String(64))
    predicted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint(
            "persona_id", "film_key", "inputs_hash", name="uq_persona_predictions_inputs"
        ),
    )


class PersonaPredictionScore(Base):
    """What a predicted film's Whistle turned out to be, out of 10 (P26). Whistle keeps moving as
    people post, so `actual` follows it daily; `first_actual` is the first one seen."""

    __tablename__ = "persona_prediction_scores"

    prediction_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("persona_predictions.id"), primary_key=True
    )
    slug: Mapped[str] = mapped_column(String(160))
    release_date: Mapped[date] = mapped_column(Date)
    first_actual: Mapped[float] = mapped_column(Float)
    actual: Mapped[float] = mapped_column(Float)
    error: Mapped[float] = mapped_column(Float)  # predicted - actual
    covered: Mapped[bool] = mapped_column(Boolean)  # the interval held it
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutcomeObservation(Base, TimestampMixin):
    """What an audience source said about a film on one day (P26d). Whistle and the feedback
    summaries only hold their latest value, so the history is kept here. Labels, never inputs."""

    __tablename__ = "outcome_observations"

    source: Mapped[str] = mapped_column(String(16), primary_key=True)  # whistle | feedback
    # the Whistle slug, or AuraSocialMediaService's managed_entity_id
    film_ref: Mapped[str] = mapped_column(String(160), primary_key=True)
    metric: Mapped[str] = mapped_column(String(48), primary_key=True)  # score, or an aspect
    observed_on: Mapped[date] = mapped_column(Date, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column(Float)  # percent, or net liking -1..1
    n: Mapped[int | None] = mapped_column(Integer)  # posts behind it, when known
    data: Mapped[dict[str, Any]] = mapped_column(server_default="{}")


class TrainingSample(Base, TimestampMixin):
    """Everything measured on a film that a rating model may use, frozen (P26d). A film whose
    analysis changes gets another row; a DB trigger refuses updates and deletes. No foreign key:
    it outlives the film's row in `movies`."""

    __tablename__ = "training_samples"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    movie_id: Mapped[int] = mapped_column(BigInteger, index=True)
    title: Mapped[str] = mapped_column(Text)
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    file_hash: Mapped[str | None] = mapped_column(String(128))
    language: Mapped[str | None] = mapped_column(String(32))
    release_date: Mapped[date | None] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String(16))  # training.yaml
    schema_version: Mapped[str] = mapped_column(String(32))  # predictor.yaml
    content_hash: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    lineage: Mapped[dict[str, Any]] = mapped_column(server_default="{}")


class StudioProject(Base, TimestampMixin):
    """An in-production movie in the Director Studio (P27) and its cast list."""

    __tablename__ = "studio_projects"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(16))
    notes: Mapped[str | None] = mapped_column(Text)
    # [{person_id, name, character, role, faces: [{key, movie_id, tracks, emb}]}]: `faces` are the
    # embeddings of the faces a person tagged, so the next clip recognises them by itself
    cast_list: Mapped[list[Any]] = mapped_column(server_default="[]")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class StudioClip(Base, TimestampMixin):
    """One take, song or cue of a project (P27). Its measurements live in the usual per-movie
    tables under `movie_id` (a `movies` row of kind `clip`); this row holds what the director
    declared and the review against the benchmark scenes."""

    __tablename__ = "studio_clips"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("studio_projects.id", ondelete="CASCADE"), index=True
    )
    movie_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("movies.id", ondelete="CASCADE"), unique=True
    )
    media: Mapped[str] = mapped_column(String(8))  # video | audio
    content: Mapped[str] = mapped_column(String(8))  # scene | song | bgm
    scene_name: Mapped[str] = mapped_column(Text)  # takes of one scene share it
    take: Mapped[int] = mapped_column(Integer)
    scene_type: Mapped[str] = mapped_column(String(32))  # declared (scene_types.yaml)
    intended_emotion: Mapped[str | None] = mapped_column(String(32))  # emotions.yaml family
    notes: Mapped[str | None] = mapped_column(Text)
    review: Mapped[dict[str, Any]] = mapped_column(server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (UniqueConstraint("project_id", "scene_name", "take"),)
