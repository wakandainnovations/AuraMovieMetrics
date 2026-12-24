"""Read-only data for audience personas (P23).

Everything runs in a `READ ONLY` transaction (social_source.read_only): these tables belong to
AuraPredictor and AuraSocialMediaService and are never written (CLAUDE.md). Table names come from
personas.yaml / social.yaml (validated plain identifiers) and are always schema-qualified
(`public.<table>` in the shared DB; tests point `source.schema` at a fixture schema).

- `load_films`: `india_movies_data_collection` rows released in the window (± the clash days),
  with the truth order of P22: an entered IMDb rating (our `rating_truths`), then rating_10 with
  a vote band ≥ `truth.min_rating_range`, then (hit target only) hit_flop_avg.
- `load_cast`: supporting cast (billing beyond the five leads) from `actors_data_collection`, and
  each person's role history (films, supporting share, comedy share) for the role flags.
- `load_entities`: tracked_releases + managed_entities: a post's `entity` → film language,
  genres, director, release date, and the rated film it is (folded title, year ± 1).
- `load_posts`: the fan and opinion candidates from every post table (live + history rows) in
  the window, with AuraSentimentAnalyser's label (`mentions_all`, by platform + post id) and
  the coverage counts of everything else; plus each author's post count across all the data.
- `load_feedback`: `film_audience_feedback` aspect summaries with their film's language.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from amm.services.aura_history import norm_name, parse_date
from amm.services.social_text import fold_key
from amm.taxonomy.personas import PersonaTaxonomy
from amm.taxonomy.social import SocialTaxonomy, ident


def _t(schema: str, table: str) -> str:
    return f"{ident(schema)}.{ident(table)}"


def _exists(conn: Connection, schema: str, table: str) -> bool:
    return bool(
        conn.execute(
            text("SELECT to_regclass(:q) IS NOT NULL"), {"q": f"{schema}.{table}"}
        ).scalar()
    )


def _f(x: Any) -> float | None:
    try:
        v = None if x is None else float(x)
    except (TypeError, ValueError):
        return None
    return v


def naive_utc(d: Any) -> datetime | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.astimezone(UTC).replace(tzinfo=None) if d.tzinfo else d
    if isinstance(d, date):
        return datetime.combine(d, datetime.min.time())
    return None


def split_list(raw: str | None) -> list[str]:
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


# --------------------------------------------------------------------------------------------
# Films
# --------------------------------------------------------------------------------------------
@dataclass
class Film:
    key: str
    title: str
    release: date
    languages: list[str]
    genres: list[str]
    rating_10: float | None
    rating_range: int | None
    hit_label: str | None
    budget: float | None
    revenue: float | None
    screens: int | None
    runtime: float | None
    cbfc: str | None
    remake: bool | None
    event_type: str | None
    event_name: str | None
    has_songs: bool | None
    leads: list[str]
    director: str | None
    music_director: str | None
    imdb: float | None = None
    supporting: list[tuple[str, int]] = field(default_factory=list)

    @property
    def language(self) -> str:
        return self.languages[0] if self.languages else ""

    @property
    def year(self) -> int:
        return self.release.year


def truth(film: Film, tax: PersonaTaxonomy) -> tuple[float | None, str | None]:
    """The rating target and where it came from (P22 order); None when only the hit is known."""
    if film.imdb is not None:
        return film.imdb, "imdb"
    ok = film.rating_10 is not None and film.rating_10 > 0
    if ok and (film.rating_range or 0) >= tax.truth.min_rating_range:
        return film.rating_10, "rating_10"
    return None, None


FILM_COLS = (
    "id, movie_name, release_date, language, genre, rating_10, rating_range, hit_flop_avg, "
    "budget, revenue, number_of_screens, runtime, cbfc_rating, remake_of, release_event_type, "
    "release_event_name, first_song_release_date, song_views, lead_actor_1, lead_actor_2, "
    "lead_actor_3, lead_actor_4, lead_actor_5, director, music_director"
)


def _remake(raw: Any) -> bool | None:
    s = str(raw or "").strip()
    if not s:
        return None
    return s.upper() not in ("NOT_REMAKE", "NO", "NONE", "FALSE", "0")


def load_films(
    conn: Connection,
    tax: PersonaTaxonomy,
    lo: date,
    hi: date,
    imdb: dict[tuple[str, int], float],
    table: str | None = None,
) -> list[Film]:
    """Every film released in [lo, hi) (dates are text in this table; parsed as AuraPredictor
    does). `imdb` maps (normalised title, year) → an entered IMDb rating. `table` reads another
    table with the same columns (P24: the previous-movies table)."""
    src = tax.source
    rows = conn.execute(
        text(
            f"SELECT {FILM_COLS} FROM {_t(src.schema_, table or src.films)} "
            "WHERE release_date >= :lo AND release_date < :hi"
        ),
        {"lo": lo.isoformat(), "hi": hi.isoformat()},
    ).mappings()
    out: list[Film] = []
    seen: set[tuple[str, int]] = set()
    for r in rows:
        d = parse_date(r["release_date"])
        if d is None or not (lo <= d < hi) or not r["language"]:
            continue
        k = (norm_name(r["movie_name"]), d.year)
        if k in seen:
            continue
        seen.add(k)
        song = r["first_song_release_date"] or (r["song_views"] or 0) > 0
        out.append(
            Film(
                key=str(r["id"] or f"{k[0]}|{k[1]}"),
                title=str(r["movie_name"]),
                release=d,
                languages=[x.lower() for x in split_list(r["language"])],
                genres=split_list(r["genre"]),
                rating_10=_f(r["rating_10"]),
                rating_range=int(r["rating_range"]) if r["rating_range"] is not None else None,
                hit_label=(str(r["hit_flop_avg"]).lower() if r["hit_flop_avg"] else None),
                budget=_f(r["budget"]) or None,
                revenue=_f(r["revenue"]),
                screens=int(r["number_of_screens"]) if r["number_of_screens"] else None,
                runtime=_f(r["runtime"]) or None,
                cbfc=(str(r["cbfc_rating"]).upper() if r["cbfc_rating"] else None),
                remake=_remake(r["remake_of"]),
                event_type=r["release_event_type"],
                event_name=r["release_event_name"],
                has_songs=bool(song)
                if (r["first_song_release_date"] is not None or r["song_views"] is not None)
                else None,
                leads=[
                    str(r[f"lead_actor_{i}"]).strip() for i in range(1, 6) if r[f"lead_actor_{i}"]
                ],
                director=(str(r["director"]).strip() or None) if r["director"] else None,
                music_director=(str(r["music_director"]).strip() or None)
                if r["music_director"]
                else None,
                imdb=imdb.get(k),
            )
        )
    out.sort(key=lambda f: f.release)
    return out


def imdb_truths(session: Any) -> dict[tuple[str, int], float]:
    """Entered IMDb ratings (our own `rating_truths`) by (normalised title, year)."""
    from amm.db.models import Movie, RatingTruth

    out: dict[tuple[str, int], float] = {}
    for rt, m in session.query(RatingTruth, Movie).join(Movie, Movie.id == RatingTruth.movie_id):
        if rt.imdb_rating is None or not m.year:
            continue
        for t in (m.title, m.original_title):
            if t:
                out[(norm_name(t), int(m.year))] = float(rt.imdb_rating)
    return out


# --------------------------------------------------------------------------------------------
# Supporting cast + role history
# --------------------------------------------------------------------------------------------
@dataclass
class RoleHistory:
    films: int
    supporting: int
    comedy: int

    def flags(self, tax: PersonaTaxonomy) -> list[str]:
        s = tax.supporting
        out = []
        if self.films >= s.character_actor.min_films and self.supporting / self.films >= (
            s.character_actor.min_supporting_share or 0
        ):
            out.append("character_actor")
        if self.films >= s.comedian.min_films and self.comedy / self.films >= (
            s.comedian.min_comedy_share or 0
        ):
            out.append("comedian")
        return out


def load_cast(conn: Connection, tax: PersonaTaxonomy, films: list[Film]) -> dict[str, RoleHistory]:
    """Adds `supporting` (name, billing) to each film; returns the role history of every
    supporting actor (all their rows in the cast table)."""
    src = tax.source
    if not films or not _exists(conn, src.schema_, src.cast):
        return {}
    by_key = {(norm_name(f.title), f.year): f for f in films}
    lo = min(f.release for f in films)
    rows = conn.execute(
        text(
            f"SELECT actor_name, movie_name, release_date, role_position "
            f"FROM {_t(src.schema_, src.cast)} "
            "WHERE role_position >= :b AND release_date >= :lo"
        ),
        {"b": tax.supporting.min_billing, "lo": (lo - timedelta(days=366)).isoformat()},
    )
    names: set[str] = set()
    for r in rows:
        d = parse_date(r.release_date)
        f = by_key.get((norm_name(r.movie_name), d.year)) if d else None
        if f is None or not r.actor_name or r.actor_name in f.leads:
            continue
        if all(n != r.actor_name for n, _ in f.supporting):
            f.supporting.append((str(r.actor_name), int(r.role_position)))
            names.add(str(r.actor_name))
    for f in films:
        f.supporting.sort(key=lambda x: x[1])
    if not names:
        return {}
    hist: dict[str, RoleHistory] = {}
    for r in conn.execute(
        text(
            "SELECT actor_name, count(*) AS n, "
            "count(*) FILTER (WHERE role_position >= :b) AS sup, "
            "count(*) FILTER (WHERE genre ILIKE '%comedy%') AS com "
            f"FROM {_t(src.schema_, src.cast)} WHERE actor_name = ANY(:names) GROUP BY 1"
        ),
        {"b": tax.supporting.min_billing, "names": sorted(names)},
    ):
        hist[str(r.actor_name)] = RoleHistory(int(r.n), int(r.sup), int(r.com))
    return hist


def load_genders(conn: Connection, tax: PersonaTaxonomy, films: list[Film]) -> dict[str, str]:
    """Actor → male | female from the cast table (TMDB's field), to list heroes and heroines
    apart. Never guessed: a name without one, or shared by people of both, is left out."""
    src = tax.source
    names = {n for f in films for n in [*f.leads, *(x for x, _ in f.supporting)]}
    if not names or not _exists(conn, src.schema_, src.cast):
        return {}
    rows = conn.execute(
        text(
            f"SELECT actor_name, min(lower(gender)) AS g FROM {_t(src.schema_, src.cast)} "
            "WHERE actor_name = ANY(:names) AND gender IS NOT NULL "
            "GROUP BY 1 HAVING count(DISTINCT lower(gender)) = 1"
        ),
        {"names": sorted(names)},
    )
    return {str(r.actor_name): str(r.g) for r in rows if r.g in ("male", "female")}


# --------------------------------------------------------------------------------------------
# Entities (what a post's `entity` is)
# --------------------------------------------------------------------------------------------
@dataclass
class Entity:
    name: str
    language: str | None
    genres: list[str]
    director: str | None
    release: date | None
    managed_entity_id: int | None = None
    film_key: str | None = None  # the rated film it is, when it is in the films table


def load_entities(
    conn: Connection, soc: SocialTaxonomy, schema: str, films: list[Film]
) -> dict[str, Entity]:
    src = soc.source
    out: dict[str, Entity] = {}
    rel_t, ent_t = src.releases.table, src.entities.table
    if _exists(conn, schema, ent_t):
        cols = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = :s AND table_name = :t"
                ),
                {"s": schema, "t": ent_t},
            )
        }
        extra = ", ".join(c if c in cols else f"NULL AS {c}" for c in ("genre", "director"))
        for r in conn.execute(
            text(
                f"SELECT id, name, language, release_date, {extra} FROM {_t(schema, ent_t)} "
                "WHERE type = 'MOVIE'"
            )
        ).mappings():
            out[str(r["name"])] = Entity(
                name=str(r["name"]),
                language=(str(r["language"]).lower() if r["language"] else None),
                genres=split_list(r["genre"]),
                director=r["director"],
                release=r["release_date"],
                managed_entity_id=int(r["id"]),
            )
    if _exists(conn, schema, rel_t):
        cols = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = :s AND table_name = :t"
                ),
                {"s": schema, "t": rel_t},
            )
        }
        extra = ", ".join(c if c in cols else f"NULL AS {c}" for c in ("genres", "director"))
        for r in conn.execute(
            text(
                f"SELECT entity_name, title, language, release_date, {extra} "
                f"FROM {_t(schema, rel_t)}"
            )
        ).mappings():
            name = str(r["entity_name"])
            e = out.get(name)
            genres = split_list(r["genres"])
            if e is None:
                out[name] = Entity(
                    name=name,
                    language=(str(r["language"]).lower() if r["language"] else None),
                    genres=genres,
                    director=r["director"],
                    release=r["release_date"],
                )
            else:  # the tracked release is the better-described row
                e.language = (str(r["language"]).lower() if r["language"] else None) or e.language
                e.genres = genres or e.genres
                e.director = r["director"] or e.director
                e.release = r["release_date"] or e.release
    # the rated film each entity is: folded title + year ± 1
    fold = soc.fold
    index: dict[str, list[Film]] = defaultdict(list)
    for f in films:
        index[fold_key(f.title, fold)].append(f)
    for e in out.values():
        cands = index.get(fold_key(e.name, fold), [])
        for f in cands:
            if e.release is None or abs(f.year - e.release.year) <= 1:
                e.film_key = f.key
                if not e.genres:
                    e.genres = list(f.genres)
                if not e.language:
                    e.language = f.language
                break
    return out


# --------------------------------------------------------------------------------------------
# Posts
# --------------------------------------------------------------------------------------------
@dataclass
class Post:
    uid: str  # platform:id
    platform: str
    post_id: str
    text: str | None
    at: datetime
    author: str | None
    entity: str | None
    language: str | None  # the film's language (the row's, else the entity's)
    region: str | None  # canonical predicted_region (None = unknown)
    raw_region: str | None
    intent: str | None
    author_type: str | None
    promo: bool
    repost: bool
    topic: str | None
    category: str | None
    label: str | None  # POSITIVE | NEUTRAL | NEGATIVE (AuraSentimentAnalyser)
    label_score: int | None
    engagement: int
    permalink: str | None
    # filled in later
    kind: str = "other"  # opinion | fan | excluded | dropped | other
    polarity: float | None = None
    polarity_source: str | None = None
    people: set[str] = field(default_factory=set)
    film_key: str | None = None
    genres: list[str] = field(default_factory=list)
    segments: set[str] = field(default_factory=set)
    tags: dict[str, Any] = field(default_factory=dict)
    kw: dict[str, Any] = field(default_factory=dict)  # keyword themes / emotions (fallback)
    flags: list[str] = field(default_factory=list)
    # names found in the text {name: how}; kept in persona_post_signals past the text's life
    text_people: dict[str, str] = field(default_factory=dict)
    stored_words: int | None = None  # word count captured while the text existed
    from_capture: bool = False  # text gone, text signals read back from persona_post_signals

    @property
    def words(self) -> int:
        if self.text:
            return len(self.text.split())
        return self.stored_words or 0

    def readable_first_key(self) -> tuple[int, int]:
        """Sort key for evidence: posts with text first (archived rows keep only a label)."""
        return (0 if (self.text or "").strip() else 1, -self.engagement)

    def to_example(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "platform": self.platform,
            "at": self.at.date().isoformat(),
            "author": self.author,
            "text": (self.text or "")[:280],
            "label": self.label,
            "permalink": self.permalink,
            "entity": self.entity,
        }


@dataclass
class PostData:
    posts: list[Post]
    author_posts: dict[str, int]
    counts: dict[str, Any]


def _mentions_sql(schema: str, soc: SocialTaxonomy) -> str:
    return (
        "SELECT DISTINCT ON (platform, post_id) platform, post_id, sentiment, sentiment_score "
        f"FROM {_t(schema, soc.source.mentions.table)} ORDER BY platform, post_id, id DESC"
    )


def load_posts(
    conn: Connection,
    tax: PersonaTaxonomy,
    soc: SocialTaxonomy,
    lo: datetime,
    hi: datetime,
    entities: dict[str, Entity],
) -> PostData:
    """Fan and opinion candidates posted in [lo, hi), with labels; coverage counts of the rest."""
    schema = tax.source.schema_
    pc = tax.source.post_columns
    g = tax.genuine
    plat_codes = {v: k for k, v in soc.source.mention_platforms.items()}
    have_mentions = _exists(conn, schema, soc.source.mentions.table)
    keep_intents = sorted({*g.opinion_intents, *g.fan_intents})
    posts: list[Post] = []
    author_posts: Counter[str] = Counter()
    counts: dict[str, Any] = {"tables": {}, "missing_tables": []}
    for platform, p in soc.source.platforms.items():
        if not _exists(conn, schema, p.table):
            counts["missing_tables"].append(p.table)
            continue
        tbl = _t(schema, p.table)
        cols = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = :s AND table_name = :t"
                ),
                {"s": schema, "t": p.table},
            )
        }

        def col(name: str | None, alias: str, cols: set[str] = cols) -> str:
            return f"t.{ident(name)} AS {alias}" if name and name in cols else f"NULL AS {alias}"

        author_col = tax.source.author_id.get(platform) or p.author
        if author_col not in cols:
            author_col = p.author
        txt = " || ' ' || ".join(f"coalesce(t.{ident(c)}, '')" for c in p.text if c in cols) or "''"
        eng = (
            " + ".join(
                f"coalesce(t.{ident(c)}, 0)"
                for k, c in p.engagement.items()
                if c in cols and k != "views"
            )
            or "0"
        )
        sel = ", ".join(
            [
                f"t.{ident(p.id)} AS id",
                f"nullif(trim({txt}), '') AS text",
                f"t.{ident(p.time)} AS at",
                col(author_col, "author"),
                col(p.permalink, "permalink"),
                col(p.language, "language"),
                col(p.intent, "intent"),
                col(p.author_type, "author_type"),
                col(p.promo, "promo"),
                col(p.repost, "repost"),
                col(pc["region"], "region"),
                col(pc["topic"], "topic"),
                col(pc["category"], "category"),
                "t.entity AS entity" if "entity" in cols else "NULL AS entity",
                f"({eng}) AS engagement",
            ]
        )
        join = ""
        if have_mentions and platform in plat_codes:
            sel += ", m.sentiment AS label, m.sentiment_score AS label_score"
            join = (
                f" LEFT JOIN ({_mentions_sql(schema, soc)}) m "
                f"ON m.platform = :code AND m.post_id = t.{ident(p.id)}"
            )
        else:
            sel += ", NULL AS label, NULL AS label_score"
        where = f"t.{ident(p.time)} >= :lo AND t.{ident(p.time)} < :hi"
        cand = []
        if p.intent and p.intent in cols:
            cand.append(f"lower(t.{ident(p.intent)}) = ANY(:intents)")
        if p.author_type and p.author_type in cols:
            cand.append(f"lower(t.{ident(p.author_type)}) = ANY(:fan_types)")
        if not cand:
            continue
        params = {
            "lo": lo,
            "hi": hi,
            "intents": keep_intents,
            "fan_types": list(g.fan_author_types),
            "code": plat_codes.get(platform, ""),
        }
        rows = conn.execute(
            text(f"SELECT {sel} FROM {tbl} t{join} WHERE {where} AND ({' OR '.join(cand)})"),
            params,
        ).mappings()
        n = 0
        for r in rows:
            at = naive_utc(r["at"])
            if at is None:
                continue
            ent = entities.get(str(r["entity"])) if r["entity"] else None
            lang = (str(r["language"]).lower() if r["language"] else None) or (
                ent.language if ent else None
            )
            posts.append(
                Post(
                    uid=f"{platform}:{r['id']}",
                    platform=platform,
                    post_id=str(r["id"]),
                    text=r["text"],
                    at=at,
                    author=f"{platform}:{r['author']}" if r["author"] else None,
                    entity=r["entity"],
                    language=lang,
                    region=tax.region(r["region"]),
                    raw_region=r["region"],
                    intent=(str(r["intent"]).lower() if r["intent"] else None),
                    author_type=(str(r["author_type"]).lower() if r["author_type"] else None),
                    promo=bool(r["promo"]),
                    repost=bool(r["repost"]),
                    topic=(str(r["topic"]).lower() if r["topic"] else None),
                    category=(str(r["category"]).lower() if r["category"] else None),
                    label=(str(r["label"]).upper() if r["label"] else None),
                    label_score=r["label_score"],
                    engagement=int(r["engagement"] or 0),
                    permalink=r["permalink"],
                )
            )
            n += 1
        # coverage: every row in the window by its film's language, and authors' history
        lang_col = f"lower(t.{ident(p.language)})" if p.language and p.language in cols else "NULL"
        ents = _entity_lang_sql(conn, schema, soc)
        agg = conn.execute(
            text(
                f"SELECT coalesce({lang_col}, lower(e.language)) AS lang, count(*) AS n "
                f"FROM {tbl} t LEFT JOIN (SELECT DISTINCT ON (name) name, language "
                f"FROM ({ents}) x) e ON e.name = t.entity WHERE {where} GROUP BY 1"
            ),
            params,
        )
        by_lang = {str(a.lang): int(a.n) for a in agg}
        counts["tables"][p.table] = {"candidates": n, "rows_by_language": by_lang}
        if author_col and author_col in cols:
            for a in conn.execute(
                text(f"SELECT t.{ident(author_col)} AS a, count(*) AS n FROM {tbl} t GROUP BY 1")
            ):
                if a.a:
                    author_posts[f"{platform}:{a.a}"] += int(a.n)
    return PostData(posts, dict(author_posts), counts)


def _entity_lang_sql(conn: Connection, schema: str, soc: SocialTaxonomy) -> str:
    parts = []
    if _exists(conn, schema, soc.source.releases.table):
        parts.append(
            f"SELECT entity_name AS name, language FROM {_t(schema, soc.source.releases.table)}"
        )
    if _exists(conn, schema, soc.source.entities.table):
        parts.append(f"SELECT name, language FROM {_t(schema, soc.source.entities.table)}")
    return " UNION ALL ".join(parts) or "SELECT NULL::text AS name, NULL::text AS language"


# --------------------------------------------------------------------------------------------
# Aspect summaries
# --------------------------------------------------------------------------------------------
@dataclass
class Feedback:
    entity_id: int
    film: str | None
    language: str | None
    polarity: str
    aspect: str
    post_count: int
    analysed_at: datetime | None
    subject: str | None = None  # the person, song or scene it is about
    detail: str = ""  # the summary sentence


def load_feedback(
    conn: Connection, soc: SocialTaxonomy, schema: str, entities: dict[str, Entity]
) -> list[Feedback]:
    t = soc.source.feedback.table
    if not _exists(conn, schema, t):
        return []
    by_id = {e.managed_entity_id: e for e in entities.values() if e.managed_entity_id is not None}
    out = []
    for r in conn.execute(
        text(
            f"SELECT managed_entity_id, polarity, aspect, subject, detail, post_count, analysed_at "
            f"FROM {_t(schema, t)}"
        )
    ).mappings():
        e = by_id.get(r["managed_entity_id"])
        out.append(
            Feedback(
                entity_id=int(r["managed_entity_id"]),
                film=e.name if e else None,
                language=e.language if e else None,
                polarity=str(r["polarity"]),
                aspect=str(r["aspect"]),
                post_count=int(r["post_count"] or 0),
                analysed_at=naive_utc(r["analysed_at"]),
                subject=r["subject"] or None,
                detail=str(r["detail"] or ""),
            )
        )
    return out


# --------------------------------------------------------------------------------------------
# Everything one rebuild needs (loaded once, shared by every persona of the run)
# --------------------------------------------------------------------------------------------
@dataclass
class SourceData:
    as_of: date
    window_start: date
    films: list[Film]
    roles: dict[str, RoleHistory]
    entities: dict[str, Entity]
    posts: list[Post]
    author_posts: dict[str, int]
    feedback: list[Feedback]
    counts: dict[str, Any]
    genders: dict[str, str] = field(
        default_factory=dict
    )  # actor → male | female, as in the cast table


def window(as_of: date, years: int) -> tuple[date, date]:
    try:
        start = as_of.replace(year=as_of.year - years)
    except ValueError:  # 29 February
        start = as_of.replace(year=as_of.year - years, day=28)
    return start, as_of


def load_all(
    conn: Connection,
    tax: PersonaTaxonomy,
    soc: SocialTaxonomy,
    as_of: date,
    imdb: dict[tuple[str, int], float] | None = None,
) -> SourceData:
    """The window's films (± clash days, so a film near the edge still sees its clash) and
    posts, as known before `as_of` (nothing on or after it is read)."""
    start, end = window(as_of, tax.window_years)
    pad = timedelta(days=tax.traits.clash.days)
    films = load_films(conn, tax, start - pad, end, imdb or {})
    roles = load_cast(conn, tax, films)
    genders = load_genders(conn, tax, films)
    entities = load_entities(conn, soc, tax.source.schema_, films)
    pdata = load_posts(
        conn, tax, soc, naive_utc(start) or datetime.min, naive_utc(end) or datetime.max, entities
    )
    feedback = [
        f
        for f in load_feedback(conn, soc, tax.source.schema_, entities)
        if f.analysed_at is None or f.analysed_at < (naive_utc(end) or datetime.max)
    ]
    return SourceData(
        as_of=as_of,
        window_start=start,
        films=films,
        roles=roles,
        entities=entities,
        posts=pdata.posts,
        author_posts=pdata.author_posts,
        feedback=feedback,
        counts=pdata.counts,
        genders=genders,
    )
