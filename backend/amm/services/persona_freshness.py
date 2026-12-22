"""Freshness and image break inside a persona build (P24): load the film history and its tags,
tag the films that appeared since the last build, and add the two traits.

The history goes back to `tagging.start`, not just the 3-year window: an audience's memory of a
type is longer than its current taste. `before` cuts films and outcomes alike, so
`personas.traits_before(date)` stays leakage-free.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from amm.llm.provider import LLMProvider
from amm.services import archetype_tags as at
from amm.services.freshness import History, build_history, freshness_trait
from amm.services.image_break import image_break_trait
from amm.services.persona_llm import resolve_provider
from amm.services.persona_source import Post, imdb_truths
from amm.services.social_source import read_only
from amm.services.tmdb import TmdbClient
from amm.taxonomy.archetypes import ArchetypeTaxonomy, load_archetypes
from amm.taxonomy.personas import Persona, PersonaTaxonomy

log = logging.getLogger(__name__)


def tmdb_for(tax: PersonaTaxonomy, atax: ArchetypeTaxonomy) -> TmdbClient | None:
    """Live TMDB, or recorded responses when personas.yaml `llm` replays fixtures (tests)."""
    if tax.llm.provider == "fixture":
        return at.tmdb_client(Path(tax.llm.fixtures or ".") / "tmdb")
    return at.tmdb_client(rate_per_s=atax.tagging.tmdb_rate_per_s)


def load(
    sf: sessionmaker[Session],
    tax: PersonaTaxonomy,
    before: date,
    *,
    source_engine: Engine | None = None,
    tag: bool = False,
    provider: LLMProvider | str | None = "auto",
    client: TmdbClient | None = None,
    limit: int | None = None,
    retag: Sequence[str] = (),
    progress: at.Progress | None = None,
    atax: ArchetypeTaxonomy | None = None,
) -> History:
    """The tagged history before a date. With `tag`, films without a cached tag are asked about
    first (at most `limit`); a failure there is recorded in `stats`, never raised."""
    atax = atax or load_archetypes()
    with sf() as s:
        imdb = imdb_truths(s)
    with read_only(source_engine or sf.kw["bind"]) as conn:
        hist = at.load_history(conn, tax, atax, before, imdb)
    stats: dict[str, Any] = {}
    if tag:
        try:
            prov = resolve_provider(tax, "film_archetypes") if provider == "auto" else provider
            stats = at.tag_history(
                sf,
                hist,
                atax,
                prov,  # type: ignore[arg-type]
                client or tmdb_for(tax, atax),
                limit=limit,
                retag=retag,
                progress=progress,
            )
        except Exception as exc:
            log.exception("archetype tagging failed")
            stats = {"errors": [f"{type(exc).__name__}: {exc}"[:300]]}
    with sf() as s:
        tags = at.load_tags(s, atax)
    h = build_history(hist.films, tags, tax, atax, before)
    h.stats = {"source": hist.stats, "tagging": stats}
    return h


def add_traits(
    traits: dict[str, Any],
    h: History,
    tax: PersonaTaxonomy,
    persona: Persona,
    as_of: date,
    opinion_posts: Sequence[Post],
    atax: ArchetypeTaxonomy | None = None,
) -> None:
    atax = atax or load_archetypes()
    traits["freshness"] = freshness_trait(h, persona, tax, atax, as_of)
    traits["freshness"]["history"]["tagging"] = h.stats.get("tagging", {})
    traits["image_break"] = image_break_trait(
        h,
        persona,
        atax,
        opinion_posts,
        [(sg.id, sg.label) for sg in tax.segments],
        tax.shrinkage.posts_k,
    )
