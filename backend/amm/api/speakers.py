"""Who said what (P10).

* `GET    /api/movies/{id}/speakers`: the voice clusters (S1…) with the person each is assigned
  to (source visual | voice | manual, confidence, candidates and the evidence, rationale), the
  unresolved and off-screen voices, and per-person dialogue metrics (dialogue time, lines,
  words per minute, longest monologue) joined with the characters (id, photo, face thumb).
* `GET    /api/movies/{id}/speakers/edits`, `POST` (`{utterance_id, scope: cluster|line,
  character_id | key | person_id | name | unresolved}`), `DELETE …/edits/{edit_id}`:
  reassign a line or every line of its voice cluster. Stored as annotations (ground truth,
  anchored by the line's time); the speakers and the characters are re-derived at once, with no
  models, and re-running the stages keeps them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Annotation, Character, FaceTrack, Person, Utterance
from amm.services.speaker_derive import (
    EDIT_TARGET,
    SpeakersNotReady,
    load_speakers,
    rederive_after_speaker_edit,
)

router = APIRouter(tags=["speakers"])


def character_index(session: Session, movie_id: int) -> dict[str, dict[str, Any]]:
    """character key → {id, label, thumb_url, photo_url, rank, is_lead} for avatars."""
    from amm.api.faces import _best_thumbs, _people, _person_view

    rows = list(session.scalars(select(Character).where(Character.movie_id == movie_id)))
    by_char: dict[int, list[FaceTrack]] = {}
    for t in session.scalars(
        select(FaceTrack).where(FaceTrack.movie_id == movie_id, FaceTrack.character_id.isnot(None))
    ):
        by_char.setdefault(int(t.character_id or 0), []).append(t)
    people = _people(session, {r.person_id for r in rows if r.person_id})
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        st = r.stats or {}
        thumbs = _best_thumbs(movie_id, by_char.get(r.id, []), 1)
        person = _person_view(people.get(r.person_id or -1))
        out[str(st.get("key"))] = {
            "character_id": r.id,
            "label": st.get("label") or r.character_name,
            "name": r.character_name,
            "actor": person["name"] if person else None,
            "thumb_url": thumbs[0]["thumb_url"] if thumbs else None,
            "photo_url": person["photo_url"] if person else None,
            "rank": r.lead_rank,
            "is_lead": r.is_lead,
        }
    return out


def _doc(settings: Settings, movie_id: int) -> dict[str, Any]:
    doc = load_speakers(movie_dir(settings.amm_data_dir, movie_id))
    if doc is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "speaker identity has not run yet")
    return doc


@router.get("/movies/{movie_id}/speakers")
def list_speakers(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = load_speakers(movie_dir(settings.amm_data_dir, movie_id))
    if doc is None:
        return {"movie_id": movie_id, "ready": False, "clusters": [], "people": [],
                "edits": []}  # fmt: skip
    chars = character_index(session, movie_id)

    def who(key: str | None) -> dict[str, Any] | None:
        if not key:
            return None
        c = chars.get(key)
        p = (doc.get("people") or {}).get(key) or {}
        return {"key": key, "label": (c or {}).get("label") or p.get("label") or key,
                **({k: v for k, v in c.items() if k != "label"} if c else {})}  # fmt: skip

    clusters = []
    for c in doc["clusters"]:
        clusters.append({
            "id": c["id"], "talk_s": round(c["talk_s"], 2), "lines": c["lines"],
            "assigned": who(c.get("key")), "source": c["source"], "confidence": c["confidence"],
            "rationale": c["rationale"], "candidates": [
                {**x, **({"character_id": chars[x["key"]]["character_id"]}
                         if x["key"] in chars else {})} for x in c.get("candidates") or []],
            "voice": c.get("voice") or {}, "coverage": c.get("coverage"),
            "offscreen": c.get("offscreen", False), "unresolved": not c.get("key"),
        })  # fmt: skip
    people = [{**p, **(who(k) or {})} for k, p in (doc.get("people") or {}).items()]
    return {
        "movie_id": movie_id,
        "ready": True,
        "method": doc.get("method"),
        "voice_backend": doc.get("voice_backend"),
        "resolved_share": doc.get("resolved_share"),
        "talk_by_source": doc.get("talk_by_source") or {},
        "lines_overridden": doc.get("lines_overridden"),
        "clusters": clusters,
        "people": people,
        "edits": _edit_list(session, movie_id, doc),
    }


# --------------------------------------------------------------------------------------------
# edits
# --------------------------------------------------------------------------------------------
class SpeakerEditBody(BaseModel):
    utterance_id: int
    scope: Literal["cluster", "line"] = "cluster"
    character_id: int | None = Field(None, description="an existing character")
    key: str | None = Field(None, max_length=64, description="a character key (person:… )")
    person_id: int | None = Field(None, description="a cast member without a face")
    name: str | None = Field(None, max_length=200, description="a new name (off-screen voice)")
    unresolved: bool = Field(False, description="nobody: leave the voice unnamed")
    note: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _one(self) -> SpeakerEditBody:
        given = [self.character_id is not None, bool(self.key), self.person_id is not None,
                 bool(self.name and self.name.strip()), self.unresolved]  # fmt: skip
        if sum(given) != 1:
            raise ValueError("give exactly one of character_id, key, person_id, name, unresolved")
        return self


def _edits(session: Session, movie_id: int) -> list[Annotation]:
    return list(session.scalars(
        select(Annotation)
        .where(Annotation.movie_id == movie_id, Annotation.target_type == EDIT_TARGET)
        .order_by(Annotation.created_at, Annotation.id)
    ))  # fmt: skip


def _edit_view(a: Annotation, outcome: dict[str, Any] | None) -> dict[str, Any]:
    v = dict(a.new_value or {})
    return {
        "id": a.id,
        "utterance_id": a.target_id,
        "at_s": a.at_s,
        "scope": v.get("scope"),
        "summary": v.get("summary"),
        "note": a.note,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "applied": outcome.get("applied") if outcome else None,
        "lines": outcome.get("lines") if outcome else None,
        "reason": outcome.get("reason") if outcome else None,
    }


def _edit_list(session: Session, movie_id: int, doc: dict[str, Any]) -> list[dict[str, Any]]:
    outs = {e["id"]: e for e in doc.get("edits") or []}
    return [_edit_view(a, outs.get(a.id)) for a in _edits(session, movie_id)]


def _rederive(session: Session, base: Path, movie_id: int) -> dict[str, Any]:
    try:
        return rederive_after_speaker_edit(session, base, movie_id)
    except SpeakersNotReady as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get("/movies/{movie_id}/speakers/edits")
def list_speaker_edits(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    doc = load_speakers(movie_dir(settings.amm_data_dir, movie_id)) or {}
    return {"edits": _edit_list(session, movie_id, doc)}


@router.post("/movies/{movie_id}/speakers/edits", status_code=status.HTTP_201_CREATED)
def create_speaker_edit(
    movie_id: int,
    body: SpeakerEditBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    _doc(settings, movie_id)
    u = session.get(Utterance, body.utterance_id)
    if u is None or u.movie_id != movie_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "utterance not found")
    if u.kind != "dialogue":
        raise HTTPException(422, "only dialogue lines have speakers")
    v: dict[str, Any] = {"scope": body.scope, "start_s": u.start_s, "end_s": u.end_s}
    if body.character_id is not None:
        ch = session.get(Character, body.character_id)
        if ch is None or ch.movie_id != movie_id:
            raise HTTPException(422, f"character {body.character_id} not found")
        v["key"] = (ch.stats or {}).get("key")
        target = (ch.stats or {}).get("label") or ch.character_name or v["key"]
    elif body.key:
        v["key"] = body.key
        target = body.key
    elif body.person_id is not None:
        person = session.get(Person, body.person_id)
        if person is None:
            raise HTTPException(422, f"person {body.person_id} not found")
        v["person_id"] = person.id
        target = person.name
    elif body.name and body.name.strip():
        v["name"] = body.name.strip()
        target = v["name"]
    else:
        v["unresolved"] = True
        target = "nobody (unresolved)"
    old = (u.data or {}).get("speaker_id") or {}
    where = f"all lines of {u.speaker_cluster}" if body.scope == "cluster" else "this line"
    v["summary"] = f"{where} → {target}"
    a = Annotation(
        movie_id=movie_id,
        target_type=EDIT_TARGET,
        target_id=u.id,
        at_s=u.start_s,
        field="speaker",
        verdict="correct",
        old_value={"key": old.get("key"), "label": old.get("label"), "cluster": u.speaker_cluster},
        new_value=v,
        note=body.note,
    )
    session.add(a)
    session.flush()
    doc = _rederive(session, movie_dir(settings.amm_data_dir, movie_id), movie_id)
    outcome = next((e for e in doc.get("edits") or [] if e["id"] == a.id), None)
    if outcome is not None and not outcome["applied"]:
        session.delete(a)
        session.flush()
        _rederive(session, movie_dir(settings.amm_data_dir, movie_id), movie_id)
        raise HTTPException(422, f"edit not applied: {outcome.get('reason')}")
    return {"edit": _edit_view(a, outcome)}


@router.delete("/movies/{movie_id}/speakers/edits/{edit_id}")
def delete_speaker_edit(
    movie_id: int,
    edit_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    a = session.get(Annotation, edit_id)
    if a is None or a.movie_id != movie_id or a.target_type != EDIT_TARGET:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "edit not found")
    session.delete(a)
    session.flush()
    _rederive(session, movie_dir(settings.amm_data_dir, movie_id), movie_id)
    return {"deleted": edit_id}
