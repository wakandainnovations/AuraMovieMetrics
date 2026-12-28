"""Director Studio projects and clips (P27): the logic behind `/api/studio`.

A clip is added from a path (the file is read in place, never touched) or from an upload, which is
our own copy under `$AMM_DATA_DIR/_studio/uploads/`. Changing what was declared re-runs only what
depends on it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from amm.core.config import Settings
from amm.core.storage import movie_dir
from amm.db.models import Job, Movie, StudioClip, StudioProject
from amm.pipeline.clips import PROFILE, clip_registry
from amm.pipeline.profiles import PipelineConfig
from amm.pipeline.queue import active_job, create_job
from amm.services.media import (
    MediaError,
    SourcePathError,
    audio_streams,
    fast_hash,
    ffprobe,
    probe_duration,
    validate_source_path,
    video_streams,
)
from amm.services.movies import SubmitError, _no_active_job
from amm.taxonomy.studio import load_studio

UPLOADS = "_studio/uploads"
PRIORITY = 2  # a director waits for a clip; a film runs for an hour
CONTENTS = ("scene", "song", "bgm")


# --------------------------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------------------------
def uploads_dir(data_dir: Path) -> Path:
    return data_dir.resolve() / UPLOADS


def is_upload(path: Path, data_dir: Path) -> bool:
    return path.resolve().is_relative_to(uploads_dir(data_dir))


def upload_target(name: str, data_dir: Path) -> Path:
    """Where an uploaded file called `name` goes (its own new folder)."""
    base = re.sub(r"[^\w .()\[\]-]+", "_", Path(name.replace("\\", "/")).name).strip(" .")
    lim = load_studio().limits
    ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    if ext not in (*lim.video_ext, *lim.audio_ext):
        raise SubmitError("name", f"“{name}” is not a video or audio file this app knows")
    stem = base[: -len(ext) - 1][:120] or "clip"
    return uploads_dir(data_dir) / uuid.uuid4().hex[:12] / f"{stem}.{ext}"


@dataclass(frozen=True)
class Probed:
    path: Path
    media: str  # video | audio
    duration_s: float


def probe_clip(raw: str, data_dir: Path) -> Probed:
    lim = load_studio().limits
    try:
        given = Path(raw.strip()).expanduser()
        guard = None if given.is_absolute() and is_upload(given, data_dir) else data_dir
        path = validate_source_path(raw, guard)
        probe = ffprobe(path, timeout=30)
    except SourcePathError as exc:
        raise SubmitError("source_path", str(exc)) from exc
    except MediaError as exc:
        raise SubmitError("source_path", f"Not a playable file ({exc})") from exc
    video = bool(video_streams(probe)) and path.suffix.lower().lstrip(".") not in lim.audio_ext
    if not audio_streams(probe):
        raise SubmitError("source_path", "The file has no sound: nothing here can be compared")
    try:
        duration = probe_duration(probe) or 0.0
    except MediaError:
        duration = 0.0
    if duration < lim.min_s:
        raise SubmitError("source_path", f"Too short: a clip needs at least {lim.min_s:.0f} s")
    if duration > lim.max_s:
        raise SubmitError(
            "source_path",
            f"This is {duration / 60:.0f} minutes long. Clips go up to {lim.max_s / 60:.0f} "
            "minutes; add a whole film in the Library",
        )
    return Probed(path, "video" if video else "audio", duration)


# --------------------------------------------------------------------------------------------
# declarations
# --------------------------------------------------------------------------------------------
def check_declaration(media: str, content: str, scene_type: str, emotion: str | None) -> None:
    from amm.taxonomy.loader import load_emotions, load_scene_types

    tax = load_studio()
    if scene_type not in {t.id for t in load_scene_types().scene_types}:
        raise SubmitError("scene_type", f"Unknown scene type {scene_type!r}")
    if content not in CONTENTS:
        raise SubmitError("content", "Choose scene, song or bgm")
    if media == "audio" and content == "scene":
        raise SubmitError("content", "An audio file is a song or a background-score cue")
    if content == "song" and scene_type not in tax.song_types:
        raise SubmitError("scene_type", "A song is declared as Song or Item number")
    if emotion is not None and emotion not in {f.id for f in load_emotions().families}:
        raise SubmitError("intended_emotion", f"Unknown emotion {emotion!r}")


def next_take(s: Session, project_id: int, scene_name: str) -> int:
    q = select(func.max(StudioClip.take)).where(
        StudioClip.project_id == project_id, StudioClip.scene_name == scene_name
    )
    return int(s.scalar(q) or 0) + 1


def add_clip(
    s: Session,
    settings: Settings,
    pconfig: PipelineConfig,
    project: StudioProject,
    *,
    source_path: str,
    content: str,
    scene_type: str,
    scene_name: str,
    intended_emotion: str | None = None,
    notes: str | None = None,
) -> tuple[StudioClip, Movie, Job]:
    got = probe_clip(source_path, settings.amm_data_dir)
    check_declaration(got.media, content, scene_type, intended_emotion)
    name = " ".join(scene_name.split())
    if not name:
        raise SubmitError("scene_name", "Name the scene: takes of one scene share the name")
    icfg = pconfig.raw_stage_config("ingest", PROFILE)
    take = next_take(s, project.id, name)
    movie = Movie(
        kind="clip",
        title=f"{name} · take {take}",
        source_path=str(got.path),
        file_hash=fast_hash(got.path, int(icfg["hash_chunk_bytes"]), int(icfg["hash_chunks"])),
        file_size_bytes=got.path.stat().st_size,
        duration_s=got.duration_s,
        languages=[project.language] if project.language else [],
        status="queued",
        analysis_profile=PROFILE,
        codec_info={},
    )
    s.add(movie)
    s.flush()
    clip = StudioClip(
        project_id=project.id,
        movie_id=movie.id,
        media=got.media,
        content=content,
        scene_name=name,
        take=take,
        scene_type=scene_type,
        intended_emotion=intended_emotion,
        notes=notes,
    )
    s.add(clip)
    s.flush()
    job = create_job(
        s,
        movie,
        kind="studio",
        stages=clip_registry(got.media).names,
        profile=PROFILE,
        priority=PRIORITY,
    )
    return clip, movie, job


def requeue(s: Session, clip: StudioClip, movie: Movie, targets: list[str]) -> Job:
    """Force these stages and everything after them."""
    reg = clip_registry(clip.media)
    _no_active_job(s, movie)
    want = [t for t in targets if t in reg]
    forced = set(want).union(*(reg.downstream(t) for t in want))
    return create_job(
        s,
        movie,
        kind="studio",
        stages=reg.plan(want, downstream=True),
        force=reg.order(forced),
        profile=PROFILE,
        priority=PRIORITY,
    )


def requeue_cast(s: Session, clip: StudioClip, movie: Movie) -> Job:
    """Re-run what depends on who is who. Faces are named several in a row, so this may happen
    while the last tag's job is still active: a queued one will read the new tag itself, and a
    running one gets a follow-up (the queue runs one job per movie at a time). Only a job that is
    still finding the faces blocks, because their ids are not settled yet."""
    job = active_job(s, movie.id)
    force = (job.params or {}).get("force") or [] if job is not None else []
    if job is None or "identity" not in force or "face_clusters" in force:
        return requeue(s, clip, movie, ["identity"])
    queued = s.scalar(
        select(Job)
        .where(Job.movie_id == movie.id, Job.status == "queued")
        .order_by(Job.id.desc())
        .limit(1)
    )
    if queued is not None:
        return queued
    return create_job(
        s,
        movie,
        kind="studio",
        stages=list(job.params["stages"]),
        force=list(force),
        profile=PROFILE,
        priority=PRIORITY,
    )


def redeclare(s: Session, clip: StudioClip, movie: Movie, changes: dict[str, Any]) -> Job | None:
    """Apply changed declarations. Returns the job that brings the review up to date, if any."""
    new = {
        k: changes.get(k, getattr(clip, k))
        for k in ("content", "scene_type", "intended_emotion", "notes", "scene_name")
    }
    check_declaration(clip.media, new["content"], new["scene_type"], new["intended_emotion"])
    diff = {k for k, v in new.items() if v != getattr(clip, k)}
    if "scene_name" in diff:
        name = " ".join(str(new["scene_name"] or "").split())
        if not name:
            raise SubmitError("scene_name", "Name the scene")
        clip.take = next_take(s, clip.project_id, name)
        new["scene_name"] = name
        movie.title = f"{name} · take {clip.take}"
    targets: list[str] = []
    if "scene_type" in diff:
        targets += ["roles", "songs_detect"]
    if "content" in diff:
        targets.append("songs_detect")
    if diff & {"scene_type", "content", "intended_emotion", "notes"}:
        targets.append("clip_review")
    if targets:
        _no_active_job(s, movie)
    for k, v in new.items():
        setattr(clip, k, v)
    s.flush()
    return requeue(s, clip, movie, targets) if targets else None


def delete_clip(s: Session, settings: Settings, clip: StudioClip, movie: Movie) -> None:
    """The clip's rows and our own files. A source file the user pointed at is never touched."""
    _no_active_job(s, movie)
    base, source = movie_dir(settings.amm_data_dir, movie.id), Path(movie.source_path)
    s.delete(clip)
    s.flush()
    s.delete(movie)
    s.commit()  # rows first: a crash in between leaves stray files, not a clip without files
    shutil.rmtree(base, ignore_errors=True)
    shared = s.scalar(select(Movie.id).where(Movie.source_path == str(source)).limit(1))
    if shared is None and is_upload(source, settings.amm_data_dir):
        folder = source.resolve().parent
        source.unlink(missing_ok=True)
        if folder != uploads_dir(settings.amm_data_dir) and not any(folder.iterdir()):
            folder.rmdir()


# --------------------------------------------------------------------------------------------
# cast
# --------------------------------------------------------------------------------------------
def cast_key(cast: list[dict[str, Any]]) -> str:
    """Changes when a clip analysed with this cast would now be analysed differently."""
    raw = [
        [
            c["person_id"],
            c.get("character"),
            c.get("role"),
            [f["key"] for f in c.get("faces") or []],
        ]
        for c in cast
    ]
    return hashlib.sha256(json.dumps(raw).encode()).hexdigest()[:12]


def tag_face(
    project: StudioProject, movie_id: int, base: Path, tracks: list[int], person_id: int | None
) -> None:
    """Remember a tagged face: its embedding becomes a reference for the project's other clips."""
    from amm.services.face_identity import load_track_data

    mine = set(tracks)
    cast = [dict(c) for c in project.cast_list]
    for c in cast:  # a face is one person: drop what an earlier tag said about these tracks
        c["faces"] = [
            f
            for f in c.get("faces") or []
            if f["movie_id"] != movie_id or not mine & set(f["tracks"])
        ]
    if person_id is not None:
        td = load_track_data(base)
        rows = [i for t, i in td.index_of.items() if t in mine and td.has_emb[i]]
        if rows:
            w = np.maximum(td.quality[rows], 1e-3)[:, None]
            emb = (td.embedding[rows] * w).sum(0)
            emb = emb / max(float(np.linalg.norm(emb)), 1e-9)
            for c in cast:
                if c["person_id"] == person_id:
                    c["faces"].append(
                        {
                            "key": f"{movie_id}:{min(mine)}",
                            "movie_id": movie_id,
                            "tracks": sorted(mine),
                            "emb": [round(float(x), 5) for x in emb],
                        }
                    )
    project.cast_list = cast


# --------------------------------------------------------------------------------------------
# A/B
# --------------------------------------------------------------------------------------------
def compare(clips: list[tuple[StudioClip, dict[str, Any]]]) -> dict[str, Any]:
    """Takes side by side: every criterion of both, and the take to use with the reasons.

    Takes are ranked only on criteria all of them were scored on, so a take does not win because
    something could not be measured in it."""
    tax = load_studio()
    weights = tax.group_weights
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for clip, rv in clips:
        kinds = [g for g in rv["groups"] if g["score"] is not None]
        gw = sum(weights[g["kind"]] for g in kinds) or 1.0
        for g in kinds:
            cw = sum(c["weight"] for c in g["criteria"]) or 1.0
            for c in g["criteria"]:
                key = (g["kind"], c.get("part") or "", c["id"])
                row = rows.setdefault(
                    key,
                    {
                        "group": g["kind"],
                        "part": c.get("part"),
                        "id": c["id"],
                        "label": c["label"],
                        "why": c["why"],
                        "mode": c["mode"],
                        "target": c["target"],
                        "weight": weights[g["kind"]] / gw * c["weight"] / cw,
                        "values": {},
                    },
                )
                row["values"][clip.id] = {
                    k: c.get(k) for k in ("value", "score", "percentile", "detail")
                }
    ids = [clip.id for clip, _ in clips]
    shared = []
    for r in rows.values():
        scores = {
            i: float(v["score"]) for i, v in r["values"].items() if v.get("score") is not None
        }
        r["best"], r["spread"] = None, None
        if len(scores) == len(ids):
            shared.append(r)
            hi, lo = max(scores.values()), min(scores.values())
            r["spread"] = round(hi - lo, 1)
            top = [i for i, v in scores.items() if v == hi]
            r["best"] = top[0] if len(top) == 1 else None
    total = sum(r["weight"] for r in shared)
    marks = {
        i: round(sum(r["weight"] * r["values"][i]["score"] for r in shared) / total, 1)
        if total
        else None
        for i in ids
    }
    order = sorted((i for i in ids if marks[i] is not None), key=lambda i: -(marks[i] or 0))
    rec: dict[str, Any] = {"clip_id": None, "margin": None, "reasons": [], "cautions": []}
    cfg = tax.compare
    if len(order) >= 2:
        a, b = order[0], order[1]
        rec["margin"] = round((marks[a] or 0) - (marks[b] or 0), 1)
        rec["runner_up"] = b
        gaps = [
            {
                "id": r["id"],
                "group": r["group"],
                "label": r["label"],
                "gap": round(r["values"][a]["score"] - r["values"][b]["score"], 1),
                "weight": r["weight"],
                "detail": r["values"][a]["detail"],
                "other": r["values"][b]["detail"],
            }
            for r in shared
        ]
        gaps.sort(key=lambda g: -abs(g["gap"]) * g["weight"])
        big = [g for g in gaps if abs(g["gap"]) >= cfg.min_gap]
        rec["reasons"] = [g for g in big if g["gap"] > 0][: cfg.max_reasons]
        rec["cautions"] = [g for g in big if g["gap"] < 0][: cfg.max_reasons]
        if rec["margin"] >= cfg.tie_margin:
            rec["clip_id"] = a
    names = {clip.id: f"take {clip.take}" for clip, _ in clips}
    if len({clip.scene_name for clip, _ in clips}) > 1:
        names = {clip.id: f"{clip.scene_name} take {clip.take}" for clip, _ in clips}
    if not shared:
        text = "These clips share no measured criterion, so they cannot be ranked."
    elif rec["clip_id"] is None:
        text = (
            f"Too close to call: {names[order[0]]} is ahead by {rec['margin']:.1f} points, "
            f"less than the {cfg.tie_margin:.0f} that mean something. Pick by feel."
        )
    else:
        text = f"Use {names[order[0]]}: {rec['margin']:.0f} points ahead of {names[order[1]]}."
    rec["text"] = text
    return {
        "marks": marks,
        "shared": len(shared),
        "criteria": sorted(rows.values(), key=lambda r: (r["group"], -r["weight"])),
        "recommendation": rec,
    }
