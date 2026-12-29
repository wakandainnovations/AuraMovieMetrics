"""The rating a film shows in the Library: the one by the persona of its main language, the same
number as on its Outlook page.

Rating a film takes about 0.3 s even when nothing changed, and the Library asks for every film, so
results are kept in memory until something they depend on changes (`_fingerprint`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ModelVersion, Movie, MovieScorecard, PersonaRating, WhistleScore
from amm.services import persona_rating as pr
from amm.services import personas as ps
from amm.services.rating_outlook import language_name
from amm.taxonomy.archetypes import archetypes_hash
from amm.taxonomy.persona_rating import persona_rating_hash

log = logging.getLogger(__name__)
_cache: dict[tuple[str, int], tuple[Any, dict[str, Any] | None]] = {}


def _shared(s: Session) -> tuple[Any, ...]:
    """What every film's rating depends on."""
    active = (
        select(ModelVersion.id).where(ModelVersion.status == "active").order_by(ModelVersion.id)
    )
    return (
        ps.today(),
        persona_rating_hash(),  # the rules, which can change while the server runs
        archetypes_hash(),
        tuple(s.scalars(active)),
        s.scalar(select(func.max(WhistleScore.fetched_at))),
        # every watched film moves what an average film scores (rating_outlook.va_center)
        tuple(s.execute(select(func.max(MovieScorecard.id), func.count(MovieScorecard.id))).one()),
    )


def _fingerprint(s: Session, m: Movie, persona: str, version: int) -> tuple[Any, ...]:
    """The newest stored rating is part of it: when another page rates the film again because an
    input changed, the Library follows."""
    card = select(func.max(MovieScorecard.id)).where(MovieScorecard.movie_id == m.id)
    rated = select(func.max(PersonaRating.id)).where(
        PersonaRating.movie_id == m.id, PersonaRating.persona_id == persona
    )
    return (persona, version, m.updated_at, s.scalar(card), s.scalar(rated))


def main_ratings(
    s: Session, sf: sessionmaker[Session], movies: Iterable[Movie]
) -> dict[int, dict[str, Any]]:
    """Movie id → {value, low, high, persona_id, persona_label}. Films that cannot be rated (not
    analyzed, language unknown, persona not built) are left out."""
    lens: pr.Lens | None = None
    shared: tuple[Any, ...] | None = None
    out: dict[int, dict[str, Any]] = {}
    db = str(sf.kw["bind"].url)
    for m in movies:
        if m.status != "analyzed":
            continue
        code = (m.tmdb or {}).get("original_language") or next(iter(m.languages or []), None)
        language = language_name(code)
        if language is None:
            continue
        lens = lens or pr.Lens(sf)
        persona = pr.default_persona(lens.tax, language)
        version = ps.latest(s, persona) if persona else None
        if persona is None or version is None:
            continue
        shared = shared or _shared(s)
        key = (db, m.id)
        hit = _cache.get(key)
        if hit is None or hit[0] != (shared, _fingerprint(s, m, persona, version.id)):
            try:
                r = pr.rate(lens, m.id, persona)
            except pr.NotRatable as exc:
                log.info("movie %s has no main-language rating: %s", m.id, exc)
                value = None
            except Exception:  # the Library must open without it
                log.exception("the main-language rating of movie %s failed", m.id)
                continue
            else:
                value = {k: r["rating"][k] for k in ("value", "low", "high")} | {
                    "persona_id": r["persona"]["id"],
                    "persona_label": r["persona"]["label"],
                }
            hit = _cache[key] = ((shared, _fingerprint(s, m, persona, version.id)), value)
        if hit[1] is not None:
            out[m.id] = hit[1]
    return out
