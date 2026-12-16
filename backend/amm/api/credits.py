"""Cast & crew (P08).

* `GET    /api/movies/{id}/credits`: the movie's TMDB details (poster, genres, keywords, match),
  role groups (`credits.yaml` order) of credits with person, photo, sources, status, confidence,
  rationale and evidence, plus counts (conflicts, unverified).
* `PATCH  /api/movies/{id}/credits/{credit_id}` `{action: confirm|reject|edit, name?, role?,
  character?, billing_order?, note?}`: a human decision, stored on the credit (status / source
  `manual`) and as an annotation (ground truth). Re-running `tmdb_enrich` keeps it.
* `POST   /api/movies/{id}/credits` `{name, role, character?, billing_order?}`: a manual credit.
* `GET    /api/images/tmdb/{size}/{file}`: a cached TMDB image (only files `tmdb_enrich` fetched).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.db.models import Annotation, Credit, Movie, Person
from amm.services.names import display_name
from amm.services.tmdb import image_cache_dir, safe_image_file
from amm.taxonomy.credits import load_credits_taxonomy

router = APIRouter(tags=["credits"])

IMAGE_URL = "/api/images/tmdb/{}"


def image_url(rel: str | None) -> str | None:
    return IMAGE_URL.format(rel) if rel else None


def poster_url(m: Movie) -> str | None:
    return image_url((m.tmdb or {}).get("poster_file"))


def media_url(movie_id: int, rel: str | None) -> str | None:
    return f"/api/movies/{movie_id}/media/{rel}" if rel else None


def credit_view(c: Credit, p: Person | None) -> dict[str, Any]:
    data = dict(c.data or {})
    ocr = data.get("ocr") or None
    if ocr:
        ocr = {
            **ocr,
            "evidence": [
                {**e, "frame_url": media_url(c.movie_id, e.get("frame"))}
                for e in ocr.get("evidence") or []
            ],
        }
    sources = list(c.sources or [])
    if c.source == "manual" and "manual" not in sources:
        sources.append("manual")
    return {
        "id": c.id,
        "role": c.role,
        "department": c.department,
        "name": (p.name if p else None) or data.get("name") or c.raw_name or "",
        "raw_name": c.raw_name,
        "character": c.character,
        "billing_order": c.billing_order,
        "source": c.source,
        "sources": sources,
        "status": c.status,
        "confidence": c.confidence,
        "rationale": data.get("rationale"),
        "match_score": data.get("match_score"),
        "conflict": data.get("conflict"),
        "song": data.get("song"),
        "ocr": ocr,
        "tmdb": data.get("tmdb"),
        "person": None
        if p is None
        else {
            "id": p.id,
            "tmdb_id": p.tmdb_id,
            "name": p.name,
            "original_name": p.original_name,
            "known_for": p.known_for,
            "popularity": p.popularity,
            "photo_url": image_url((p.data or {}).get("profile_file")),
            "aliases": (p.data or {}).get("aliases") or [],
        },
        "track_record": data.get("track_record"),
    }


@router.get("/movies/{movie_id}/credits")
def list_credits(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    tax = load_credits_taxonomy()
    rows = session.execute(
        select(Credit, Person)
        .outerjoin(Person, Person.id == Credit.person_id)
        .where(Credit.movie_id == movie_id)
    ).all()
    role_order = {r.id: i for i, r in enumerate(tax.roles)}
    groups: dict[str, list[dict[str, Any]]] = {g.id: [] for g in tax.groups}
    for c, p in rows:
        role = tax.role(c.role)
        gid = role.group if role else "production"
        groups.setdefault(gid, []).append(credit_view(c, p))
    status_rank = {"conflict": 0, "confirmed": 1, "auto": 2, "unverified": 3, "rejected": 4}
    for items in groups.values():
        items.sort(
            key=lambda x: (
                role_order.get(x["role"], 99),
                x["billing_order"] if x["billing_order"] is not None else 10_000,
                status_rank.get(x["status"], 5),
                -(x["confidence"] or 0),
                x["name"],
            )
        )
    t = dict(m.tmdb or {})
    counts: dict[str, int] = {}
    for c, _ in rows:
        counts[c.status] = counts.get(c.status, 0) + 1
    return {
        "movie": {
            "id": m.id,
            "title": m.title,
            "tmdb_id": m.tmdb_id,
            "poster_url": poster_url(m),
            "backdrop_url": image_url(t.get("backdrop_file")),
            "release_date": t.get("release_date"),
            "original_title": t.get("original_title"),
            "original_language": t.get("original_language"),
            "genres": t.get("genres") or [],
            "keywords": t.get("keywords") or [],
            "overview": t.get("overview"),
            "match": t.get("match"),
        },
        "roles": [{"id": r.id, "label": r.label, "group": r.group} for r in tax.roles],
        "groups": [
            {"id": g.id, "label": g.label, "credits": groups.get(g.id, [])} for g in tax.groups
        ],
        "counts": {"total": len(rows), **counts},
    }


class CreditPatch(BaseModel):
    action: Literal["confirm", "reject", "edit", "restore"]
    name: str | None = Field(None, min_length=1, max_length=200)
    role: str | None = Field(None, max_length=48)
    character: str | None = Field(None, max_length=200)
    billing_order: int | None = Field(None, ge=0, le=100_000)
    note: str | None = Field(None, max_length=500)


class CreditNew(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    role: str = Field(max_length=48)
    character: str | None = Field(None, max_length=200)
    billing_order: int | None = Field(None, ge=0, le=100_000)
    note: str | None = Field(None, max_length=500)


def _check_role(role: str) -> None:
    if load_credits_taxonomy().role(role) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown role {role!r}")


def _person_for(session: Session, name: str) -> Person:
    p = session.scalar(
        select(Person)
        .where(func.lower(Person.name) == name.lower())
        .order_by(
            Person.tmdb_id.is_(None)  # prefer a TMDB person of that exact name
        )
    )
    if p is None:
        p = Person(name=name, data={"aliases": []})
        session.add(p)
        session.flush()
    return p


def _snapshot(c: Credit) -> dict[str, Any]:
    return {
        "role": c.role,
        "name": c.raw_name,
        "person_id": c.person_id,
        "character": c.character,
        "billing_order": c.billing_order,
        "status": c.status,
        "source": c.source,
    }


@router.patch("/movies/{movie_id}/credits/{credit_id}")
def patch_credit(
    movie_id: int, credit_id: int, body: CreditPatch, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    c = session.get(Credit, credit_id)
    if c is None or c.movie_id != movie_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "credit not found")
    old = _snapshot(c)
    if body.action == "confirm":
        c.status = "confirmed"
    elif body.action == "reject":
        c.status = "rejected"
    elif body.action == "restore":
        c.status = "auto" if c.source != "manual" else "confirmed"
    else:
        if "replaces" not in (c.data or {}):  # what re-runs must not add back beside the edit
            c.data = {**(c.data or {}), "replaces": {
                "person_id": c.person_id, "name": (c.data or {}).get("name") or c.raw_name,
                "role": c.role}}  # fmt: skip
        if body.role is not None:
            _check_role(body.role)
            c.role = body.role
            role = load_credits_taxonomy().role(body.role)
            c.department = role.department if role else None
        if body.name is not None and body.name.strip() and body.name.strip() != (c.raw_name or ""):
            name = display_name(body.name.strip())
            c.person_id = _person_for(session, name).id
            c.raw_name = name
            c.data = {**(c.data or {}), "name": name}
        if body.character is not None:
            c.character = body.character.strip() or None
        if body.billing_order is not None:
            c.billing_order = body.billing_order
        c.source = "manual"
        c.status = "confirmed"
        c.sources = sorted({*(c.sources or []), "manual"})
        c.confidence = load_credits_taxonomy().confidence.manual
    if body.action in ("confirm", "edit"):
        c.data = {**(c.data or {}), "conflict_resolved": (c.data or {}).get("conflict")}
    session.add(
        Annotation(
            movie_id=movie_id,
            target_type="credit",
            target_id=c.id,
            field="credit",
            verdict="confirm" if body.action == "confirm" else "correct",
            old_value=old,
            new_value={**_snapshot(c), "action": body.action},
            note=body.note,
        )
    )
    session.flush()
    p = session.get(Person, c.person_id) if c.person_id else None
    return credit_view(c, p)


@router.post("/movies/{movie_id}/credits", status_code=status.HTTP_201_CREATED)
def add_credit(
    movie_id: int, body: CreditNew, session: Session = Depends(get_session)
) -> dict[str, Any]:
    _get_movie(session, movie_id)
    _check_role(body.role)
    name = display_name(body.name.strip())
    p = _person_for(session, name)
    role = load_credits_taxonomy().role(body.role)
    c = Credit(
        movie_id=movie_id,
        person_id=p.id,
        raw_name=name,
        role=body.role,
        character=(body.character or "").strip() or None,
        billing_order=body.billing_order,
        source="manual",
        sources=["manual"],
        confidence=load_credits_taxonomy().confidence.manual,
        status="confirmed",
        department=role.department if role else None,
        data={"name": name, "rationale": "Added by hand"},
    )
    session.add(c)
    session.flush()
    session.add(
        Annotation(
            movie_id=movie_id,
            target_type="credit",
            target_id=c.id,
            field="credit",
            verdict="correct",
            old_value=None,
            new_value={**_snapshot(c), "action": "add"},
            note=body.note,
        )
    )
    session.flush()
    return credit_view(c, p)


@router.api_route("/images/tmdb/{size}/{name}", methods=["GET", "HEAD"])
def tmdb_image(size: str, name: str, settings: Settings = Depends(get_settings)) -> FileResponse:
    f = safe_image_file(image_cache_dir(settings.amm_data_dir), size, name)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "image not cached")
    media = "image/png" if f.suffix == ".png" else "image/jpeg"
    return FileResponse(f, media_type=media, headers={"Cache-Control": "public, max-age=604800"})
