"""Track records from AuraPredictor's tables (read-only; always `public.<table>`).

* Actors: `actors_data_collection` rows for the person's TMDB id (one row per film): film count,
  lead roles (billing ≤ 2), mean rating and votes, first/last film, languages, recent films.
* Directors, music directors and leads by name: `india_movies_data_collection` (box office):
  films, hit / average / flop counts and hit rate, mean rating, mean revenue and
  revenue/budget ratio, recent films.

`before` (the film's release date, ISO) limits everything to films released earlier, so a
feature built from it does not leak the film's own result; `career` has no limit.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from amm.services.names import fold

ACTOR_SQL = text(
    """
    SELECT movie_name, release_date, language, role_position, rating, votes, tmdb_movie_id
    FROM public.actors_data_collection
    WHERE tmdb_person_id = :pid
    ORDER BY release_date
    """
)


def _k(col: str) -> str:
    """A column as a letters-only key ("Sam C.S." and "Sam C S" → "samcs")."""
    return f"regexp_replace(lower(coalesce({col}, '')), '[^a-z]', '', 'g')"


BOX_SQL = {
    "director": f"{_k('director')} = :key OR {_k('directors')} LIKE :like",
    "music_director": f"{_k('music_director')} = :key",
    "lead": f":key IN ({_k('lead_actor_1')}, {_k('lead_actor_2')}, {_k('lead_actor_3')})",
}


def _f(x: Any) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def _mean(xs: list[float | None]) -> float | None:
    v = [x for x in xs if x is not None]
    return round(sum(v) / len(v), 3) if v else None


def _date(x: Any) -> str:
    return str(x or "")[:10]


def actor_record(
    s: Session, tmdb_person_id: int, before: str | None, exclude_movie: int | None
) -> dict[str, Any] | None:
    rows = list(s.execute(ACTOR_SQL, {"pid": tmdb_person_id}))
    if not rows:
        return None
    seen: set[Any] = set()
    films = []
    for r in rows:
        k = r.tmdb_movie_id or (r.movie_name, _date(r.release_date))
        if k in seen or (exclude_movie and r.tmdb_movie_id == exclude_movie):
            continue
        seen.add(k)
        films.append(r)

    def summary(fs: list[Any]) -> dict[str, Any]:
        langs: dict[str, int] = {}
        for r in fs:
            if r.language:
                langs[str(r.language)] = langs.get(str(r.language), 0) + 1
        return {
            "films": len(fs),
            "lead_films": sum(
                1 for r in fs if r.role_position is not None and r.role_position <= 2
            ),
            "mean_rating": _mean([_f(r.rating) for r in fs]),
            "mean_votes": _mean([_f(r.votes) for r in fs]),
            "first": _date(fs[0].release_date) if fs else None,
            "last": _date(fs[-1].release_date) if fs else None,
            "languages": dict(sorted(langs.items(), key=lambda kv: -kv[1])[:4]),
            "recent": [
                {
                    "title": r.movie_name,
                    "date": _date(r.release_date),
                    "billing": r.role_position,
                    "rating": _f(r.rating),
                }
                for r in fs[-5:][::-1]
            ],
        }

    prior = [
        r for r in films if not before or (_date(r.release_date) and _date(r.release_date) < before)
    ]
    return {"career": summary(films), "prior": summary(prior)}


def box_office_record(
    s: Session, role: str, name: str, before: str | None, exclude_title: str | None
) -> dict[str, Any] | None:
    where = BOX_SQL.get(role)
    if where is None or not name.strip():
        return None
    sql = text(
        f"""
        SELECT movie_name, release_date, rating_10, revenue, budget, hit_flop_avg, language
        FROM public.india_movies_data_collection
        WHERE {where}
        ORDER BY release_date
        """
    )
    key = re.sub(r"[^a-z]", "", fold(name).lower())
    if len(key) < 4:
        return None
    rows = list(s.execute(sql, {"key": key, "like": f"%{key}%"}))
    if exclude_title:
        rows = [r for r in rows if (r.movie_name or "").lower() != exclude_title.lower()]
    if not rows:
        return None

    def summary(fs: list[Any]) -> dict[str, Any]:
        verdicts = [str(r.hit_flop_avg or "").lower() for r in fs]
        hits, flops, avgs = verdicts.count("hit"), verdicts.count("flop"), verdicts.count("avg")
        judged = hits + flops + avgs
        ratios = [
            _f(r.revenue) / _f(r.budget)  # type: ignore[operator]
            for r in fs
            if _f(r.revenue) and _f(r.budget)
        ]
        return {
            "films": len(fs),
            "hits": hits,
            "average": avgs,
            "flops": flops,
            "hit_rate": round(hits / judged, 3) if judged else None,
            "mean_rating": _mean([_f(r.rating_10) for r in fs]),
            "mean_revenue": _mean([_f(r.revenue) for r in fs]),
            "mean_revenue_budget_ratio": _mean(list(ratios)),
            "recent": [
                {
                    "title": r.movie_name,
                    "date": _date(r.release_date),
                    "verdict": r.hit_flop_avg,
                    "rating": _f(r.rating_10),
                }
                for r in fs[-5:][::-1]
            ],
        }

    prior = [
        r for r in rows if not before or (_date(r.release_date) and _date(r.release_date) < before)
    ]
    return {"career": summary(rows), "prior": summary(prior)}


def tables_available(s: Session) -> bool:
    """Whether AuraPredictor's tables exist in this database (not in a fresh test database)."""
    row = s.execute(
        text(
            "SELECT to_regclass('public.actors_data_collection') IS NOT NULL"
            " AND to_regclass('public.india_movies_data_collection') IS NOT NULL"
        )
    ).scalar()
    return bool(row)


def person_record(
    s: Session,
    *,
    tmdb_person_id: int | None,
    name: str,
    roles: set[str],
    before: str | None,
    tmdb_movie_id: int | None,
    title: str | None,
) -> dict[str, Any]:
    """Everything AuraPredictor knows about this person, for the roles they have here."""
    out: dict[str, Any] = {}
    if tmdb_person_id and "actor" in roles:
        rec = actor_record(s, tmdb_person_id, before, tmdb_movie_id)
        if rec:
            out["acting"] = rec
    if "actor" in roles:
        rec = box_office_record(s, "lead", name, before, title)
        if rec:
            out["as_lead"] = rec
    for role in ("director", "music_director"):
        if role in roles:
            rec = box_office_record(s, role, name, before, title)
            if rec:
                out[role] = rec
    if out:
        out["source"] = "aura_predictor"
        out["before"] = before
    return out
