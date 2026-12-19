"""Visual & cinematography (P12): the film summary (tag bank labels, tag counts, shot-scale and
camera mixes, hero shots, pose spans) and the full record of one shot (every label with its
inputs and rationale). Shot and scene segments carry a brief of the same (`services/segments`).

Everything here reads stage outputs; nothing is recomputed per request.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie, latest_outputs
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Character, FaceTrack, Shot

router = APIRouter(tags=["visual"])


def tag_catalog() -> dict[str, Any]:
    """{groups: [{id, label, mode, tags: [{id, label}]}], version} for the UI's labels."""
    from amm.taxonomy.visual_tags import load_visual_tags

    bank = load_visual_tags()
    return {
        "version": bank.version,
        "groups": [
            {
                "id": g,
                "label": grp.label,
                "mode": grp.mode,
                "tags": [{"id": t, "label": tag.label} for t, tag in grp.tags.items() if tag.ui],
            }
            for g, grp in bank.groups.items()
        ],
    }


@router.get("/movies/{movie_id}/visual/summary")
def visual_summary(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Film-level visual summary: stage status and metrics, the tag catalogue, the hero shots,
    and the pose spans (songs, fights) with their energy / sync / intensity."""
    _get_movie(session, movie_id)
    outs = latest_outputs(session, movie_id)
    tags = outs.get("visual_tags") or {}
    cine = outs.get("cinematography") or {}
    pose = outs.get("pose_energy") or {}
    base = movie_dir(settings.amm_data_dir, movie_id)
    hero: list[dict[str, Any]] = []
    if cine:
        rows = session.execute(
            select(Shot.idx, Shot.start_s, Shot.end_s, Shot.cinematography)
            .where(Shot.movie_id == movie_id)
            .order_by(Shot.idx)
        ).all()
        for idx, a, b, c in rows:
            h = (c or {}).get("hero") or {}
            if h.get("on"):
                hero.append(
                    {
                        "idx": idx,
                        "start_s": a,
                        "end_s": b,
                        "score": h.get("score"),
                        "slow_motion": ((c or {}).get("slow_motion") or {}).get("score"),
                        "rationale": h.get("rationale"),
                    }
                )
    _who_is_on_screen(session, movie_id, hero)
    spans: list[dict[str, Any]] = []
    if pose.get("summary") and (base / pose["summary"]).is_file():
        spans = json.loads((base / pose["summary"]).read_text()).get("spans", [])
    return {
        "status": "ok" if cine else ("partial" if tags else "missing"),
        "tags": {
            "available": tags.get("available"),
            "reason": tags.get("reason"),
            "model": tags.get("model"),
            "metrics": tags.get("metrics"),
        },
        "cinematography": {
            "letterbox": cine.get("letterbox"),
            "aesthetic_model": cine.get("aesthetic_model"),
            "metrics": cine.get("metrics"),
        },
        "pose": {
            "available": pose.get("available"),
            "reason": pose.get("reason"),
            "spans": spans,
        },
        "hero_shots": hero,
        "catalog": tag_catalog(),
    }


def _who_is_on_screen(session: Session, movie_id: int, hero: list[dict[str, Any]]) -> None:
    """Adds `on_screen` (named characters whose face tracks overlap the shot, by overlap) and
    `lead_on_screen` (the P09 lead, rank 1) to each hero shot. Read at request time, so face
    and character edits show at once; "hero shot" itself is camera treatment, not identity
    (a low-angle slow-mo villain is one)."""
    if not hero:
        return
    rows = session.execute(
        select(FaceTrack.start_s, FaceTrack.end_s, Character.character_name, Character.lead_rank)
        .join(Character, Character.id == FaceTrack.character_id)
        .where(
            FaceTrack.movie_id == movie_id,
            FaceTrack.start_s < max(h["end_s"] for h in hero),
            FaceTrack.end_s > min(h["start_s"] for h in hero),
        )
    ).all()
    for h in hero:
        seen: dict[str, float] = {}
        lead = False
        for a, b, name, rank in rows:
            ov = min(b, h["end_s"]) - max(a, h["start_s"])
            if ov <= 0:
                continue
            lead = lead or rank == 1
            if name:
                seen[name] = seen.get(name, 0.0) + ov
        h["on_screen"] = sorted(seen, key=lambda n: -seen[n])
        h["lead_on_screen"] = lead


@router.get("/movies/{movie_id}/visual/shots/{idx}")
def visual_shot(movie_id: int, idx: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    """Everything P12 knows about one shot: tags (per group, with scores) and the
    cinematography record (scale, angle, camera, motion, colour, light, composition,
    aesthetics, slow-mo, hero, mood), each with its inputs and rationale."""
    _get_movie(session, movie_id)
    r = session.scalars(select(Shot).where(Shot.movie_id == movie_id, Shot.idx == idx)).first()
    if r is None:
        raise HTTPException(404, f"shot {idx} not found")
    return {
        "idx": r.idx,
        "start_s": r.start_s,
        "end_s": r.end_s,
        "tags": r.clip_tags or {},
        "cinematography": r.cinematography or {},
    }
