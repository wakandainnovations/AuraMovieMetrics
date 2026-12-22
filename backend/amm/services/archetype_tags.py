"""Film archetype tagging (P24): which archetypes (archetypes.yaml) a film is, and how sure.

- **Historical films** (both AuraPredictor film tables, 2005 on, the enabled personas' languages;
  read only) are tagged from metadata: title, genres, lead and director, plus the TMDB overview
  and keywords (services/tmdb, disk-cached), in LLM batches with the taxonomy in the prompt.
- **Our analysed films** are tagged from the P13 scene understanding and movie synthesis, through
  the same prompt and taxonomy (`tag_movie`, run by the `film_archetypes` stage).
- Tags are cached in `film_archetypes` by film and taxonomy version: a re-run only asks about
  films it has not seen. A film the LLM answered with "nothing fits" is cached as [] too.
- `archetype_overrides` holds manual corrections. They win over every tag and survive re-tags.

The outcome of a film is never sent to the LLM, and the prompt forbids using it: the tags feed a
test of whether archetypes predict outcomes. An LLM or TMDB error never fails a persona build; the
films it hit stay untagged and are asked again next time.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Connection, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ArchetypeOverride, FilmArchetypes, Movie, Scene
from amm.llm.prompts import load_prompt
from amm.llm.provider import LLMError, LLMProvider, LLMUnavailable, call_json, purpose_config
from amm.llm.schema import strict_schema
from amm.services.aura_history import norm_name
from amm.services.persona_source import Film, _exists, load_films
from amm.services.tmdb import TmdbClient, TmdbError
from amm.taxonomy.archetypes import ArchetypeTaxonomy
from amm.taxonomy.personas import PersonaTaxonomy
from amm.taxonomy.social import ident

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]
Tag = dict[str, Any]  # {id, weight, confidence, reason}


class _Arch(BaseModel):
    id: str
    weight: float
    confidence: float
    reason: str


class _FilmAnswer(BaseModel):
    film: int
    archetypes: list[_Arch] = Field(default_factory=list)


class _Answers(BaseModel):
    answers: list[_FilmAnswer]


def movie_key(movie_id: int) -> str:
    return f"movie:{movie_id}"


# --------------------------------------------------------------------------------------------
# The films
# --------------------------------------------------------------------------------------------
@dataclass
class HistoryFilms:
    """Every film of the enabled languages since `tagging.start`, oldest first, one row per film
    (the main table wins over the previous-movies table)."""

    films: list[Film]
    tmdb_ids: dict[str, int]
    stats: dict[str, int] = field(default_factory=dict)


def load_history(
    conn: Connection,
    tax: PersonaTaxonomy,
    atax: ArchetypeTaxonomy,
    before: date,
    imdb: dict[tuple[str, int], float] | None = None,
) -> HistoryFilms:
    """Films released before `before` (nothing on or after it is read). Read only."""
    langs = {lang for p in tax.enabled for lang in p.languages}
    lo, src, prev = atax.tagging.start, tax.source, atax.tagging.prev_films
    main = [f for f in load_films(conn, tax, lo, before, imdb or {}) if f.language in langs]
    older: list[Film] = []
    tmdb: dict[str, int] = {}
    if _exists(conn, src.schema_, prev):
        older = [
            f for f in load_films(conn, tax, lo, before, imdb or {}, prev) if f.language in langs
        ]
        for r in conn.execute(
            text(
                f"SELECT id, movie_name, release_date, tmdb_movie_id "
                f"FROM {ident(src.schema_)}.{ident(prev)} WHERE tmdb_movie_id IS NOT NULL"
            )
        ):
            key = str(r.id or f"{norm_name(r.movie_name)}|{str(r.release_date)[:4]}")
            tmdb[key] = int(r.tmdb_movie_id)
    keys = {f.key for f in main}
    names = {(norm_name(f.title), f.year) for f in main}
    out = list(main)
    for f in older:
        if f.key in keys or (norm_name(f.title), f.year) in names:
            continue
        keys.add(f.key)
        out.append(f)
    out.sort(key=lambda f: (f.release, f.key))
    return HistoryFilms(
        out,
        {k: v for k, v in tmdb.items() if k in keys},
        {"main": len(main), "previous": len(older), "films": len(out)},
    )


# --------------------------------------------------------------------------------------------
# Evidence and normalisation
# --------------------------------------------------------------------------------------------
def tmdb_client(offline_dir: Path | None = None, rate_per_s: float = 20.0) -> TmdbClient | None:
    """The shared, disk-cached TMDB client; `offline_dir` replays recorded responses (tests)."""
    if offline_dir is not None:
        return TmdbClient(None, offline_dir, offline=True)
    from amm.core.config import get_settings
    from amm.services.tmdb import image_cache_dir

    st = get_settings()
    token = st.tmdb_api_read_access_token
    if token is None:
        return None
    return TmdbClient(
        token.get_secret_value(), image_cache_dir(st.amm_data_dir), rate_per_s=rate_per_s
    )


def tmdb_facts(client: TmdbClient | None, f: Film, tmdb_id: int | None) -> dict[str, Any]:
    """{tmdb_id, overview, keywords, genres}; empty when TMDB has no such film or is down."""
    if client is None:
        return {}
    try:
        if tmdb_id is None and f.key.startswith("tt"):
            tmdb_id = client.find_imdb(f.key)
        if tmdb_id is None:
            return {}
        d = client.movie_brief(tmdb_id)
    except TmdbError as exc:
        log.debug("TMDB %s: %s", f.key, exc)
        return {"tmdb_id": tmdb_id} if tmdb_id else {}
    return {
        "tmdb_id": tmdb_id,
        "overview": (d.get("overview") or "").strip(),
        "keywords": [k["name"] for k in (d.get("keywords") or {}).get("keywords", [])],
        "genres": [g["name"] for g in d.get("genres") or []],
    }


def film_block(i: int, f: Film, facts: dict[str, Any], atax: ArchetypeTaxonomy) -> str:
    """What the LLM sees of a historical film. Never its rating, revenue or hit label."""
    g = atax.tagging
    genres = f.genres or facts.get("genres") or []
    lines = [
        f"FILM {i}: {f.title} ({f.year}, {f.language})",
        f"genres: {', '.join(genres) or 'unknown'}",
        f"lead: {', '.join(f.leads[:2]) or 'unknown'}; director: {f.director or 'unknown'}",
        f"overview: {(facts.get('overview') or 'none')[: g.overview_chars]}",
    ]
    kws = (facts.get("keywords") or [])[: g.max_keywords]
    if kws:
        lines.append(f"keywords: {', '.join(kws)}")
    return "\n".join(lines)


def normalise(raw: Iterable[dict[str, Any]], atax: ArchetypeTaxonomy) -> list[Tag]:
    """Known ids only, one row each, at most `max_archetypes`, weights summing to 1."""
    best: dict[str, Tag] = {}
    known = set(atax.ids)
    for a in raw:
        w = max(0.0, float(a.get("weight") or 0))
        if a.get("id") not in known or w <= 0:
            continue
        t = {
            "id": a["id"],
            "weight": w,
            "confidence": round(min(1.0, max(0.0, float(a.get("confidence", 1.0)))), 2),
            "reason": " ".join(str(a.get("reason") or "").split())[:300],
        }
        if a["id"] not in best or w > best[a["id"]]["weight"]:
            best[a["id"]] = t
    total = sum(t["weight"] for t in best.values())
    kept = [t for t in best.values() if t["weight"] / total >= atax.tagging.min_weight]
    kept.sort(key=lambda t: (-t["weight"], t["id"]))
    kept = kept[: atax.tagging.max_archetypes]
    total = sum(t["weight"] for t in kept)
    for t in kept:
        t["weight"] = round(t["weight"] / total, 3)
    return kept


# --------------------------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------------------------
def _save(s: Session, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    stmt = insert(FilmArchetypes).values(rows)
    cols = {c: stmt.excluded[c] for c in rows[0] if c not in ("film_key", "taxonomy_version")}
    s.execute(
        stmt.on_conflict_do_update(
            index_elements=["film_key", "taxonomy_version"], set_=cols | {"tagged_at": _now()}
        )
    )


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class TagStore:
    """The usable tags of every film: a manual override first, then our own analysis of the same
    film (matched by TMDB id), then the metadata tag."""

    by_key: dict[str, list[Tag]]
    source: dict[str, str]  # film key → override | analysis | metadata
    min_confidence: float

    def get(self, key: str) -> list[Tag]:
        if self.source.get(key) == "override":
            return self.by_key[key]
        return [t for t in self.by_key.get(key, []) if t["confidence"] >= self.min_confidence]


def load_tags(s: Session, atax: ArchetypeTaxonomy) -> TagStore:
    rows = s.scalars(
        select(FilmArchetypes).where(FilmArchetypes.taxonomy_version == atax.version)
    ).all()
    overrides = {o.film_key: o for o in s.scalars(select(ArchetypeOverride))}
    known = set(atax.ids)
    by_key: dict[str, list[Tag]] = {}
    source: dict[str, str] = {}
    analysed: dict[int, tuple[str, list[Tag]]] = {}
    for r in rows:
        by_key[r.film_key], source[r.film_key] = list(r.archetypes), r.source
        if r.movie_id is not None and r.tmdb_id is not None:
            o = overrides.get(r.film_key)
            tags = list(o.archetypes if o else r.archetypes)
            analysed[r.tmdb_id] = ("override" if o else "analysis", tags)
    for r in rows:
        if r.movie_id is None and r.tmdb_id in analysed:
            source[r.film_key], by_key[r.film_key] = analysed[r.tmdb_id]
    for k, o in overrides.items():
        by_key[k] = [t for t in o.archetypes if t["id"] in known]
        source[k] = "override"
    return TagStore(by_key, source, atax.tagging.min_confidence)


def set_override(
    s: Session,
    film_key: str,
    archetypes: list[dict[str, Any]] | None,
    atax: ArchetypeTaxonomy,
    *,
    note: str | None = None,
    movie_id: int | None = None,
) -> ArchetypeOverride | None:
    """Store a manual correction, or clear it with None. [] means "none of the archetypes"."""
    row = s.get(ArchetypeOverride, film_key)
    if archetypes is None:
        if row is not None:
            s.delete(row)
            s.flush()
        return None
    unknown = sorted({str(a.get("id")) for a in archetypes} - set(atax.ids))
    if unknown:
        raise ValueError(f"unknown archetypes: {', '.join(unknown)}")
    if len({a["id"] for a in archetypes}) != len(archetypes):
        raise ValueError("each archetype can be given once")
    if len(archetypes) > atax.tagging.max_archetypes:
        raise ValueError(f"at most {atax.tagging.max_archetypes} archetypes")
    if any(float(a.get("weight", 1.0)) <= 0 for a in archetypes):
        raise ValueError("weights must be above 0")
    total = sum(float(a.get("weight", 1.0)) for a in archetypes)
    tags = [
        {
            "id": a["id"],
            "weight": round(float(a.get("weight", 1.0)) / total, 3),
            "confidence": 1.0,
            "reason": note or "Set by hand.",
        }
        for a in archetypes
    ]
    tags.sort(key=lambda t: (-t["weight"], t["id"]))
    if row is None:
        row = ArchetypeOverride(film_key=film_key, movie_id=movie_id)
        s.add(row)
    row.archetypes, row.note = tags, note
    s.flush()
    return row


# --------------------------------------------------------------------------------------------
# The LLM call
# --------------------------------------------------------------------------------------------
def _ask(
    provider: LLMProvider,
    purpose: str,
    blocks: Sequence[str],
    atax: ArchetypeTaxonomy,
    sessions: sessionmaker[Session] | None,
    **kw: Any,
) -> tuple[dict[int, list[Tag]], Any]:
    prompt = load_prompt("film_archetypes")
    pc = purpose_config(purpose)
    res = call_json(
        provider,
        prompt.render_system(
            max_archetypes=atax.tagging.max_archetypes, archetypes=atax.prompt_text()
        ),
        prompt.render_user(films="\n\n".join(blocks)),
        strict_schema(_Answers),
        max_tokens=int(pc.get("max_tokens", 8000)),
        effort=pc.get("effort"),
        cache_dir=None,
        purpose=f"{purpose}-v{prompt.version}",
        movie_id=kw.get("movie_id"),
        sessions=sessions,
        model_cls=_Answers,
        budget=kw.get("budget"),
        stage="film_archetypes",
    )
    ans = _Answers.model_validate(res.data)
    return (
        {a.film: normalise([x.model_dump() for x in a.archetypes], atax) for a in ans.answers},
        res,
    )


# --------------------------------------------------------------------------------------------
# Historical films
# --------------------------------------------------------------------------------------------
def tag_history(
    sf: sessionmaker[Session],
    hist: HistoryFilms,
    atax: ArchetypeTaxonomy,
    provider: LLMProvider | None,
    client: TmdbClient | None,
    *,
    limit: int | None = None,
    retag: Iterable[str] = (),
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Tag every film without a cached tag for this taxonomy version (`retag`: film keys to ask
    about again), newest first. Returns run stats; stops at `tagging.budget_usd`."""
    again = set(retag)
    with sf() as s:
        done = set(
            s.scalars(
                select(FilmArchetypes.film_key).where(
                    FilmArchetypes.taxonomy_version == atax.version
                )
            )
        )
    missing = [f for f in reversed(hist.films) if f.key not in done or f.key in again]
    todo = missing if limit is None else missing[:limit]
    stats: dict[str, Any] = {
        "films": len(hist.films),
        "cached": len(hist.films) - len(missing),
        "tagged_now": 0,
        "empty": 0,
        "with_overview": 0,
        "calls": 0,
        "cost_usd": 0.0,
        "errors": [],
        "model": getattr(provider, "model", None),
    }
    if provider is None or not todo:
        stats["untagged"] = len(missing)
        return stats
    prov = provider
    cfg = atax.tagging
    batches = [todo[i : i + cfg.batch] for i in range(0, len(todo), cfg.batch)]
    lock, stop = threading.Lock(), threading.Event()

    def run(batch: list[Film]) -> None:
        if stop.is_set():
            return
        with lock:
            if stats["cost_usd"] >= cfg.budget_usd:
                if not stop.is_set():
                    stats["errors"].append(f"budget ${cfg.budget_usd:.2f} reached")
                stop.set()
                return
        facts = {
            f.key: x
            for f, x in zip(
                batch,
                tmdb.map(lambda f: tmdb_facts(client, f, hist.tmdb_ids.get(f.key)), batch),
                strict=True,
            )
        }
        blocks = [film_block(i + 1, f, facts[f.key], atax) for i, f in enumerate(batch)]
        try:
            by_n, res = _ask(prov, "film_archetypes", blocks, atax, sf)
        except LLMError as exc:
            with lock:
                stats["errors"].append(str(exc)[:200])
                if isinstance(exc, LLMUnavailable) or len(stats["errors"]) >= 5:
                    stop.set()
            return
        rows = []
        for i, f in enumerate(batch):
            if i + 1 not in by_n:
                continue  # not answered: asked again next run
            x = facts[f.key]
            rows.append(
                {
                    "film_key": f.key,
                    "taxonomy_version": atax.version,
                    "source": "metadata",
                    "movie_id": None,
                    "tmdb_id": x.get("tmdb_id") or hist.tmdb_ids.get(f.key),
                    "title": f.title,
                    "release_date": f.release,
                    "language": f.language,
                    "archetypes": by_n[i + 1],
                    "evidence": {
                        "overview": bool(x.get("overview")),
                        "keywords": len(x.get("keywords") or []),
                        "genres": f.genres,
                        "definitions": atax.definitions_hash(),
                        "block": hashlib.sha256(blocks[i].split(":", 1)[1].encode()).hexdigest()[
                            :16
                        ],
                    },
                    "model": res.model,
                    "cost_usd": round(res.cost_usd / len(batch), 6),
                }
            )
        with sf.begin() as s:
            _save(s, rows)
        with lock:
            stats["calls"] += 1
            stats["cost_usd"] += res.cost_usd
            stats["tagged_now"] += len(rows)
            stats["empty"] += sum(1 for r in rows if not r["archetypes"])
            stats["with_overview"] += sum(1 for r in rows if r["evidence"]["overview"])
            if progress:
                progress(
                    stats["calls"] / len(batches),
                    f"{stats['tagged_now']}/{len(todo)} films tagged, ${stats['cost_usd']:.3f}",
                )

    with ThreadPoolExecutor(cfg.tmdb_workers) as tmdb, ThreadPoolExecutor(cfg.workers) as ex:
        list(ex.map(run, batches))
    stats["cost_usd"] = round(stats["cost_usd"], 4)
    stats["untagged"] = len(missing) - stats["tagged_now"]
    return stats


# --------------------------------------------------------------------------------------------
# Our analysed films
# --------------------------------------------------------------------------------------------
def movie_block(m: Movie, scenes: Sequence[Scene]) -> str | None:
    """The film as P13 understood it; None before the synthesis exists."""
    syn = (m.story or {}).get("synthesis") or {}
    if not syn.get("plot_summary"):
        return None

    def points(k: str) -> str:
        return "; ".join(str(x.get("point") or x) for x in (syn.get(k) or [])[:6])

    genre, tone = syn.get("genre") or {}, syn.get("tone") or {}
    length: dict[str, float] = defaultdict(float)
    types: Counter[str] = Counter()
    for sc in scenes:
        for g in (sc.llm_analysis or {}).get("genre_mix") or []:
            length[str(g["genre"])] += float(g["weight"]) * (sc.end_s - sc.start_s)
        for t in sc.scene_types or []:
            if isinstance(t, dict) and float(t.get("confidence") or 0) >= 0.5:
                types[str(t["type"])] += 1
    total = sum(length.values()) or 1.0
    mix = ", ".join(
        f"{k} {v / total:.0%}" for k, v in sorted(length.items(), key=lambda x: -x[1])[:6]
    )
    roles = "; ".join(
        f"{r.get('name')}: {r.get('role')}" for r in ((m.story or {}).get("roles") or [])[:8]
    )
    langs = ", ".join(m.languages or []) or "unknown"
    return "\n".join(
        [
            f"FILM 1: {m.title} ({m.year or 'year unknown'}, {langs})",
            f"genres: {', '.join([str(genre.get('primary')), *(genre.get('secondary') or [])])}",
            f"tone: {json.dumps(tone, ensure_ascii=False)[:300]}",
            f"overview: {syn.get('logline') or ''}\n{syn['plot_summary']}",
            f"themes: {points('themes')}",
            f"roles: {roles or 'unknown'}",
            f"genre mix by screen time: {mix or 'unknown'}",
            "scene types: " + (", ".join(f"{k} x{v}" for k, v in types.most_common(12)) or "none"),
        ]
    )


def tag_movie(
    sf: sessionmaker[Session],
    movie_id: int,
    atax: ArchetypeTaxonomy,
    provider: LLMProvider,
    *,
    force: bool = False,
    budget: Any = None,
) -> dict[str, Any]:
    """Tag one of our films from its synthesis. Cached while the synthesis and the taxonomy
    version are unchanged."""
    with sf() as s:
        m = s.get(Movie, movie_id)
        if m is None:
            raise ValueError(f"movie {movie_id} not found")
        scenes = list(s.scalars(select(Scene).where(Scene.movie_id == movie_id)))
        block = movie_block(m, scenes)
        if block is None:
            return {"status": "no_synthesis", "archetypes": [], "cost_usd": 0.0}
        digest = hashlib.sha256(block.encode()).hexdigest()[:16]
        old = s.get(FilmArchetypes, (movie_key(movie_id), atax.version))
        if old is not None and old.evidence.get("block") == digest and not force:
            return {"status": "cached", "archetypes": old.archetypes, "cost_usd": 0.0}
        title, tmdb_id = m.title, m.tmdb_id
        lang = m.languages[0] if m.languages else None
    by_n, res = _ask(
        provider, "movie_archetypes", [block], atax, sf, movie_id=movie_id, budget=budget
    )
    tags = by_n.get(1, [])
    with sf.begin() as s:
        _save(
            s,
            [
                {
                    "film_key": movie_key(movie_id),
                    "taxonomy_version": atax.version,
                    "source": "analysis",
                    "movie_id": movie_id,
                    "tmdb_id": tmdb_id,
                    "title": title,
                    "release_date": None,
                    "language": lang,
                    "archetypes": tags,
                    "evidence": {
                        "from": "movie synthesis + scene understanding (P13)",
                        "definitions": atax.definitions_hash(),
                        "block": digest,
                    },
                    "model": res.model,
                    "cost_usd": round(res.cost_usd, 6),
                }
            ],
        )
    return {"status": "tagged", "archetypes": tags, "cost_usd": res.cost_usd, "model": res.model}


def movie_view(s: Session, m: Movie, atax: ArchetypeTaxonomy) -> dict[str, Any]:
    """A film's archetypes for the API: the override when there is one, else the analysis tag;
    the automatic answer stays visible beside an override."""
    row = s.get(FilmArchetypes, (movie_key(m.id), atax.version))
    ov = s.get(ArchetypeOverride, movie_key(m.id))

    def view(tags: list[Tag]) -> list[dict[str, Any]]:
        return [
            {**t, "label": atax.label(t["id"]), "used": t["confidence"] >= floor}
            for t in tags
            if t["id"] in atax.ids
        ]

    floor = atax.tagging.min_confidence
    auto = view(list(row.archetypes)) if row else []
    if ov is not None:
        status, tags = "override", view(list(ov.archetypes))
    elif row is not None:
        status, tags = "tagged", auto
    else:
        status, tags = "not_tagged", []
    has_syn = bool(((m.story or {}).get("synthesis") or {}).get("plot_summary"))
    return {
        "movie_id": m.id,
        "taxonomy_version": atax.version,
        "status": status,
        "archetypes": tags,
        "automatic": auto,
        "note": ov.note if ov else None,
        "model": row.model if row else None,
        "tagged_at": row.tagged_at.isoformat() if row else None,
        "why": None
        if status != "not_tagged"
        else (
            "Run the film_archetypes stage to tag this film."
            if has_syn
            else "Needs the movie synthesis (P13) first."
        ),
        "options": [{"id": a.id, "label": a.label} for a in atax.archetypes],
        "max_archetypes": atax.tagging.max_archetypes,
    }
