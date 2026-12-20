"""Movie Report, Scenes Explorer and People (P17).

* `GET /api/movies/{id}/report`: the movie header (poster, backdrop, TMDB facts), the scorecard
  (`movie_scorecard` stage: arc, acts, metrics, segment rubric cards, rating, what worked / what
  didn't), the LLM synthesis (logline, plot, genre, tone, audience, themes), the cast and crew
  with track records, and comparable films (nearest neighbours once 2+ films are scored).
* `GET /api/movies/{id}/scenes/table`: one row per scene for the explorer (types, expressed and
  audience emotion, scores, engagement, characters present, song / fight / comedy flags), plus
  the filter facets.
* `GET /api/movies/{id}/people`: the characters (P09/P10) merged with the scorecard's emotional
  range and presence strip and the actor's credit + track record.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.credits import image_url
from amm.api.deps import get_session
from amm.api.faces import list_characters
from amm.api.movies import _get_movie
from amm.core.config import Settings, get_settings
from amm.core.storage import movie_dir
from amm.db.models import Character, Credit, MovieScorecard, Person, Scene, Song
from amm.services.characters import CHARACTERS_JSON
from amm.services.comparables import nearest
from amm.services.movie_scorecard import SCORECARD_VERSION

router = APIRouter(tags=["report"])

CREW_ROLES = ("director", "music_director", "cinematographer", "editor", "writer", "producer")
STORY_ROLES = ("hero", "heroine", "villain", "secondary_villain", "comic_relief", "mentor")


def _scorecard(session: Session, movie_id: int) -> MovieScorecard | None:
    return session.scalars(
        select(MovieScorecard).where(
            MovieScorecard.movie_id == movie_id, MovieScorecard.version == SCORECARD_VERSION
        )
    ).first()


def _track_summary(tr: dict[str, Any] | None, role: str) -> dict[str, Any] | None:
    """The prior-to-release track record that fits the credit, flattened for a card."""
    if not tr:
        return None
    key = {"actor": "acting", "director": "director", "music_director": "music_director"}.get(role)
    block = (tr.get(key) or {}) if key else {}
    prior = block.get("prior") or {}
    if not prior.get("films"):
        return None
    return {
        "basis": key,
        "before": tr.get("before"),
        "films": prior.get("films"),
        "lead_films": prior.get("lead_films"),
        "mean_rating": prior.get("mean_rating"),
        "hit_rate": prior.get("hit_rate"),
        "hits": prior.get("hits"),
        "flops": prior.get("flops"),
        "recent": (prior.get("recent") or [])[-3:],
    }


def _credits(session: Session, movie_id: int) -> list[tuple[Credit, Person | None]]:
    rows = list(
        session.execute(
            select(Credit, Person)
            .outerjoin(Person, Person.id == Credit.person_id)
            .where(Credit.movie_id == movie_id, Credit.status != "rejected")
            .order_by(Credit.billing_order.asc().nulls_last(), Credit.id)
        )
    )
    return [(c, p) for c, p in rows]


def _person_card(c: Credit, p: Person | None) -> dict[str, Any]:
    return {
        "credit_id": c.id,
        "person_id": p.id if p else None,
        "name": (p.name if p else None) or (c.data or {}).get("name") or c.raw_name,
        "role": c.role,
        "character": c.character,
        "photo_url": image_url(((p.data if p else None) or {}).get("profile_file")),
        "popularity": p.popularity if p else None,
        "track_record": _track_summary((c.data or {}).get("track_record"), c.role),
    }


@router.get("/movies/{movie_id}/report")
def get_report(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    from amm.taxonomy.scorecard import load_scorecard

    m = _get_movie(session, movie_id)
    tm = m.tmdb or {}
    sc = _scorecard(session, movie_id)
    card = dict(sc.metrics or {}) if sc else None
    if card:
        card.pop("features", None)
    story = m.story or {}
    syn = story.get("synthesis") or None
    credits = _credits(session, movie_id)
    by_person = {c.person_id: (c, p) for c, p in credits if c.role == "actor" and c.person_id}
    chars = list(
        session.scalars(
            select(Character)
            .where(Character.movie_id == movie_id)
            .order_by(Character.lead_rank.asc().nulls_last(), Character.screen_time_s.desc())
        )
    )
    film = float(m.duration_s or 0) or 1.0
    cast = []
    for ch in chars:
        if not (ch.story_role in STORY_ROLES or ch.is_lead):
            continue
        cp = by_person.get(ch.person_id) if ch.person_id else None
        cast.append(
            {
                "character_id": ch.id,
                "character": ch.character_name,
                "role": ch.story_role,
                "lead_rank": ch.lead_rank,
                "screen_time_s": ch.screen_time_s,
                "screen_share": round(ch.screen_time_s / film, 4),
                "dialogue_s": (ch.stats or {}).get("dialogue_s"),
                "first_appearance_s": ch.first_appearance_s,
                "why": (ch.story or {}).get("why"),
                "actor": _person_card(*cp) if cp else None,
            }
        )
        if len(cast) >= 8:
            break
    crew = [_person_card(c, p) for c, p in credits if c.role in CREW_ROLES]
    crew.sort(key=lambda x: CREW_ROLES.index(x["role"]))
    tx = load_scorecard()
    return {
        "movie": {
            "id": m.id,
            "title": m.title,
            "original_title": m.original_title,
            "year": m.year,
            "languages": list(m.languages or []),
            "duration_s": m.duration_s,
            "poster_url": image_url(tm.get("poster_file")),
            "backdrop_url": image_url(tm.get("backdrop_file")),
            "genres": tm.get("genres") or [],
            "release_date": tm.get("release_date"),
            "overview": tm.get("overview"),
            "tmdb_vote": tm.get("vote_average"),
            "tmdb_votes": tm.get("vote_count"),
        },
        "ready": card is not None,
        "computed_at": sc.created_at.isoformat() if sc else None,
        "scorecard": card,
        "synthesis": (
            {
                k: syn.get(k)
                for k in ("logline", "plot_summary", "genre", "tone", "target_audience", "themes")
            }
            if syn
            else None
        ),
        "cast": cast,
        "crew": crew[:8],
        "comparables": nearest(
            session, movie_id, SCORECARD_VERSION, tx.comparables.k, tx.comparables.min_movies
        ),
    }


# --------------------------------------------------------------------------------------------
# scenes explorer
# --------------------------------------------------------------------------------------------
FLAG_TYPES = {
    "song": ("song", "item_number"),
    "fight": ("fight", "chase"),
    "comedy": ("comedy_track",),
}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        doc: dict[str, Any] = json.loads(path.read_text())
        return doc
    except (OSError, json.JSONDecodeError):
        return {}


def _v(d: Any) -> float | None:
    v = d.get("value") if isinstance(d, dict) else None
    return float(v) if isinstance(v, (int, float)) else None


@router.get("/movies/{movie_id}/scenes/table")
def scenes_table(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from amm.taxonomy.loader import load_scene_types

    _get_movie(session, movie_id)
    labels = {t.id: t.label for t in load_scene_types().scene_types}
    names = {
        c.id: c.character_name or (c.stats or {}).get("label") or f"#{c.id}"
        for c in session.scalars(select(Character).where(Character.movie_id == movie_id))
    }
    doc = _read_json(movie_dir(settings.amm_data_dir, movie_id) / CHARACTERS_JSON)
    present = {int(s["idx"]): s.get("characters") or [] for s in doc.get("scenes") or []}
    songs = [
        (float(s.start_s), float(s.end_s), s.idx)
        for s in session.scalars(select(Song).where(Song.movie_id == movie_id))
    ]
    rows: list[dict[str, Any]] = []
    for sc in session.scalars(select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx)):
        types: dict[str, float] = {}
        for t in sc.scene_types or []:
            if isinstance(t, dict) and t.get("type"):
                types[t["type"]] = max(types.get(t["type"], 0.0), float(t.get("confidence") or 0))
        tl = sorted(types.items(), key=lambda kv: -kv[1])
        s = sc.scores or {}
        rub = s.get("rubric") or {}
        exp, aud, eng, llm = (
            sc.expressed_emotion or {},
            sc.audience_emotion or {},
            sc.engagement or {},
            sc.llm_analysis or {},
        )
        on = sorted(present.get(int(sc.idx), []), key=lambda c: -float(c.get("screen_s") or 0))
        in_song = [i for a, b, i in songs if a < sc.end_s and b > sc.start_s]
        flags = {k: any(types.get(t, 0) >= 0.4 for t in v) for k, v in FLAG_TYPES.items()}
        flags["song"] = flags["song"] or bool(in_song)
        rows.append(
            {
                "idx": sc.idx,
                "start_s": sc.start_s,
                "end_s": sc.end_s,
                "duration_s": round(sc.end_s - sc.start_s, 2),
                "region": sc.region,
                "types": [
                    {"type": k, "label": labels.get(k, k), "confidence": round(v, 2)} for k, v in tl
                ],
                "summary": llm.get("summary") or sc.summary,
                "location": sc.location,
                "time_of_day": sc.time_of_day,
                "narrative": (llm.get("narrative_function") or {}).get("primary"),
                "expressed": {
                    "family": exp.get("family"),
                    "nuance": exp.get("nuance"),
                    "intensity": (exp.get("peak") or {}).get("intensity") or exp.get("intensity"),
                },
                "audience": {"family": aud.get("family"), "nuance": aud.get("nuance")},
                "engagement": {
                    "mean": eng.get("mean"),
                    "peak": eng.get("peak"),
                    "min": eng.get("min"),
                },
                "scores": {
                    "emotion": _v(s.get("emotion")),
                    "rubric": _v(rub),
                    "rubric_id": rub.get("id"),
                    "rubric_label": rub.get("label"),
                    "craft": _v(s.get("craft_overall")),
                    "memorability": _v(s.get("memorability")),
                    "novelty": _v(s.get("novelty")),
                    "skippable": _v(s.get("skippable")),
                    "drag": bool((s.get("drag") or {}).get("flag")),
                },
                "characters": [
                    {
                        "id": c["id"],
                        "name": names.get(int(c["id"]), f"#{c['id']}"),
                        "screen_s": c.get("screen_s"),
                    }
                    for c in on
                    if c.get("id") is not None
                ],
                "flags": flags,
                "song_idx": in_song[0] if in_song else None,
            }
        )
    fams = sorted(
        {r[k]["family"] for r in rows for k in ("expressed", "audience") if r[k]["family"]}
    )
    nuances: dict[str, set[str]] = {}
    for r in rows:
        for k in ("expressed", "audience"):
            if r[k]["family"] and r[k]["nuance"]:
                nuances.setdefault(r[k]["family"], set()).add(r[k]["nuance"])
    seen_types = {t["type"] for r in rows for t in r["types"]}
    counts: dict[int, int] = {}
    for r in rows:
        for c in r["characters"]:
            counts[c["id"]] = counts.get(c["id"], 0) + 1
    return {
        "movie_id": movie_id,
        "rows": rows,
        "facets": {
            "types": [{"type": k, "label": labels[k]} for k in labels if k in seen_types],
            "families": fams,
            "nuances": {k: sorted(v) for k, v in nuances.items()},
            "characters": [
                {"id": i, "name": names.get(i, f"#{i}"), "scenes": n}
                for i, n in sorted(counts.items(), key=lambda kv: -kv[1])[:40]
            ],
        },
    }


# --------------------------------------------------------------------------------------------
# people
# --------------------------------------------------------------------------------------------
@router.get("/movies/{movie_id}/people")
def people(
    movie_id: int,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    m = _get_movie(session, movie_id)
    chars = list_characters(movie_id, session, settings)
    sc = _scorecard(session, movie_id)
    profiles = {c["id"]: c for c in ((sc.metrics or {}).get("characters") or [])} if sc else {}
    roles = {
        c.id: (c.story_role, (c.story or {}).get("why"))
        for c in session.scalars(select(Character).where(Character.movie_id == movie_id))
    }
    credits = {
        c.person_id: (c, p)
        for c, p in _credits(session, movie_id)
        if c.role == "actor" and c.person_id
    }
    out = []
    for c in chars["characters"]:
        prof = profiles.get(c["id"]) or {}
        pid = (c.get("person") or {}).get("id")
        cp = credits.get(pid) if pid else None
        role, why = roles.get(c["id"], (None, None))
        out.append(
            {
                **{
                    k: c[k]
                    for k in (
                        "id",
                        "label",
                        "name",
                        "person",
                        "thumb_url",
                        "screen_time_s",
                        "screen_share",
                        "first_appearance_s",
                        "scenes",
                        "dialogue_s",
                        "lead_rank",
                        "is_lead",
                        "confidence",
                        "rationale",
                        "dialogue",
                    )
                },
                "story_role": role or c.get("lead_role"),
                "story_why": why,
                "emotional_range": prof.get("emotional_range"),
                "presence": prof.get("presence"),
                "credit": _person_card(*cp) if cp else None,
            }
        )
    return {
        "movie_id": movie_id,
        "duration_s": m.duration_s,
        "ready": chars["ready"],
        "scorecard": sc is not None,
        "characters": out,
        "dialogue_source": chars["dialogue_source"],
    }
