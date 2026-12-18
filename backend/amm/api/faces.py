"""Faces, characters and the cluster review (P09).

* `GET    /api/movies/{id}/characters`: ranked characters (name, actor, photo, best face thumb,
  screen time and share, scenes, first appearance, provisional dialogue time, lead rank, role,
  confidence, rationale) plus per-scene presence and face counts.
* `GET    /api/movies/{id}/faces/boxes?from&to`: face boxes per sample in a time window (columnar),
  with each track's character, for the player overlay.
* `GET    /api/movies/{id}/faces/clusters`: the review list: every cluster with its identity,
  candidates (cast photos and scores), sample faces, screen time, edits. `?extras=true` also
  lists the tiny unnamed ones.
* `GET    /api/movies/{id}/faces/clusters/{cluster_id}`: all of a cluster's tracks (for a split).
* `GET    /api/movies/{id}/faces/edits`, `POST` (`{op: merge|split|discard|assign|rename, …}`),
  `DELETE …/edits/{edit_id}`: human corrections. They are stored as annotations (ground truth)
  and the identity and characters are re-derived from the saved plans at once, with no models.
  Re-running the stages keeps them.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.credits import image_url, media_url
from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Character, FaceTrack, Person
from amm.services import face_identity as fi
from amm.services.characters import CHARACTERS_JSON
from amm.services.faces_derive import FacesNotReady, rederive
from amm.services.names import display_name

router = APIRouter(tags=["faces"])

SAMPLE_FACES = 8
MAX_WINDOW_S = 600.0


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        doc: dict[str, Any] = json.loads(path.read_text())
        return doc
    except (OSError, json.JSONDecodeError):
        return None


def _people(session: Session, ids: set[int]) -> dict[int, Person]:
    if not ids:
        return {}
    return {p.id: p for p in session.scalars(select(Person).where(Person.id.in_(ids)))}


def _person_view(p: Person | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "id": p.id,
        "name": p.name,
        "tmdb_id": p.tmdb_id,
        "photo_url": image_url((p.data or {}).get("profile_file")),
        "gender": (p.data or {}).get("gender"),
    }


def _track_meta(session: Session, movie_id: int) -> dict[int, FaceTrack]:
    return {
        t.track_id: t
        for t in session.scalars(select(FaceTrack).where(FaceTrack.movie_id == movie_id))
    }


def _best_thumbs(movie_id: int, tracks: list[FaceTrack], n: int) -> list[dict[str, Any]]:
    """The n best tracks (quality, then length) as sample faces; spread over the film."""
    ranked = sorted(tracks, key=lambda t: (-(t.quality or 0), -(t.end_s - t.start_s)))
    out = []
    for t in ranked:
        thumb = (t.data or {}).get("thumb")
        if not thumb:
            continue
        out.append({"track_id": t.track_id, "t": (t.data or {}).get("best_t", t.start_s),
                    "start_s": t.start_s, "end_s": t.end_s, "quality": t.quality,
                    "thumb_url": media_url(movie_id, thumb)})  # fmt: skip
        if len(out) >= n:
            break
    return out


# --------------------------------------------------------------------------------------------
# characters
# --------------------------------------------------------------------------------------------
@router.get("/movies/{movie_id}/characters")
def list_characters(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    rows = list(
        session.scalars(
            select(Character)
            .where(Character.movie_id == movie_id)
            .order_by(Character.lead_rank.asc().nulls_last(), Character.id)
        )
    )
    base = movie_dir(settings.amm_data_dir, movie_id)
    doc = _read_json(base / CHARACTERS_JSON) or {}
    people = _people(session, {r.person_id for r in rows if r.person_id})
    by_char: dict[int, list[FaceTrack]] = {}
    for t in session.scalars(
        select(FaceTrack).where(FaceTrack.movie_id == movie_id, FaceTrack.character_id.isnot(None))
    ):
        by_char.setdefault(int(t.character_id or 0), []).append(t)
    film = float(m.duration_s or 0.0) or 1.0
    chars = []
    for r in rows:
        st = dict(r.stats or {})
        thumbs = _best_thumbs(movie_id, by_char.get(r.id, []), 1)
        chars.append(
            {
                "id": r.id,
                "key": st.get("key"),
                "label": st.get("label") or r.character_name,
                "name": r.character_name,
                "person": _person_view(people.get(r.person_id or -1)),
                "thumb_url": thumbs[0]["thumb_url"] if thumbs else None,
                "screen_time_s": r.screen_time_s,
                "screen_share": round(r.screen_time_s / film, 4),
                "shot_time_s": st.get("shot_s"),
                "first_appearance_s": r.first_appearance_s,
                "scenes": st.get("scenes") or [],
                "dialogue_s": st.get("dialogue_s"),
                "lead_rank": r.lead_rank,
                "is_lead": r.is_lead,
                "lead_role": st.get("lead_role"),
                "billing_order": st.get("billing_order"),
                "confidence": st.get("confidence"),
                "source": st.get("source"),
                "clusters": st.get("clusters") or [],
                "score": st.get("score"),
                "score_parts": st.get("score_parts") or {},
                "speakers": st.get("speakers") or [],
                "dialogue": st.get("dialogue") or {},
                "rationale": st.get("rationale"),
            }
        )
    return {
        "movie_id": movie_id,
        "ready": bool(doc),
        "characters": chars,
        "scenes": doc.get("scenes") or [],
        "speaker_map": doc.get("speaker_map") or {},
        "dialogue_source": doc.get("dialogue_source") or "provisional",
    }


# --------------------------------------------------------------------------------------------
# boxes (overlay)
# --------------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _boxes_table(path: str, mtime: float) -> dict[str, np.ndarray]:
    import pyarrow.parquet as pq

    t = pq.read_table(path, columns=["t", "track", "x0", "y0", "x1", "y1"])
    cols = {c: t.column(c).to_numpy() for c in t.column_names}
    order = np.argsort(cols["t"], kind="stable")  # windows are found by binary search on t
    return {c: v[order] for c, v in cols.items()}


@router.get("/movies/{movie_id}/faces/boxes")
def face_boxes(
    movie_id: int,
    t_from: float = Query(0.0, alias="from", ge=0),
    t_to: float = Query(..., alias="to", gt=0),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    if t_to <= t_from or t_to - t_from > MAX_WINDOW_S:
        raise HTTPException(422, f"window must be 0 < to - from ≤ {MAX_WINDOW_S:g} s")
    base = movie_dir(settings.amm_data_dir, movie_id)
    f = base / "faces" / "tracks.parquet"
    if not f.is_file():
        return {"from": t_from, "to": t_to, "fps": None, "t": [], "track": [], "box": [],
                "speaking": [], "emotion": [], "tracks": {}}  # fmt: skip
    tab = _boxes_table(str(f), f.stat().st_mtime)
    t = tab["t"]
    lo, hi = np.searchsorted(t, t_from, "left"), np.searchsorted(t, t_to, "left")  # [from, to)
    tracks = tab["track"][lo:hi].astype(int)
    ids = sorted(set(tracks.tolist()))
    meta: dict[str, Any] = {}
    if ids:
        rows = session.execute(
            select(FaceTrack.track_id, FaceTrack.character_id, FaceTrack.cluster_id,
                   FaceTrack.start_s, FaceTrack.end_s)
            .where(FaceTrack.movie_id == movie_id, FaceTrack.track_id.in_(ids))
        ).all()  # fmt: skip
        meta = {str(r[0]): {"character_id": r[1], "cluster_id": r[2], "start_s": r[3],
                            "end_s": r[4]} for r in rows}  # fmt: skip
    box = np.stack([tab[c][lo:hi] for c in ("x0", "y0", "x1", "y1")], axis=1).astype(np.float64)
    fps = None
    plan = _read_json(base / "faces" / "characters_plan.json")
    if plan:
        fps = plan.get("fps")
    speaking = _speaking(base, t[lo:hi], tracks, float(fps or 4.0))
    from amm.api.emotion import face_emotions

    emotion = face_emotions(base, t[lo:hi], tracks)
    return {
        "from": t_from,
        "to": t_to,
        "fps": fps,
        "t": np.round(t[lo:hi].astype(np.float64), 3).tolist(),
        "track": tracks.tolist(),
        "box": np.round(box, 4).tolist(),
        "speaking": speaking,
        "emotion": emotion,
        "tracks": meta,
    }


@lru_cache(maxsize=4)
def _asd_scores(path: str, mtime: float) -> dict[int, Any]:
    from amm.services.active_speaker import load_scores

    return load_scores(path)


def _speaking(base: Path, t: np.ndarray, tracks: np.ndarray, fps: float) -> list[float | None]:
    """P(speaking) of each box sample (mean over the sample's 1/fps), null where not scored
    (no dialogue, or active_speaker has not run)."""
    from amm.services.active_speaker import ASD_PARQUET

    f = base / ASD_PARQUET
    out: list[float | None] = [None] * len(t)
    if not f.is_file() or not len(t):
        return out
    scores = _asd_scores(str(f), f.stat().st_mtime)
    for tid in np.unique(tracks):
        ts = scores.get(int(tid))
        if ts is None:
            continue
        idx = np.flatnonzero(tracks == tid)
        lo = np.searchsorted(ts.t, t[idx])
        hi = np.searchsorted(ts.t, t[idx] + 1.0 / fps)
        csum = np.r_[0.0, np.cumsum(ts.p.astype(np.float64))]
        for i, a, b in zip(idx, lo, hi, strict=True):
            if b > a:
                out[i] = round(float((csum[b] - csum[a]) / (b - a)), 3)
    return out


# --------------------------------------------------------------------------------------------
# cluster review
# --------------------------------------------------------------------------------------------
def _identity(settings: Settings, movie_id: int) -> dict[str, Any]:
    doc = _read_json(movie_dir(settings.amm_data_dir, movie_id) / fi.IDENTITY_JSON)
    if doc is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "faces have not been identified yet")
    return doc


def _cluster_view(
    movie_id: int,
    c: dict[str, Any],
    tracks: dict[int, FaceTrack],
    people: dict[int, Person],
    n_samples: int,
) -> dict[str, Any]:
    ts = [tracks[t] for t in c["tracks"] if t in tracks]
    cands = []
    for cand in c.get("candidates") or []:
        p = people.get(cand["person_id"])
        cands.append({**cand, "photo_url": image_url((p.data or {}).get("profile_file"))
                      if p else None})  # fmt: skip
    return {
        "id": c["id"],
        "label": c["label"],
        "person": _person_view(people.get(c["person_id"])) if c.get("person_id") else None,
        "character": c.get("character"),
        "source": c.get("source"),
        "name_source": c.get("name_source"),
        "confidence": c.get("confidence"),
        "score": c.get("score"),
        "rationale": c.get("rationale"),
        "candidates": cands,
        "mentions": c.get("mentions") or {},
        "screen_s": c["screen_s"],
        "first_s": c["first_s"],
        "n_tracks": len(c["tracks"]),
        "discarded": c.get("discarded", False),
        "extra": c.get("extra", False),
        "samples": _best_thumbs(movie_id, ts, n_samples),
    }


@router.get("/movies/{movie_id}/faces/clusters")
def list_clusters(
    movie_id: int,
    extras: bool = Query(False, description="Also list tiny unnamed clusters"),
    samples: int = Query(SAMPLE_FACES, ge=1, le=24),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = _identity(settings, movie_id)
    clusters = [c for c in doc["clusters"] if extras or not c.get("extra")]
    pids = {c["person_id"] for c in clusters if c.get("person_id")}
    pids |= {x["person_id"] for c in clusters for x in c.get("candidates") or []}
    people = _people(session, pids)
    tracks = _track_meta(session, movie_id)
    edits = doc.get("edits") or []
    return {
        "movie_id": movie_id,
        "clusters": [_cluster_view(movie_id, c, tracks, people, samples) for c in clusters],
        "counts": {
            "clusters": sum(1 for c in doc["clusters"] if not c.get("discarded")),
            "shown": len(clusters),
            "extras": sum(1 for c in doc["clusters"] if c.get("extra")),
            "matched": sum(1 for c in doc["clusters"] if c.get("person_id")),
            "edits": len(edits),
            "stale_edits": sum(1 for e in edits if not e.get("applied")),
        },
    }


@router.get("/movies/{movie_id}/faces/clusters/{cluster_id}")
def get_cluster(
    movie_id: int,
    cluster_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = _identity(settings, movie_id)
    c = next((c for c in doc["clusters"] if c["id"] == cluster_id), None)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "cluster not found")
    tracks = _track_meta(session, movie_id)
    people = _people(session, {c["person_id"]} if c.get("person_id") else set())
    view = _cluster_view(movie_id, c, tracks, people, SAMPLE_FACES)
    view["tracks"] = sorted(
        (
            {"track_id": t.track_id, "start_s": t.start_s, "end_s": t.end_s,
             "quality": t.quality, "n": t.n_dets,
             "thumb_url": media_url(movie_id, (t.data or {}).get("thumb"))}
            for t in (tracks[x] for x in c["tracks"] if x in tracks)
        ),
        key=lambda x: x["start_s"],
    )  # fmt: skip
    return view


class EditBody(BaseModel):
    op: Literal["merge", "split", "discard", "assign", "rename"]
    cluster: int | None = Field(None, description="The cluster edited (merge: the one kept)")
    clusters: list[int] = Field(default_factory=list, description="merge: clusters folded in")
    tracks: list[int] = Field(default_factory=list, description="split: tracks to move")
    into: int | None = Field(None, description="split: move into this cluster (default: new)")
    person_id: int | None = Field(None, description="assign: a person (null = not in the cast)")
    person_name: str | None = Field(None, max_length=200, description="assign: a new person")
    name: str | None = Field(None, max_length=200, description="rename: the character name")
    note: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _shape(self) -> EditBody:
        if self.op == "split":
            if not self.tracks:
                raise ValueError("split needs tracks")
        elif self.cluster is None:
            raise ValueError(f"{self.op} needs a cluster")
        if self.op == "merge" and not self.clusters:
            raise ValueError("merge needs clusters to fold in")
        if self.op == "rename" and self.name is None:
            raise ValueError("rename needs a name")
        return self


def _edits(session: Session, movie_id: int) -> list[Annotation]:
    return list(
        session.scalars(
            select(Annotation)
            .where(Annotation.movie_id == movie_id, Annotation.target_type == fi.EDIT_TARGET)
            .order_by(Annotation.created_at, Annotation.id)
        )
    )


def _edit_view(a: Annotation, outcome: dict[str, Any] | None) -> dict[str, Any]:
    v = dict(a.new_value or {})
    return {
        "id": a.id,
        "op": v.get("op"),
        "cluster": a.target_id,
        "summary": v.get("summary"),
        "note": a.note,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "applied": outcome.get("applied") if outcome else None,
        "reason": outcome.get("reason") if outcome else None,
    }


@router.get("/movies/{movie_id}/faces/edits")
def list_edits(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = _read_json(movie_dir(settings.amm_data_dir, movie_id) / fi.IDENTITY_JSON) or {}
    outs = {e["id"]: e for e in doc.get("edits") or []}
    return {"edits": [_edit_view(a, outs.get(a.id)) for a in _edits(session, movie_id)]}


def _rederive(session: Session, settings: Settings, movie_id: int) -> fi.EditOutcome | None:
    try:
        res = rederive(session, movie_dir(settings.amm_data_dir, movie_id), movie_id)
    except FacesNotReady as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return res.outcomes[-1] if res.outcomes else None


@router.post("/movies/{movie_id}/faces/edits", status_code=status.HTTP_201_CREATED)
def create_edit(
    movie_id: int,
    body: EditBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = _identity(settings, movie_id)
    by_id: dict[int, dict[str, Any]] = {c["id"]: c for c in doc["clusters"]}

    def cl(cid: int) -> dict[str, Any]:
        c = by_id.get(cid)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"cluster {cid} not found")
        return c

    v: dict[str, Any] = {"op": body.op}
    old: dict[str, Any] = {}
    if body.cluster is not None:
        c = cl(body.cluster)
        v["anchors"] = c["tracks"]
        old = {"label": c["label"], "person_id": c.get("person_id"),
               "character": c.get("character")}  # fmt: skip
    if body.op == "merge":
        others = [cl(o) for o in body.clusters if o != body.cluster]
        if not others:
            raise HTTPException(422, "merge needs a different cluster")
        v["merge_anchors"] = [o["tracks"] for o in others]
        v["summary"] = f"Merged {', '.join(o['label'] for o in others)} into {old['label']}"
    elif body.op == "split":
        known = {t for c in doc["clusters"] for t in c["tracks"]}
        missing = [t for t in body.tracks if t not in known]
        if missing:
            raise HTTPException(422, f"unknown tracks: {missing[:5]}")
        v["tracks"] = sorted(set(body.tracks))
        if body.into is not None:
            v["into_anchors"] = cl(body.into)["tracks"]
        dest = cl(body.into)["label"] if body.into is not None else "a new cluster"
        v["summary"] = f"Moved {len(v['tracks'])} track(s) to {dest}"
    elif body.op == "discard":
        v["summary"] = f"{old['label']}: not a person"
    elif body.op == "assign":
        pid = body.person_id
        if body.person_name and body.person_name.strip():
            from amm.api.credits import _person_for

            pid = _person_for(session, display_name(body.person_name.strip())).id
        if pid is not None and session.get(Person, pid) is None:
            raise HTTPException(422, f"person {pid} not found")
        v["person_id"] = pid
        who = session.get(Person, pid).name if pid is not None else "nobody in the cast"  # type: ignore[union-attr]
        v["summary"] = f"{old['label']} is {who}"
    elif body.op == "rename":
        v["name"] = (body.name or "").strip()
        v["summary"] = f"{old['label']} renamed to {v['name'] or '(no name)'}"
    a = Annotation(
        movie_id=movie_id,
        target_type=fi.EDIT_TARGET,
        target_id=body.cluster,
        field=fi.EDIT_FIELD,
        verdict="correct",
        old_value=old or None,
        new_value=v,
        note=body.note,
    )
    session.add(a)
    session.flush()
    outcome = _rederive(session, settings, movie_id)
    applied = outcome.__dict__ if outcome and outcome.id == a.id else None
    return {"edit": _edit_view(a, applied), "cluster": applied.get("cluster") if applied else None}


@router.delete("/movies/{movie_id}/faces/edits/{edit_id}", status_code=status.HTTP_200_OK)
def delete_edit(
    movie_id: int,
    edit_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    a = session.get(Annotation, edit_id)
    if a is None or a.movie_id != movie_id or a.target_type != fi.EDIT_TARGET:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "edit not found")
    session.delete(a)
    session.flush()
    _rederive(session, settings, movie_id)
    return {"deleted": edit_id}
