"""Social validation (P18).

* `GET /api/movies/{id}/social`: the AuraSocialMediaService match (or candidates), link stats,
  the film's reception, and per-song / top-scene / character / segment reception with sample
  linked posts.
* `GET /api/movies/{id}/social/posts?target=song:12`: linked posts of one target, paged.
* `PUT /api/movies/{id}/social/match`: pick a candidate release by hand (or clear the match);
  re-run `social_link` afterwards (`POST /movies/{id}/rerun`, stage social_link, downstream).
* `GET /api/movies/{id}/validation`: predicted vs observed per level (points for the scatter,
  Spearman / Kendall, calibration, misses with sample posts).
* `GET /api/validation`: every film's headline numbers, the movie-level comparison across films,
  and the tuner's model versions.
* `POST /api/validation/tune`, `POST /api/validation/versions/{id}/activate`,
  `POST /api/validation/rollback`: the tuner (services/tuning_run.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import ModelVersion, Movie, SocialLink, ValidationResult
from amm.stages.social import VALIDATION_JSON, read_links

router = APIRouter(tags=["validation"])

TARGET_TYPES = ("movie", "segment", "aspect", "scene", "song", "character", "utterance")


def _doc(settings: Settings, movie_id: int) -> dict[str, Any]:
    p: Path = movie_dir(settings.amm_data_dir, movie_id) / VALIDATION_JSON
    try:
        d: dict[str, Any] = json.loads(p.read_text())
        return d
    except (OSError, json.JSONDecodeError):
        return {}


def _entry(r: dict[str, Any], samples: bool = True) -> dict[str, Any]:
    s = r.get("sentiment") or {}
    v = r.get("volume") or {}
    out = {
        "type": r.get("type"),
        "key": r.get("key"),
        "id": r.get("id"),
        "label": r.get("label"),
        "start_s": r.get("start_s"),
        "end_s": r.get("end_s"),
        "posts": v.get("posts"),
        "labelled": v.get("labelled_n"),
        "labelled_weight": v.get("labelled"),
        "weighted": v.get("weighted"),
        "buzz": v.get("buzz"),
        "approval": s.get("approval"),
        "approval_raw": s.get("approval_raw"),
        "readme_score": s.get("readme_score"),
        "pct_positive": s.get("pct_positive"),
        "counts": s.get("counts"),
        "emotions": r.get("emotions"),
        "platforms": r.get("platforms"),
        "methods": r.get("methods"),
        "time": r.get("time"),
    }
    if samples:
        out["samples"] = r.get("samples") or []
    return out


@router.get("/movies/{movie_id}/social")
def movie_social(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    social = dict(m.social or {})
    doc = _doc(settings, movie_id)
    rec: dict[str, dict[str, Any]] = doc.get("reception") or {}
    n_links = session.scalar(
        select(func.count()).select_from(SocialLink).where(SocialLink.movie_id == movie_id)
    )

    def of(t: str) -> list[dict[str, Any]]:
        return [_entry(r) for r in rec.values() if r.get("type") == t]

    scenes = sorted(of("scene"), key=lambda e: -(e.get("weighted") or 0))
    songs = sorted(of("song"), key=lambda e: e.get("start_s") or 0)
    return {
        "status": social.get("status") or "not_run",
        "match": social.get("match"),
        "candidates": social.get("candidates") or [],
        "manual": bool(social.get("manual")),
        "linked_at": social.get("linked_at"),
        "corpus": social.get("corpus"),
        "links": int(n_links or 0),
        "ready": bool(doc.get("available")),
        "link_stats": doc.get("link_stats"),
        "videos": doc.get("videos"),
        "film": _entry(rec["movie:film"]) if "movie:film" in rec else None,
        "songs": songs,
        "top_scenes": scenes[:10],
        "characters": sorted(of("character"), key=lambda e: -(e.get("weighted") or 0)),
        "segments": of("segment"),
        "aspects": sorted(of("aspect"), key=lambda e: -(e.get("weighted") or 0)),
        "lines": of("utterance"),
    }


@router.get("/movies/{movie_id}/social/posts")
def target_posts(
    movie_id: int,
    target: str = Query(..., pattern=r"^[a-z_]+:[A-Za-z0-9_\-]+$"),
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    from amm.services.social_reception import post_view

    _get_movie(session, movie_id)
    t, k = target.split(":", 1)
    if t not in TARGET_TYPES:
        raise HTTPException(422, detail=f"unknown target type {t!r}")
    posts, links = read_links(session, movie_id, (t, k))
    links = [lk for lk in links if lk.post_key in posts]
    links.sort(key=lambda lk: (-lk.confidence, -posts[lk.post_key].eng_weight))
    page = [post_view(posts[lk.post_key], lk) for lk in links[offset : offset + limit]]
    return {"target": target, "total": len(links), "offset": offset, "items": page}


class MatchBody(BaseModel):
    release_id: int | None = None  # a tracked_releases id from the candidates
    entity_id: int | None = None  # or a managed_entities id (no tracked release)
    clear: bool = False


@router.put("/movies/{movie_id}/social/match")
def set_match(
    movie_id: int, body: MatchBody, session: Session = Depends(get_session)
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    social = dict(m.social or {})
    cands = social.get("candidates") or []
    if body.clear:
        social.update({"status": "unmatched", "match": None, "manual": True})
    else:
        pick = next(
            (
                c
                for c in cands
                if (body.release_id is not None and c.get("tracked_release_id") == body.release_id)
                or (body.entity_id is not None and c.get("managed_entity_id") == body.entity_id)
            ),
            None,
        )
        if pick is None:
            raise HTTPException(
                422, detail="not one of this movie's candidates; re-run social_link to refresh them"
            )
        social.update(
            {
                "status": "matched",
                "match": {**pick, "method": "manual", "confidence": 1.0},
                "manual": True,
            }
        )
    m.social = social
    return {"status": social["status"], "match": social.get("match"), "manual": True}


@router.get("/movies/{movie_id}/validation")
def movie_validation(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    doc = _doc(settings, movie_id)
    if not doc.get("available"):
        return {
            "movie_id": movie_id,
            "title": m.title,
            "ready": False,
            "levels": [],
            "status": (m.social or {}).get("status") or "not_run",
        }
    film = (doc.get("reception") or {}).get("movie:film")
    return {
        "movie_id": movie_id,
        "title": m.title,
        "ready": True,
        "model_version": doc.get("model_version"),
        "release_date": doc.get("release_date"),
        "match": doc.get("match"),
        "film": _entry(film, samples=False) if film else None,
        "levels": doc.get("levels") or [],
    }


def _movie_rows(session: Session) -> list[dict[str, Any]]:
    rows = []
    q = (
        select(ValidationResult, Movie.title)
        .join(Movie, Movie.id == ValidationResult.movie_id)
        .where(ValidationResult.target_type == "movie")
    )
    for r, title in session.execute(q):
        rows.append(
            {
                "movie_id": r.movie_id,
                "title": title,
                "metric": r.metric,
                "predicted": r.predicted,
                "observed": r.observed,
                "n_posts": r.n_posts,
                "model_version": r.model_version,
            }
        )
    return rows


@router.get("/validation")
def validation_overview(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.services.social_compare import cross_movie
    from amm.services.tuning_run import versions
    from amm.taxonomy.social import load_social

    tax = load_social()
    films = []
    for m in session.scalars(select(Movie).where(Movie.kind == "film").order_by(Movie.id)):
        doc = _doc(settings, m.id)
        social = m.social or {}
        if not social and not doc:
            continue
        film = (doc.get("reception") or {}).get("movie:film") or {}
        levels = {
            f"{lv['level']}.{lv['metric']}": {
                k: (lv.get("stats") or {}).get(k) for k in ("n", "spearman", "kendall", "note")
            }
            for lv in doc.get("levels") or []
        }
        films.append(
            {
                "movie_id": m.id,
                "title": m.title,
                "year": m.year,
                "status": social.get("status") or "not_run",
                "entity": (social.get("match") or {}).get("entity_name"),
                "ready": bool(doc.get("available")),
                "posts": (film.get("volume") or {}).get("posts"),
                "approval": (film.get("sentiment") or {}).get("approval_raw"),
                "readme_score": (film.get("sentiment") or {}).get("readme_score"),
                "model_version": doc.get("model_version"),
                "levels": levels,
            }
        )
    rows = _movie_rows(session)
    across = {}
    for metric in sorted({r["metric"] for r in rows}):
        across[metric] = cross_movie([r for r in rows if r["metric"] == metric], tax)
    return {"films": films, "across": across, "models": versions(session, settings)}


class TuneBody(BaseModel):
    kinds: list[Literal["scene_emotion", "audience_stimulus"]] | None = None
    note: str | None = None


@router.post("/validation/tune", status_code=201)
def tune(
    body: TuneBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.services import tuning_run as tr

    rows = tr.run(session, settings, tuple(body.kinds or tr.KINDS), body.note)
    session.commit()
    out = tr.versions(session, settings)
    out["proposed"] = [r.id for r in rows]
    return out


@router.post("/validation/versions/{version_id}/activate")
def activate(
    version_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.services import tuning_run as tr

    mv = session.get(ModelVersion, version_id)
    if mv is None:
        raise HTTPException(404, detail="no such model version")
    if mv.status == "insufficient":
        raise HTTPException(409, detail="this proposal had too few samples to activate")
    tr.activate(session, settings, version_id)
    session.commit()
    return tr.versions(session, settings)


class RollbackBody(BaseModel):
    kind: Literal["scene_emotion", "audience_stimulus"]


@router.post("/validation/rollback")
def rollback(
    body: RollbackBody,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.services import tuning_run as tr

    tr.rollback(session, settings, body.kind)
    session.commit()
    return tr.versions(session, settings)
