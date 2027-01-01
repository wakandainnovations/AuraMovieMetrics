"""Films of which only a part was analysed, such as a download that was cut short. Their scores are
right for that part, but they say little about the film and teach the learning nothing."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.db.models import Movie
from amm.taxonomy.learning import LearningTaxonomy, load_learning


def header_length_s(m: Movie) -> float | None:
    """The length the file claims. A cut-off file keeps the header of the whole film, and
    `movies.duration_s` is then what could be watched."""
    rate = (m.codec_info or {}).get("bit_rate")
    return m.file_size_bytes * 8 / float(rate) if rate and m.file_size_bytes else None


def partial(m: Movie, cfg: LearningTaxonomy | None = None) -> dict[str, Any] | None:
    """What was analysed of the film, or None when that is (nearly) all of it or unknown."""
    min_share = (cfg or load_learning()).partial_film.min_share
    done = m.duration_s
    if not done:
        return None
    claimed = header_length_s(m)
    runtime = 60 * float((m.tmdb or {}).get("runtime") or 0) or None
    if claimed and done < min_share * claimed:
        full, why = claimed, "The file stops early, as when a download is cut short."
    elif runtime and done < min_share * runtime:
        full, why = runtime, "The file is much shorter than the film's running time on TMDB."
    else:
        return None
    full = runtime if runtime and done < min_share * runtime else full
    return {
        "analysed_s": round(done, 1),
        "full_s": round(full, 1),
        "share": round(done / full, 3),
        "why": why,
    }


def teaches(m: Movie, cfg: LearningTaxonomy) -> bool:
    """Whether the learning may use this film."""
    return m.tmdb_id not in cfg.leave_out and partial(m, cfg) is None


def taught_nothing(s: Session, movie_ids: Sequence[int], cfg: LearningTaxonomy) -> set[int]:
    return {
        m.id for m in s.scalars(select(Movie).where(Movie.id.in_(movie_ids))) if not teaches(m, cfg)
    }
