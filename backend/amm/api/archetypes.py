"""Film archetypes and freshness (P24). docs/API.md "Archetypes and freshness".

* `GET /api/movies/{id}/archetypes`: the film's archetypes with weight, confidence and reason, and
  how fresh they are for each enabled persona (from its newest version).
* `PUT /api/movies/{id}/archetypes` `{"archetypes": [{"id", "weight"}], "note"}`: correct them by
  hand; `{"archetypes": null}` goes back to the automatic tag.
* `GET /api/personas/{id}/freshness?version=`: the "Overdue / Saturated" board, whether freshness
  predicts anything for this persona, the spot checks and the hero image-break table.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.api.personas import _persona, _version
from amm.db.models import Movie
from amm.services import archetype_tags as at
from amm.services import personas as ps
from amm.taxonomy.archetypes import load_archetypes
from amm.taxonomy.personas import load_personas

router = APIRouter(tags=["archetypes"])


def _view(s: Session, m: Movie) -> dict[str, Any]:
    out = at.movie_view(s, m, load_archetypes())
    tags = [a for a in out["archetypes"] if a["used"]]
    fresh = []
    for p in load_personas().enabled if tags else []:
        v = ps.latest(s, p.id)
        f = (v.traits or {}).get("freshness") if v else None
        if v is None or not f or f["status"] != "ok":
            continue
        board = {r["id"]: r for r in f["board"]}
        rows = [
            {
                "id": a["id"],
                "label": a["label"],
                "status": board[a["id"]]["status"] if a["id"] in board else "unproven",
                "index": board[a["id"]]["index"] if a["id"] in board else None,
                "rationale": board[a["id"]]["rationale"]
                if a["id"] in board
                else f"{a['label']}: no such film in this persona's history.",
            }
            for a in tags
        ]
        fresh.append(
            {
                "persona": p.id,
                "label": p.label,
                "version": v.version,
                "as_of": f["as_of"],
                "active": f["active"],
                "archetypes": rows,
            }
        )
    return {**out, "freshness": fresh}


@router.get("/movies/{movie_id}/archetypes")
def get_movie_archetypes(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    return _view(session, _get_movie(session, movie_id))


class ArchetypeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=64)
    weight: float = Field(1.0, gt=0, le=100)


class OverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archetypes: list[ArchetypeIn] | None
    note: str | None = Field(None, max_length=300)


@router.put("/movies/{movie_id}/archetypes")
def put_movie_archetypes(
    movie_id: int, body: OverrideIn, session: Session = Depends(get_session)
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    tags = None if body.archetypes is None else [a.model_dump() for a in body.archetypes]
    try:
        at.set_override(
            session,
            at.movie_key(movie_id),
            tags,
            load_archetypes(),
            note=body.note,
            movie_id=movie_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _view(session, m)


@router.get("/personas/{persona_id}/freshness")
def persona_freshness(
    persona_id: str,
    version: str | None = Query(None, description="A version stamp (default: newest)"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    p = _persona(persona_id)
    v = _version(session, p, version)
    f = (v.traits or {}).get("freshness")
    return {
        "persona": {"id": p.id, "label": p.label},
        "version": v.version,
        "available": f is not None,
        "why": None if f is not None else "This version was built before freshness existed.",
        "freshness": f,
        "image_break": (v.traits or {}).get("image_break"),
    }
