"""Cast and crew history computed exactly as AuraPredictor computes it, so a feature that carries
AuraPredictor's name (`*_prior_films_count`, `*_hits_last3`, `*_flops_last3`,
`*_hit_flop_ratio_last3`, `*_movie_count`) holds the number its model would compute for this
film. AuraPredictor's tables are read-only and always written `public.<table>`.

Ported from AuraPredictor (`../AuraPredictor`, commit eab813d):

* `features/build_features.py`: a person's filmography is their `actors_data_collection` rows
  joined to `india_movies_data_collection` on (normalised title, release year), both
  Indian-language, de-duplicated per (title, year). A director's filmography is
  `india_movies_data_collection` rows whose first `directors` entry is that name. Lead actors and
  music directors use the actor filmography (by exact `actor_name`).
* `history.py`: prior films are those strictly before the release date (year-only dates count
  as 1 January), newest first. The last 3 are tiered by revenue / budget: above `hit_max_ratio`
  blockbuster, above `flop_max_ratio` hit, otherwise flop; a film with no budget is neither.
  Hits include blockbusters. Ratio = hits / flops; hits when there is no flop; null when neither.
* `scenarios/handlers.py`: a named person missing from the filmography is a debut (0 prior
  films, no ratio). `*_movie_count` (career films as of the date, also outside the table) comes
  from `india_movies_data_collection`'s own `<slot>_movie_count` columns: the latest earlier
  film's count + 1, else the smallest later count.
* Names are matched exactly (AuraPredictor does not fold them), so `resolve_name()` finds the
  spelling its data uses for our credit.

Thresholds and the window are in predictor.yaml `aura_predictor.history`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from amm.taxonomy.predictor import AuraHistoryCfg

# AuraPredictor constants.INDIAN_LANGUAGES
INDIAN_LANGUAGES = frozenset(
    {
        "hindi", "tamil", "telugu", "malayalam", "kannada", "bengali", "marathi", "punjabi",
        "gujarati", "urdu", "bhojpuri", "odia", "oriya", "assamese", "tulu", "konkani",
        "sanskrit", "kashmiri", "manipuri", "rajasthani", "haryanvi", "chhattisgarhi",
    }
)  # fmt: skip
ROLES = ("lead_actor", "director", "music_director")
# the india_movies_data_collection name / count columns per role (AuraPredictor engine.py)
COUNT_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "lead_actor": tuple((f"lead_actor_{i}", f"lead_actor_{i}_movie_count") for i in range(1, 6)),
    "director": (("director", "director_movie_count"),),
    "music_director": (("music_director", "music_director_movie_count"),),
}
_WS = re.compile(r"\s+")
_FULL = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})")
_YEAR = re.compile(r"^(\d{4})$")


def norm_name(name: str | None) -> str:
    return _WS.sub(" ", (name or "").strip().lower())


def letters(name: str | None) -> str:
    """Letters only, for finding a spelling: "Sam C.S." and "Sam C S" → "samcs"."""
    return re.sub(r"[^a-z]", "", (name or "").lower())


def parse_date(raw: Any) -> date | None:
    """AuraPredictor dates.parse_release_date: ISO date, or a bare year as 1 January."""
    s = str(raw or "").strip()
    m = _FULL.match(s)
    if m:
        y, mo, d = (int(g) for g in m.groups())
        try:
            return date(y, mo, d)
        except ValueError:
            return date(y, 1, 1)
    m = _YEAR.match(s)
    return date(int(m.group(1)), 1, 1) if m else None


def is_indian(language: str | None) -> bool:
    return any(p.strip().lower() in INDIAN_LANGUAGES for p in (language or "").split(","))


def tier(ratio: float | None, cfg: AuraHistoryCfg) -> str | None:
    if ratio is None:
        return None
    if ratio > cfg.hit_max_ratio:
        return "blockbuster"
    if ratio > cfg.flop_max_ratio:
        return "hit"
    return "flop"


def history(films: list[dict[str, Any]], as_of: str | None, cfg: AuraHistoryCfg) -> dict[str, Any]:
    """prior_films_count and the last-N hit / flop summary as of `as_of` (AuraPredictor
    history.prior_films_count + hit_flop_ratio_last_n)."""
    cut = parse_date(as_of)
    prior = (
        [f for f in films if (d := parse_date(f.get("release_date"))) is not None and d < cut]
        if cut
        else []
    )
    prior.sort(key=lambda f: parse_date(f.get("release_date")) or date.min, reverse=True)
    hits = flops = 0
    recent = []
    for f in prior[: cfg.window]:
        budget, revenue = f.get("budget"), f.get("revenue")
        t = tier(float(revenue or 0) / float(budget), cfg) if budget else None
        if t in ("hit", "blockbuster"):
            hits += 1
        elif t is not None:
            flops += 1
        recent.append({"title": f.get("movie_name"), "date": f.get("release_date"), "tier": t})
    ratio = hits / flops if flops else (float(hits) if hits else None)
    return {
        "prior_films_count": len(prior),
        "hits_last3": hits,
        "flops_last3": flops,
        "hit_flop_ratio_last3": None if ratio is None else round(ratio, 4),
        "recent": recent,
    }


def movie_count_as_of(points: list[tuple[str, int]], as_of: str) -> int | None:
    """AuraPredictor handlers.person_movie_count_as_of (dates compared as text, as there)."""
    if not points:
        return None
    earlier = [c for d, c in points if d < as_of]
    if earlier:
        return max(earlier) + 1
    return min(c for _, c in points)


@dataclass
class AuraData:
    """The slices of AuraPredictor's tables one film's people need, loaded once per film."""

    movies: dict[tuple[str, int | None], dict[str, Any]] = field(default_factory=dict)
    directors: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    counts: dict[str, dict[str, list[tuple[str, int]]]] = field(default_factory=dict)

    @staticmethod
    def key(title: str | None, release_date: Any) -> tuple[str, int | None]:
        d = parse_date(release_date)
        return norm_name(title), d.year if d else None


def tables_available(s: Session) -> bool:
    return bool(
        s.execute(
            text(
                "SELECT to_regclass('public.actors_data_collection') IS NOT NULL"
                " AND to_regclass('public.india_movies_data_collection') IS NOT NULL"
            )
        ).scalar()
    )


def load(s: Session) -> AuraData:
    """Every Indian movie (for the title-year index and director filmographies) and the career
    count columns. A few thousand rows: cheaper than one join per person."""
    cols = ", ".join(c for pairs in COUNT_COLUMNS.values() for pair in pairs for c in pair)
    rows = s.execute(
        text(
            "SELECT movie_name, release_date, language, revenue, budget, directors, "
            f"{cols} FROM public.india_movies_data_collection"
        )
    ).mappings()
    data = AuraData(counts={r: defaultdict(list) for r in ROLES})
    directors: dict[str, dict[tuple[str, int | None], dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        if r["release_date"]:
            for role, pairs in COUNT_COLUMNS.items():
                for name_col, count_col in pairs:
                    name = (r[name_col] or "").strip()
                    if name and r[count_col] is not None:
                        data.counts[role][name].append((str(r["release_date"]), int(r[count_col])))
        if not r["language"] or not is_indian(r["language"]):
            continue
        k = AuraData.key(r["movie_name"], r["release_date"])
        film = {
            "movie_name": r["movie_name"],
            "release_date": r["release_date"],
            "revenue": r["revenue"],
            "budget": r["budget"],
        }
        data.movies.setdefault(k, film)
        first = (r["directors"] or "").split(",")[0].strip()
        if first:
            directors[first][k] = film
    data.directors = {p: list(fs.values()) for p, fs in directors.items()}
    return data


def actor_films(s: Session, data: AuraData, actor_name: str) -> list[dict[str, Any]]:
    rows = s.execute(
        text(
            "SELECT movie_name, release_date, language FROM public.actors_data_collection"
            " WHERE actor_name = :n"
        ),
        {"n": actor_name},
    )
    films: dict[tuple[str, int | None], dict[str, Any]] = {}
    for r in rows:
        if not r.language or not is_indian(r.language):
            continue
        k = AuraData.key(r.movie_name, r.release_date)
        if k in data.movies:
            films[k] = data.movies[k]
    return list(films.values())


def resolve_name(
    s: Session, data: AuraData, role: str, name: str, tmdb_person_id: int | None = None
) -> tuple[str | None, str]:
    """(the spelling AuraPredictor's data uses for this person, how it was found). None when
    the person is not in its data: AuraPredictor will treat them as unknown."""
    if not name.strip():
        return None, "no name"
    if tmdb_person_id and role != "director":
        hit = s.execute(
            text(
                "SELECT actor_name FROM public.actors_data_collection WHERE tmdb_person_id = :p"
                " GROUP BY actor_name ORDER BY count(*) DESC LIMIT 1"
            ),
            {"p": tmdb_person_id},
        ).scalar()
        if hit:
            return str(hit), "TMDB id"
    pool = set(data.counts.get(role, {}))
    if role == "director":
        pool |= set(data.directors)
    if name in pool:
        return name, "exact"
    key = letters(name)
    if len(key) < 4:
        return None, "not found"
    same = sorted(p for p in pool if letters(p) == key)
    if same:
        return same[0], "spelling"
    if role != "director":
        hit = s.execute(
            text(
                "SELECT actor_name FROM public.actors_data_collection"
                " WHERE regexp_replace(lower(actor_name), '[^a-z]', '', 'g') = :k"
                " GROUP BY actor_name ORDER BY count(*) DESC LIMIT 1"
            ),
            {"k": key},
        ).scalar()
        if hit:
            return str(hit), "exact" if hit == name else "spelling"
    return None, "not found"


def person(
    s: Session,
    data: AuraData,
    role: str,
    name: str | None,
    as_of: str | None,
    cfg: AuraHistoryCfg,
    tmdb_person_id: int | None = None,
) -> dict[str, Any] | None:
    """Everything AuraPredictor would compute for this person in this role as of `as_of`."""
    if not name:
        return None
    aura_name, how = resolve_name(s, data, role, name, tmdb_person_id)
    used = aura_name or name
    films = data.directors.get(used, []) if role == "director" else actor_films(s, data, used)
    out: dict[str, Any] = history(films, as_of, cfg)
    if not as_of:  # no date to measure "prior" against
        out |= dict.fromkeys(
            ("prior_films_count", "hits_last3", "flops_last3", "hit_flop_ratio_last3")
        )
    out |= {
        "name": aura_name,
        "matched": how,
        "in_filmography": bool(films),
        "movie_count": movie_count_as_of(data.counts.get(role, {}).get(used, []), as_of or "")
        if as_of
        else None,
        "as_of": as_of,
    }
    return out
