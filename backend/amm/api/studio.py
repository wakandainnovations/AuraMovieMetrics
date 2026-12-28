"""Director Studio (P27).

* `GET /api/studio/meta`: scene types, emotions, roles, contents and file limits for the forms.
* `GET|POST /api/studio/projects`, `GET|PATCH|DELETE …/{id}`: in-production movies, with their
  cast list. `GET …/{id}` lists the clips.
* `POST /api/studio/uploads?name=`: the raw file as the request body → `{path}` for the next call.
* `POST /api/studio/projects/{id}/clips`: add a take, song or cue from a path; queues the analysis.
* `GET|PATCH|DELETE /api/studio/clips/{id}`: the review; change what was declared; delete.
* `POST …/clips/{id}/rerun`: `review` (e.g. after the benchmark library changed), `cast` or `all`.
* `GET|POST …/clips/{id}/faces`: the faces found, and who they are in the project's cast.
* `GET /api/studio/compare?clips=1,2`: takes side by side with a recommended one.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from amm.api.credits import _person_for, media_url
from amm.api.deps import get_pipeline, get_session
from amm.api.movies import _field_error, latest_outputs
from amm.core.config import Settings, get_settings
from amm.core.storage import atomic_output, movie_dir
from amm.db.models import Movie, Person, Shot, StudioClip, StudioProject
from amm.pipeline.profiles import PipelineConfig
from amm.services import studio as svc
from amm.services.jobs import active_summaries
from amm.services.movies import ConflictError, SubmitError
from amm.taxonomy.studio import load_studio

router = APIRouter(prefix="/studio", tags=["studio"])


class CastBody(BaseModel):
    person_id: int | None = None
    name: str = Field(min_length=1, max_length=200)
    character: str | None = Field(None, max_length=200)
    role: str | None = None


class ProjectBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    language: str | None = Field(None, pattern=r"^[a-z]{2,3}$")
    notes: str | None = Field(None, max_length=4000)
    cast: list[CastBody] = Field(default_factory=list, max_length=60)


class ProjectPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    language: str | None = Field(None, pattern=r"^[a-z]{2,3}$")
    notes: str | None = Field(None, max_length=4000)
    cast: list[CastBody] | None = Field(None, max_length=60)


class ClipBody(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)
    content: Literal["scene", "song", "bgm"] = "scene"
    scene_type: str
    scene_name: str = Field(min_length=1, max_length=200)
    intended_emotion: str | None = None
    notes: str | None = Field(None, max_length=4000)


class ClipPatch(BaseModel):
    content: Literal["scene", "song", "bgm"] | None = None
    scene_type: str | None = None
    scene_name: str | None = Field(None, min_length=1, max_length=200)
    intended_emotion: str | None = None
    notes: str | None = Field(None, max_length=4000)


class RerunBody(BaseModel):
    what: Literal["review", "cast", "all"] = "review"


class FaceBody(BaseModel):
    cluster: int
    person_id: int | None = Field(None, description="Someone in the project's cast; null = nobody")


# --------------------------------------------------------------------------------------------
# views
# --------------------------------------------------------------------------------------------
def _project(s: Session, project_id: int) -> StudioProject:
    p = s.get(StudioProject, project_id)
    if p is None:
        raise HTTPException(404, f"Project {project_id} not found")
    return p


def _clip(s: Session, clip_id: int) -> tuple[StudioClip, Movie]:
    c = s.get(StudioClip, clip_id)
    m = s.get(Movie, c.movie_id) if c else None
    if c is None or m is None:
        raise HTTPException(404, f"Clip {clip_id} not found")
    return c, m


def _cast_view(p: StudioProject) -> list[dict[str, Any]]:
    return [
        {
            **{k: c.get(k) for k in ("person_id", "name", "character", "role")},
            "tagged_faces": len(c.get("faces") or []),
        }
        for c in p.cast_list
    ]


def project_view(p: StudioProject, n_clips: int) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.title,
        "language": p.language,
        "notes": p.notes,
        "cast": _cast_view(p),
        "clips": n_clips,
        "updated_at": p.updated_at.isoformat(),
    }


def _poster(s: Session, movie_id: int, t: float) -> str | None:
    """A keyframe of the shot at the clip's key moment."""
    files = s.scalar(
        select(Shot.keyframe_files)
        .where(Shot.movie_id == movie_id, Shot.start_s <= t + 0.05)
        .order_by(Shot.idx.desc())
        .limit(1)
    )
    for f in files or []:
        if rel := f.get("webp") or f.get("jpg"):
            return media_url(movie_id, rel)
    return None


def play_url(s: Session, movie_id: int, media: str) -> str | None:
    outs = latest_outputs(s, movie_id)
    if media == "video":
        return media_url(movie_id, outs.get("proxy", {}).get("proxy"))
    return media_url(movie_id, outs.get("audio", {}).get("stereo_44k"))


def clip_card(s: Session, c: StudioClip, m: Movie, job: dict[str, Any] | None) -> dict[str, Any]:
    rv = c.review or {}
    fixes = [i for i in (rv.get("feedback") or {}).get("items") or [] if i["kind"] == "fix"]
    return {
        "id": c.id,
        "project_id": c.project_id,
        "movie_id": c.movie_id,
        "media": c.media,
        "content": c.content,
        "scene_name": c.scene_name,
        "take": c.take,
        "scene_type": c.scene_type,
        "intended_emotion": c.intended_emotion,
        "notes": c.notes,
        "status": m.status,
        "duration_s": m.duration_s,
        "score": (rv.get("overall") or {}).get("score"),
        "percentile": (rv.get("overall") or {}).get("percentile"),
        "fixes": len(fixes),
        "top_fix": fixes[0]["title"] if fixes else None,
        "poster_url": _poster(s, m.id, float((rv.get("key_moment") or {}).get("t") or 0.0))
        if c.media == "video"
        else None,
        "job": job,
        "created_at": c.created_at.isoformat(),
    }


def _last_job(s: Session, movie_id: int, pconfig: PipelineConfig) -> dict[str, Any] | None:
    rows = active_summaries(s, pconfig, status="all", movie_id=movie_id, limit=1)
    return rows[0] if rows else None


def clip_detail(s: Session, c: StudioClip, m: Movie, pconfig: PipelineConfig) -> dict[str, Any]:
    p = _project(s, c.project_id)
    review = dict(c.review or {})
    for g in review.get("groups") or []:
        for r in g["closest"]:
            r["play_url"] = play_url(s, r["movie_id"], "video")
    takes = s.execute(
        select(StudioClip.id, StudioClip.take, StudioClip.review["overall"]["score"].as_float())
        .where(StudioClip.project_id == c.project_id, StudioClip.scene_name == c.scene_name)
        .order_by(StudioClip.take)
    )
    return {
        **clip_card(s, c, m, _last_job(s, m.id, pconfig)),
        "project": {"id": p.id, "title": p.title},
        "file_name": m.source_path.rsplit("/", 1)[-1],
        "play_url": play_url(s, m.id, c.media),
        "review": review or None,
        # the cast changed since this clip was reviewed: names and roles may be out of date
        "cast_stale": bool(review) and review.get("cast_key") != svc.cast_key(p.cast_list),
        "takes": [{"id": i, "take": t, "score": sc} for i, t, sc in takes],
    }


def _guard(exc: SubmitError | ConflictError) -> JSONResponse:
    if isinstance(exc, SubmitError):
        return _field_error(exc.field, exc.message)
    return JSONResponse(status_code=409, content={"detail": str(exc), "job_id": exc.job_id})


# --------------------------------------------------------------------------------------------
# meta, projects
# --------------------------------------------------------------------------------------------
@router.get("/meta")
def meta() -> dict[str, Any]:
    from amm.taxonomy.audience import load_rubrics
    from amm.taxonomy.loader import load_emotions, load_scene_types
    from amm.taxonomy.story import load_story

    tax, rubrics = load_studio(), load_rubrics()
    return {
        "scene_types": [
            {"id": t.id, "label": t.label, "rubric": rubrics.for_type(t.id) is not None}
            for t in load_scene_types().scene_types
        ],
        "song_types": list(tax.song_types),
        "emotions": [{"id": f.id, "label": f.label} for f in load_emotions().families],
        "roles": [{"id": r.id, "label": r.label} for r in load_story().story_roles],
        "limits": tax.limits.model_dump(),
    }


def _cast(s: Session, body: list[CastBody], old: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from amm.services.names import display_name
    from amm.taxonomy.story import load_story

    roles = {r.id for r in load_story().story_roles}
    faces = {c["person_id"]: c.get("faces") or [] for c in old}
    out: list[dict[str, Any]] = []
    for b in body:
        if b.role is not None and b.role not in roles:
            raise SubmitError("cast", f"Unknown role {b.role!r}")
        name = display_name(b.name.strip())
        p = s.get(Person, b.person_id) if b.person_id is not None else None
        if p is None or p.name != name:
            p = _person_for(s, name)
        if any(c["person_id"] == p.id for c in out):
            raise SubmitError("cast", f"{name} is in the list twice")
        out.append(
            {
                "person_id": p.id,
                "name": p.name,
                "character": (b.character or "").strip() or None,
                "role": b.role,
                "faces": faces.get(p.id, []),
            }
        )
    return out


def _counts(s: Session) -> dict[int, int]:
    q = select(StudioClip.project_id, func.count()).group_by(StudioClip.project_id)
    return {int(k): int(n) for k, n in s.execute(q)}


@router.get("/projects")
def list_projects(session: Session = Depends(get_session)) -> dict[str, Any]:
    n = _counts(session)
    rows = session.scalars(select(StudioProject).order_by(StudioProject.updated_at.desc()))
    return {"items": [project_view(p, n.get(p.id, 0)) for p in rows]}


@router.post("/projects", status_code=status.HTTP_201_CREATED, response_model=None)
def create_project(
    body: ProjectBody, session: Session = Depends(get_session)
) -> dict[str, Any] | JSONResponse:
    try:
        cast = _cast(session, body.cast, [])
    except SubmitError as exc:
        return _guard(exc)
    p = StudioProject(
        title=body.title.strip(), language=body.language, notes=body.notes, cast_list=cast
    )
    session.add(p)
    session.flush()
    session.refresh(p)
    return project_view(p, 0)


@router.get("/projects/{project_id}")
def get_project(
    project_id: int,
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    p = _project(session, project_id)
    rows = session.execute(
        select(StudioClip, Movie)
        .join(Movie, Movie.id == StudioClip.movie_id)
        .where(StudioClip.project_id == project_id)
        .order_by(StudioClip.scene_name, StudioClip.take)
    ).all()
    cards = [clip_card(session, c, m, _last_job(session, m.id, pconfig)) for c, m in rows]
    return {**project_view(p, len(cards)), "items": cards}


@router.patch("/projects/{project_id}", response_model=None)
def update_project(
    project_id: int, body: ProjectPatch, session: Session = Depends(get_session)
) -> dict[str, Any] | JSONResponse:
    p = _project(session, project_id)
    sent = body.model_fields_set
    try:
        if "cast" in sent and body.cast is not None:
            p.cast_list = _cast(session, body.cast, p.cast_list)
    except SubmitError as exc:
        return _guard(exc)
    if body.title:
        p.title = body.title.strip()
    for k in ("language", "notes"):
        if k in sent:
            setattr(p, k, getattr(body, k))
    session.flush()
    session.refresh(p)
    return project_view(p, _counts(session).get(p.id, 0))


@router.delete("/projects/{project_id}", response_model=None)
def delete_project(
    project_id: int, session: Session = Depends(get_session)
) -> dict[str, Any] | JSONResponse:
    """Only an empty project: its clips are deleted one by one, on purpose."""
    p = _project(session, project_id)
    if n := _counts(session).get(p.id, 0):
        clips = f"{n} clip{'s' if n > 1 else ''}"
        return JSONResponse(
            status_code=409,
            content={"detail": f"“{p.title}” still has {clips}. Delete them first"},
        )
    session.delete(p)
    return {"deleted": project_id}


# --------------------------------------------------------------------------------------------
# clips
# --------------------------------------------------------------------------------------------
@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=None)
async def upload(
    request: Request,
    name: str = Query(min_length=1, max_length=400),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any] | JSONResponse:
    try:
        target = svc.upload_target(name, settings.amm_data_dir)
    except SubmitError as exc:
        return _guard(exc)
    cap, size = load_studio().limits.upload_max_bytes, 0
    declared = request.headers.get("content-length", "")
    too_big = JSONResponse(
        status_code=413, content={"detail": f"The file is larger than {cap / 1e9:.0f} GB"}
    )
    if declared.isdigit() and int(declared) > cap:
        return too_big
    try:
        with atomic_output(target) as tmp, open(tmp, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > cap:
                    raise OverflowError
                await run_in_threadpool(fh.write, chunk)
            if size == 0:
                raise ValueError("empty")
    except OverflowError:
        target.parent.rmdir()
        return too_big
    except ValueError:
        target.parent.rmdir()
        return _field_error("file", "The file is empty")
    return {"path": str(target), "name": target.name, "bytes": size}


@router.post(
    "/projects/{project_id}/clips", status_code=status.HTTP_201_CREATED, response_model=None
)
def create_clip(
    project_id: int,
    body: ClipBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    p = _project(session, project_id)
    try:
        clip, movie, _ = svc.add_clip(session, settings, pconfig, p, **body.model_dump())
    except SubmitError as exc:
        return _guard(exc)
    session.commit()
    return clip_card(session, clip, movie, _last_job(session, movie.id, pconfig))


@router.get("/clips/{clip_id}")
def get_clip(
    clip_id: int,
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    c, m = _clip(session, clip_id)
    with session.no_autoflush:
        return clip_detail(session, c, m, pconfig)


@router.patch("/clips/{clip_id}", response_model=None)
def update_clip(
    clip_id: int,
    body: ClipPatch,
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    c, m = _clip(session, clip_id)
    changes = body.model_dump(exclude_unset=True)
    for k in ("content", "scene_type", "scene_name"):
        if changes.get(k, "") is None:
            changes.pop(k)
    try:
        svc.redeclare(session, c, m, changes)
    except (SubmitError, ConflictError) as exc:
        session.rollback()
        return _guard(exc)
    session.commit()
    return clip_detail(session, c, m, pconfig)


@router.delete("/clips/{clip_id}", response_model=None)
def delete_clip(
    clip_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any] | JSONResponse:
    c, m = _clip(session, clip_id)
    try:
        svc.delete_clip(session, settings, c, m)
    except ConflictError as exc:
        return _guard(exc)
    return {"deleted": clip_id}


@router.post("/clips/{clip_id}/rerun", status_code=status.HTTP_201_CREATED, response_model=None)
def rerun_clip(
    clip_id: int,
    body: RerunBody,
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    c, m = _clip(session, clip_id)
    start = {"review": ["clip_review"], "cast": ["identity", "clip_review"], "all": ["ingest"]}
    try:
        svc.requeue(session, c, m, start[body.what])
    except ConflictError as exc:
        return _guard(exc)
    session.commit()
    return clip_detail(session, c, m, pconfig)


# --------------------------------------------------------------------------------------------
# faces
# --------------------------------------------------------------------------------------------
@router.get("/clips/{clip_id}/faces")
def clip_faces(
    clip_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.api.faces import list_clusters

    c, m = _clip(session, clip_id)
    p = _project(session, c.project_id)
    if c.media == "audio":
        return {"clusters": [], "cast": _cast_view(p)}
    got = list_clusters(m.id, extras=False, samples=4, session=session, settings=settings)
    return {"clusters": got["clusters"], "cast": _cast_view(p)}


@router.post("/clips/{clip_id}/faces", response_model=None)
def tag_face(
    clip_id: int,
    body: FaceBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any] | JSONResponse:
    """Say who a face is. It names the face here, teaches the project's other clips, and queues
    the stages that depend on who is who."""
    from amm.api.faces import EditBody, _identity, create_edit

    c, m = _clip(session, clip_id)
    p = _project(session, c.project_id)
    if body.person_id is not None and all(x["person_id"] != body.person_id for x in p.cast_list):
        return _field_error("person_id", "Add this person to the project's cast first")
    doc = _identity(settings, m.id)
    tracks: list[int] = next((x["tracks"] for x in doc["clusters"] if x["id"] == body.cluster), [])
    try:
        svc.requeue_cast(session, c, m)
    except ConflictError as exc:
        return _guard(exc)
    create_edit(
        m.id,
        EditBody(op="assign", cluster=body.cluster, person_id=body.person_id),
        session,
        settings,
    )
    svc.tag_face(p, m.id, movie_dir(settings.amm_data_dir, m.id), tracks, body.person_id)
    session.commit()
    return clip_detail(session, c, m, pconfig)


# --------------------------------------------------------------------------------------------
# A/B
# --------------------------------------------------------------------------------------------
@router.get("/compare")
def compare(
    clips: str = Query(pattern=r"^\d+(,\d+){1,3}$", description="2 to 4 clip ids"),
    session: Session = Depends(get_session),
    pconfig: PipelineConfig = Depends(get_pipeline),
) -> dict[str, Any]:
    ids = list(dict.fromkeys(int(x) for x in clips.split(",")))
    if len(ids) < 2:
        raise HTTPException(422, "Choose at least two different clips")
    rows = [_clip(session, i) for i in ids]
    names = {(c.scene_type, c.content, c.media) for c, _ in rows}
    if len(names) > 1:
        raise HTTPException(422, "Only clips declared the same scene type and kind compare")
    waiting = [f"{c.scene_name} take {c.take}" for c, _ in rows if not c.review]
    if waiting:
        raise HTTPException(409, f"Not reviewed yet: {', '.join(waiting)}")
    return {
        **svc.compare([(c, c.review) for c, _ in rows]),
        "clips": [
            {
                **clip_card(session, c, m, None),
                "play_url": play_url(session, m.id, c.media),
                "key_moment": c.review["key_moment"],
                "curve": c.review["curve"],
                "feedback": c.review["feedback"],
                "basis": [{**g["refs"], "kind": g["kind"]} for g in c.review["groups"]],
            }
            for c, m in rows
        ],
    }
