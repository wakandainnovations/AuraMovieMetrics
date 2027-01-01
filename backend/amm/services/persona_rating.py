"""A film's rating under one audience persona (P25). docs/API.md "Persona rating".

- `Lens` loads what every rating shares (film history, tags, audience posts) once and lazily.
- `movie_facts` turns our analysis of a film into the `Facts` the terms read.
- `rate` scores the film for a persona: its sub-audiences and "everyone else" each get their own
  terms, and the headline is their share-weighted mean, so the breakdown always adds up.

Traits. The newest persona version, with the film's own posts taken out of the people and
cross-language sentiment. `before_release` uses traits, posts and films from before the release
day only. That mode is automatic for a film whose own outcome is in the persona's data. The rating
is made before anything is shown to an audience, so posts, trailers and teasers about the film are
never an input. A stored result is returned while its inputs are unchanged.

Target. A rating is good when it lands close to the film's Whistle (services/whistle.py). With an
active Whistle calibration the base rate is the audience's Whistle level and the weights are the
calibration's, both without this film's own score. Without one it is P25's IMDb-style base rate.
A film we watched also gets what the misses of the other watched films taught (services/learned.py).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import ModelVersion, Movie, PersonaRating, PersonaVersion
from amm.services import archetype_tags as at
from amm.services import direction_appeal as da
from amm.services import learned as ln
from amm.services import persona_capture as cap
from amm.services import persona_freshness as pf
from amm.services import personas as ps
from amm.services import predictor_features as feat
from amm.services import rating_outlook as ro
from amm.services import whistle as wh
from amm.services.aura_history import norm_name, parse_date
from amm.services.freshness import History, build_history
from amm.services.movie_scorecard import ELEMENTS
from amm.services.persona_market import (
    Surroundings,
    log_similarity,
    surround,
    without_entity,
)
from amm.services.persona_reception import check
from amm.services.persona_signals import film_in
from amm.services.persona_source import (
    Feedback,
    Film,
    imdb_truths,
    load_all,
    load_feedback,
    truth,
    window,
)
from amm.services.persona_terms import (
    Facts,
    FilmTerms,
    Market,
    Part,
    PersonIndex,
    Scored,
    Term,
    Weights,
    archetype_themes,
    combine,
    default_weights,
    facts_of,
    percentile,
    score_audience,
    segment_shares,
)
from amm.services.persona_traits import _r
from amm.services.social_source import read_only
from amm.taxonomy.archetypes import ArchetypeTaxonomy, archetypes_hash, load_archetypes
from amm.taxonomy.direction_appeal import load_direction_appeal
from amm.taxonomy.outlook import load_outlook
from amm.taxonomy.persona_rating import (
    PersonaRatingTaxonomy,
    load_persona_rating,
    persona_rating_hash,
)
from amm.taxonomy.personas import Persona, PersonaTaxonomy, load_personas
from amm.taxonomy.social import load_social

log = logging.getLogger(__name__)
KIND = "persona_rating"
POSTER_SIZE = "w342"


class NotRatable(Exception):
    """The film or persona lacks something a rating needs; the message says what."""


# --------------------------------------------------------------------------------------------
# Shared data
# --------------------------------------------------------------------------------------------
class Lens:
    def __init__(
        self,
        sf: sessionmaker[Session],
        *,
        source_engine: Engine | None = None,
        tax: PersonaTaxonomy | None = None,
        cfg: PersonaRatingTaxonomy | None = None,
        atax: ArchetypeTaxonomy | None = None,
        today: date | None = None,
    ) -> None:
        self.sf = sf
        self.engine: Engine = source_engine or sf.kw["bind"]
        self.tax = tax or load_personas()
        self.cfg = cfg or load_persona_rating()
        self.atax = atax or load_archetypes()
        self.today = today or ps.today()
        self._sur: Surroundings | None = None
        self._hist: dict[date, History] = {}
        self._prep: dict[date, ps.Prepared] = {}
        self._tags: at.TagStore | None = None
        self.tmdb_ids: dict[str, int] = {}

    @property
    def tags(self) -> at.TagStore:
        if self._tags is None:
            with self.sf() as s:
                self._tags = at.load_tags(s, self.atax)
        return self._tags

    @property
    def surroundings(self) -> Surroundings:
        if self._sur is None:
            with self.sf() as s:
                imdb = imdb_truths(s)
            with read_only(self.engine) as conn:
                h = at.load_history(
                    conn, self.tax, self.atax, self.today + timedelta(days=366), imdb
                )
            self.tmdb_ids = h.tmdb_ids
            self._sur = Surroundings(h.films, self.tax, self.cfg, self.today)
        return self._sur

    def add_films(self, films: Sequence[Film]) -> None:
        """Announced films the film table does not have yet: they clash with each other."""
        have = {(norm_name(f.title), f.language, f.year) for f in self.surroundings.films}
        new = [f for f in films if (norm_name(f.title), f.language, f.year) not in have]
        self._sur = Surroundings([*self.surroundings.films, *new], self.tax, self.cfg, self.today)
        self._hist.clear()
        self._tags = None

    def history(self, before: date) -> History:
        if before not in self._hist:
            self._hist[before] = build_history(
                self.surroundings.films, self.tags, self.tax, self.atax, before
            )
        return self._hist[before]

    def forget(self, before: date) -> None:
        """Drop a cached history (the backtest needs hundreds, once each)."""
        self._hist.pop(before, None)

    def prepared(self, as_of: date) -> ps.Prepared:
        """The posts and films known before a day, classified (captured tags; no LLM call)."""
        if as_of not in self._prep:
            soc = load_social()
            with self.sf() as s:
                imdb = imdb_truths(s)
            with read_only(self.engine) as conn:
                data = load_all(conn, self.tax, soc, as_of, imdb)
            self._prep[as_of] = ps.prepare(
                data, self.tax, soc, self.tax.enabled, None, stored=cap.load_stored(self.sf)
            )
        return self._prep[as_of]

    def drop(self, as_of: date) -> None:
        """Forget the posts and history of one day."""
        self._prep.pop(as_of, None)
        self.forget(as_of)

    def persona(self, pid: str) -> Persona:
        p = self.tax.persona(pid)
        if not p.enabled:
            raise NotRatable(f"{p.label} is disabled in personas.yaml")
        return p


# --------------------------------------------------------------------------------------------
# The film
# --------------------------------------------------------------------------------------------
@dataclass
class Subject:
    movie_id: int | None  # None: a film we have not analysed (P26)
    facts: Facts
    entity: str | None
    outlook: dict[str, Any]
    source: Film | None = None  # its row in the film tables, when it has one
    whistle: str | None = None  # its slug on whistle-site: left out of its own prediction

    @property
    def key(self) -> str | None:
        return self.source.key if self.source else None


def _keyword_count(text: str, keywords: Sequence[str]) -> int:
    alt = "|".join(re.escape(k.lower()) for k in sorted(keywords, key=len, reverse=True))
    return len(re.findall(rf"(?<!\w)(?:{alt})(?!\w)", text.lower())) if alt else 0


def film_themes(
    tags: Sequence[dict[str, Any]], card: dict[str, Any], synopsis: str, lens: Lens
) -> dict[str, dict[str, Any]]:
    """The sensitive themes of a film we analysed, each with the strongest evidence for it."""
    c = lens.cfg.themes
    out = archetype_themes(tags, lens.cfg, lens.atax.label)

    def put(theme: str, strength: float, why: str) -> None:
        if strength > out.get(theme, {}).get("strength", 0.0):
            out[theme] = {"strength": round(min(1.0, strength), 3), "why": why}

    dims = ((card.get("metrics") or {}).get("certification") or {}).get("dimensions") or {}
    for dim, theme in c.certification.items():
        v = (dims.get(dim) or {}).get("value")
        if v:
            put(theme, float(v) / c.full_at, f"measured {dim} {float(v):.0f}/100")
    for th in lens.tax.themes:
        if th.id in c.keyword_themes:
            n = _keyword_count(synopsis, th.keywords)
            if n:
                put(th.id, n / c.mentions_full, f"{n} mentions in the plot")
    return out


def _source_row(lens: Lens, title: str, release: date | None, imdb_id: str | None) -> Film | None:
    for f in lens.surroundings.films:
        if imdb_id and f.key == imdb_id:
            return f
        if (
            release is not None
            and abs((f.release - release).days) <= 60
            and norm_name(f.title) == norm_name(title)
        ):
            return f
    return None


def movie_facts(s: Session, movie_id: int, lens: Lens) -> Subject:
    m = s.get(Movie, movie_id)
    if m is None:
        raise LookupError(movie_id)
    o = ro.outlook(s, movie_id)
    inp = feat.gather(s, movie_id)
    sc = ro.latest_scorecard(s, movie_id)
    card = (sc.metrics if sc else None) or {}
    tmdb, syn = m.tmdb or {}, (m.story or {}).get("synthesis") or {}
    match = (m.social or {}).get("match") or {}
    release = parse_date(tmdb.get("release_date") or match.get("release_date"))
    title = str(tmdb.get("title") or m.title or f"Movie {movie_id}")
    lang = ro.language_name(tmdb.get("original_language") or next(iter(m.languages or []), None))
    if lang is None:
        raise NotRatable("The film's language is unknown: match it to TMDB or set its language.")
    row = _source_row(lens, title, release, tmdb.get("imdb_id"))
    view = at.movie_view(s, m, lens.atax)
    tags = [t for t in view["archetypes"] if t.get("used", True)]

    def name(p: feat.PersonIn | None) -> str | None:
        return None if p is None else str((p.aura or {}).get("name") or p.name)

    cast = [n for p in ([inp.lead] if inp.lead else []) + inp.supporting if (n := name(p))]
    band = ((card.get("metrics") or {}).get("certification") or {}).get("band")
    est = o.get("estimate")
    rating = card.get("rating") or {}
    scores = {k: float(v["value"]) for k, v in (rating.get("components") or {}).items()
              if v and v.get("value") is not None}  # fmt: skip
    parts = ((card.get("metrics") or {}).get("craft") or {}).get("parts") or {}
    scores |= {f"craft.{k}": float(v["value"]) for k, v in parts.items()
               if v and v.get("value") is not None}  # fmt: skip
    whole = card.get("metrics") or {}
    scores |= {k: float(whole[k]["value"]) for k in ("first_half", "second_half", "pacing")
               if (whole.get(k) or {}).get("value") is not None}  # fmt: skip
    scores |= {k: float(whole[f"judged_{k}"]["value"]) for k in ELEMENTS
               if (whole.get(f"judged_{k}") or {}).get("value") is not None}  # fmt: skip
    families = ((card.get("metrics") or {}).get("variety") or {}).get("inputs", {}).get(
        "families"
    ) or {}
    tot = sum(families.values())
    synopsis = " ".join(str(syn.get(k) or "") for k in ("plot_summary", "logline", "themes"))
    facts = Facts(
        title=title,
        release=release or (row.release if row else None),
        language=lang,
        genres=[str(g) for g in tmdb.get("genres") or []]
        or (list(row.genres) if row else [])
        or [str(g) for g in [(syn.get("genre") or {}).get("primary")] if g],
        leads=cast[:5] or (list(row.leads) if row else []),
        director=name(inp.director) or (row.director if row else None),
        music_director=name(inp.music_director) or (row.music_director if row else None),
        supporting=cast[5:],
        runtime=float(tmdb.get("runtime") or (m.duration_s or 0) / 60) or None,
        has_songs=bool(inp.songs) if card else None,
        cbfc=(row.cbfc if row and row.cbfc else None) or (str(band).split()[0] if band else None),
        cbfc_note="" if row and row.cbfc else "Our indicative certificate, not the board's.",
        remake=row.remake if row else None,
        event_type=row.event_type if row else None,
        budget=row.budget if row else None,
        tags=tags,
        themes=film_themes(tags, card, synopsis, lens),
        emotions={k: float(v) / tot for k, v in families.items()} if tot else {},
        scores=scores,
        craft_points=None if est is None else float(est["residual"]),
        craft_why=(
            str(o.get("why") or "No scorecard yet.")
            if est is None
            else f"Our virtual audience rates it {est['va_rating']} / 10. "
            + (
                f"Calibrated on real ratings ({est['model_version']})."
                if est["status"] == "calibrated"
                else "Provisional: not calibrated on real ratings yet."
            )
        ),
    )
    own = wh.find(s, m)
    return Subject(
        movie_id,
        facts,
        match.get("entity_name") or (own.aura_name if own else None),
        o,
        row,
        own.slug if own else None,
    )


# --------------------------------------------------------------------------------------------
# The model
# --------------------------------------------------------------------------------------------
@dataclass
class Model:
    version: str | None
    weights: Weights
    status: str  # whistle | fitted | default
    mae: float | None
    note: str = ""
    level: float | None = None  # the audience's Whistle level: replaces the base rate
    peers: list[float] | None = None  # Whistle scores of the audience's other films


def model_versions(s: Session, persona_id: str) -> list[ModelVersion]:
    rows = s.scalars(
        select(ModelVersion).where(ModelVersion.kind == KIND).order_by(ModelVersion.id.desc())
    )
    return [v for v in rows if (v.weights or {}).get("persona") == persona_id]


def active_model(s: Session, persona_id: str) -> ModelVersion | None:
    return next((v for v in model_versions(s, persona_id) if v.status == "active"), None)


def persona_model(s: Session, persona_id: str, cfg: PersonaRatingTaxonomy) -> Model:
    """The persona's own fit (P25), else the defaults: what is used without Whistle."""
    vs = model_versions(s, persona_id)
    act = next((v for v in vs if v.status == "active"), None)
    if act is not None and act.weights["accepted"].get("rating"):
        mae = act.report["rating"]["loo_mae"]["fitted"]
        return Model(act.version, dict(act.weights["rating"]), "fitted", mae, act.note or "")
    base = default_weights(cfg)
    for v in vs:  # no active fit: the defaults' measured error is still the honest interval
        mae = ((v.report.get("rating") or {}).get("loo_mae") or {}).get("default")
        if mae is not None:
            return Model(None, base, "default", float(mae))
    return Model(None, base, "default", None)


def model_for(
    s: Session, persona: Persona, cfg: PersonaRatingTaxonomy, tax: PersonaTaxonomy,
    whistle: str | None = None,
) -> Model:  # fmt: skip
    """The Whistle calibration without this film (`whistle` = its slug), else the persona's."""
    cal = wh.active(s)
    use = cal.without(whistle, tax.language_weights(persona), cfg) if cal else None
    if cal is None or use is None:
        return persona_model(s, persona.id, cfg)
    note = (
        f"Starts from the Whistle of {len(cal.films) - use.left_out} other films, not watched here"
    )
    note += "; this film's own score is left out." if use.left_out else "."
    return Model(cal.version, use.weights, "whistle", cal.mae, note, use.level, use.peers)


# --------------------------------------------------------------------------------------------
# Similar films
# --------------------------------------------------------------------------------------------
def similarity(
    a: Facts, b: Facts, sa: float | None, sb: float | None, cfg: PersonaRatingTaxonomy
) -> tuple[float, dict[str, float]]:
    """0-1 over whatever both films have, and each part's score."""
    c = cfg.similar
    parts: dict[str, float] = {}
    if a.tags and b.tags:
        x, y = ({t["id"]: float(t["weight"]) for t in f.tags} for f in (a, b))
        dot = sum(v * y.get(k, 0.0) for k, v in x.items())
        parts["archetype"] = dot / math.sqrt(
            sum(v * v for v in x.values()) * sum(v * v for v in y.values())
        )
    ga, gb = ({g.lower() for g in f.genres} for f in (a, b))
    if ga and gb:
        parts["genre"] = len(ga & gb) / len(ga | gb)
    if (h := log_similarity(sa, sb, c.hero_scale_log)) is not None:
        parts["hero_scale"] = h
    ids = set(a.themes) | set(b.themes)
    if ids:
        parts["themes"] = 1 - sum(
            abs(a.themes.get(t, {}).get("strength", 0.0) - b.themes.get(t, {}).get("strength", 0.0))
            for t in ids
        ) / len(ids)
    if a.runtime and b.runtime:
        parts["runtime"] = math.exp(-abs(a.runtime - b.runtime) / c.runtime_scale)
    w = {k: c.weights[k] for k in parts}  # type: ignore[index]
    tot = sum(w.values())
    return (sum(w[k] * v for k, v in parts.items()) / tot if tot else 0.0), parts


def _why_similar(
    a: Facts, b: Facts, parts: dict[str, float], sa: float | None, sb: float | None, lens: Lens
) -> list[str]:
    out = []
    shared = [t["id"] for t in b.tags if any(t["id"] == u["id"] for u in a.tags)]
    if shared:
        out.append("Same type: " + ", ".join(lens.atax.label(x).lower() for x in shared))
    own = {g.lower() for g in a.genres}
    if g := [x for x in b.genres if x.lower() in own]:
        out.append("Genre: " + ", ".join(x.lower() for x in g))
    if parts.get("hero_scale", 0) >= 0.7 and sa and sb:
        out.append(f"Lead at a similar scale (${sb / 1e6:.1f}M against ${sa / 1e6:.1f}M films)")
    floor = lens.cfg.themes.min_strength
    strong = [{t for t, x in f.themes.items() if x["strength"] >= floor} for f in (a, b)]
    both = sorted(strong[0] & strong[1])
    if both:
        out.append("Theme: " + ", ".join(t.replace("_", " ") for t in both))
    if parts.get("runtime", 0) >= 0.7 and b.runtime:
        out.append(f"Similar length ({b.runtime:.0f} min)")
    return out or ["Closest overall, with no single strong match"]


def similar_films(
    subject: Subject, rated: Sequence[tuple[Film, float]], lens: Lens
) -> dict[str, Any]:
    """The closest films among this audience's highest and lowest rated ones."""
    c, f = lens.cfg.similar, subject.facts
    sur = lens.surroundings
    scale = sur.hero_scale(f.leads[0] if f.leads else None, f.release) if f.release else None
    pool = [
        (g, r)
        for g, r in rated
        if g.key != subject.key and norm_name(g.title) != norm_name(f.title)
    ]
    pool.sort(key=lambda x: (x[1], x[0].key))
    k = max(1, round(len(pool) * c.tail)) if len(pool) >= 2 else 0

    def nearest(side: Sequence[tuple[Film, float]]) -> list[dict[str, Any]]:
        rows = []
        for g, r in side:
            gf = facts_of(g, lens.tags.get(g.key), lens.cfg)
            gs = sur.hero_scale(g.leads[0] if g.leads else None, g.release)
            sim, parts = similarity(f, gf, scale, gs, lens.cfg)
            if sim < c.min_similarity:
                continue
            rows.append((sim, r, g, _why_similar(f, gf, parts, scale, gs, lens)))
        rows.sort(key=lambda x: (-x[0], x[2].key))
        return [
            {
                "key": g.key,
                "title": g.title,
                "year": g.year,
                "language": g.language,
                "rating": r,
                "similarity": _r(sim),
                "why": why,
                "poster_url": None,
            }
            for sim, r, g, why in rows[: c.each]
        ]

    return {
        "loved": nearest(pool[len(pool) - k :]),
        "disliked": nearest(pool[:k]),
        "pool": len(pool),
        "rule": f"The closest films in the top and bottom {c.tail:.0%} of this audience's "
        f"{len(pool)} rated films, by type, genre, hero scale, themes and runtime.",
    }


def add_posters(similar: dict[str, Any], lens: Lens) -> None:
    """Poster links from the shared TMDB cache; a film without one keeps `null`."""
    client = pf.tmdb_for(lens.tax, lens.atax)
    if client is None:
        return
    for x in [*similar["loved"], *similar["disliked"]]:
        try:
            tid = lens.tmdb_ids.get(x["key"])
            if tid is None and x["key"].startswith("tt"):
                tid = client.find_imdb(x["key"])
            if tid is None:
                continue
            img = client.image(client.movie_brief(tid).get("poster_path"), POSTER_SIZE)
            if img is not None:
                x["poster_url"] = f"/api/images/tmdb/{POSTER_SIZE}/{img.name}"
        except Exception as exc:  # TMDB down or an unknown film: no poster
            log.info("no poster for %s: %s", x["key"], type(exc).__name__)


# --------------------------------------------------------------------------------------------
# Reading the breakdown
# --------------------------------------------------------------------------------------------
TASTE_TERMS = ("taste", "support", "image_break", "themes", "cross_language", "freshness")


def love_and_dislike(
    breakdown: Sequence[dict[str, Any]], cfg: PersonaRatingTaxonomy
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    parts = [
        {"term": t["id"], "id": p["id"], "label": p["label"], "points": p["points"],
         "why": p["why"]}
        for t in breakdown
        if t["id"] in TASTE_TERMS
        for p in t["parts"]
        if abs(p["points"] or 0) >= cfg.notes.min_points
    ]  # fmt: skip
    parts.sort(key=lambda p: -abs(p["points"]))
    n = cfg.notes.max_items
    return [p for p in parts if p["points"] > 0][:n], [p for p in parts if p["points"] < 0][:n]


def rerank_improvements(
    items: Sequence[dict[str, Any]], shares: dict[str, float], cfg: PersonaRatingTaxonomy
) -> list[dict[str, Any]]:
    """P22's fixes, their gain scaled by how much this audience talks about that part of a film."""
    even = 1 / len(cfg.aspects)
    lo, hi = cfg.rerank
    out = []
    for x in items:
        topic = cfg.improvement_topics.get(x["id"])
        share = shares.get(topic) if topic else None
        k = 1.0 if share is None else min(hi, max(lo, share / even))
        label = cfg.aspects[topic].label if topic else ""
        out.append(
            {
                **x,
                "general_rank": x["rank"],
                "factor": _r(k, 2),
                "persona_impact": _r(x["impact_rating"] * k, 2),
                "persona_why": "No data on how much this audience cares: gain unchanged."
                if share is None
                else f"{label.capitalize()} takes {share:.0%} of this audience's talk about a "
                f"film's parts (an even split is {even:.0%}).",
            }
        )
    out.sort(key=lambda x: (-x["persona_impact"], x["general_rank"]))
    for i, x in enumerate(out):
        x["rank"] = i + 1
    return out


def missing_for(outlook: dict[str, Any], traits: dict[str, Any]) -> list[dict[str, Any]]:
    """What a film of its genre usually has and this one lacks, the genres this audience rates
    best first."""
    by = {g["genre"].lower(): g["rating"].get("delta") for g in traits["genres"]}
    out = []
    for x in (outlook.get("expectations") or {}).get("missing") or []:
        d = by.get(x["genre"])
        out.append(
            {**x, "genre_delta": d}
            | {
                "persona_why": f"{x['genre'].capitalize()} films rate {d:+.2f} against this "
                "audience's average."
                if d is not None
                else ""
            }
        )
    out.sort(key=lambda x: -(x["genre_delta"] or 0.0))
    return out


def split_of(audiences: Sequence[Scored], cfg: PersonaRatingTaxonomy) -> dict[str, Any] | None:
    """The two sub-audiences furthest apart, and the part that separates them most."""
    segs = [a for a in audiences if a.id != "general"]
    if len(segs) < 2:
        return None
    hi, lo = max(segs, key=lambda a: a.rating), min(segs, key=lambda a: a.rating)
    gap = hi.rating - lo.rating
    diff: dict[str, float] = {}
    label: dict[str, str] = {}
    for a, sgn in ((hi, 1), (lo, -1)):
        for t in a.terms:
            for p in t.parts:
                diff[p.id] = diff.get(p.id, 0.0) + sgn * p.points
                label[p.id] = p.label
    top = sorted(diff.items(), key=lambda kv: -kv[1])[:3]
    split = gap >= cfg.segments.split_gap
    text = f"{hi.label} {hi.rating:.1f}, {lo.label.lower()} {lo.rating:.1f}"
    if split and top and top[0][1] > 0:
        first = next(((k, v) for k, v in top if k != "mood" and v >= cfg.notes.min_points), None)
        if top[0][0] == "mood":
            text += f": it is warmer overall ({top[0][1]:+.2f})"
            text += f", then {label[first[0]].lower()} ({first[1]:+.2f})." if first else "."
        else:
            text += f": {label[top[0][0]].lower()} makes the biggest difference ({top[0][1]:+.2f})."
    else:
        text += ": the sub-audiences broadly agree."
    return {
        "is_split": split,
        "gap": _r(gap, 2),
        "high": hi.id,
        "low": lo.id,
        "text": text,
        "parts": [{"id": k, "label": label[k], "difference": _r(v, 2)} for k, v in top if v > 0],
    }


# --------------------------------------------------------------------------------------------
# One film, one persona
# --------------------------------------------------------------------------------------------
def rated_films(
    persona: Persona, as_of: date, films: Sequence[Film], tax: PersonaTaxonomy
) -> list[tuple[Film, float]]:
    """The persona's rated films in its window."""
    lo, hi = window(as_of, tax.window_years)
    return [
        (f, r)
        for f in films
        if lo <= f.release < hi and film_in(f, persona) and (r := truth(f, tax)[0]) is not None
    ]


def _mode(subject: Subject, persona: Persona, version: PersonaVersion | None, before: bool,
          lens: Lens) -> tuple[str, str]:  # fmt: skip
    rel = subject.facts.release
    if before:
        if rel is None:
            raise NotRatable("The film has no release date, so a before-release view is impossible")
        return "release", "Only what was known before the release."
    f = subject.source
    if (
        version is not None
        and f is not None
        and film_in(f, persona)
        and version.window_start <= f.release < version.as_of
        and truth(f, lens.tax)[0] is not None
    ):
        return "release", (
            "This film's own outcome is in the audience's data, so only what was known before "
            "its release is used."
        )
    return "newest", ""


def rate(
    lens: Lens,
    movie_id: int,
    persona_id: str,
    *,
    before_release: bool = False,
    refresh: bool = False,
    subject: Subject | None = None,
) -> dict[str, Any]:
    """The stored result while its inputs are unchanged, else a new one."""
    persona = lens.persona(persona_id)
    with lens.sf() as s:
        subject = subject or movie_facts(s, movie_id, lens)
        version = ps.latest(s, persona_id)
        model = model_for(s, persona, lens.cfg, lens.tax, subject.whistle)
        learned = learned_for(s, lens, persona, subject)
    if version is None:
        raise NotRatable(f"{persona.label} has not been built yet: run `amm persona rebuild`")
    mode, why = _mode(subject, persona, version, before_release, lens)
    f = subject.facts
    key = {
        "persona_version": version.id,
        "model": model.version,
        "mae": model.mae,
        "level": model.level,
        "weights": model.weights,
        "facts": f.to_json(),
        "mode": mode,
        "taxonomies": [persona_rating_hash(), lens.tax.version, archetypes_hash()],
        "outlook": [x.get("impact_rating") for x in subject.outlook.get("improvements") or []],
        "day": None if f.release else lens.today,  # judged on today's market
        "learned": learned and learned.parts,
    }
    digest = hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()
    with lens.sf() as s:
        q = select(PersonaRating).where(
            PersonaRating.movie_id == movie_id,
            PersonaRating.persona_id == persona_id,
            PersonaRating.inputs_hash == digest,
        )
        row = s.scalars(q).first()
        if row is not None and not refresh:
            return {**row.result, "id": row.id, "computed_at": row.computed_at.isoformat()}

    as_of = version.as_of
    if mode == "release" and f.release is not None:
        as_of = min(f.release, lens.today)
        traits = ps.persona_traits(lens.prepared(as_of), lens.tax, persona, lens.history(as_of))
    else:
        traits = version.traits
    traits = without_entity(traits, subject.entity, lens.tax)
    if traits["base"]["rating"].get("weighted") is None:
        raise NotRatable(f"Too few rated {persona.label} films before {as_of} to rate this one.")
    traits = leveled(traits, model)
    result, inputs = compute(lens, subject, persona, traits, as_of, model, learned=learned)
    result["basis"] = {"mode": mode, "why": why, "as_of": as_of.isoformat()}
    result["persona"] = {
        "id": persona.id,
        "label": persona.label,
        "version": version.version,
        "version_id": version.id,
        "as_of": version.as_of.isoformat(),
    }
    values = {
        "movie_id": movie_id,
        "persona_id": persona_id,
        "persona_version_id": version.id,
        "model_version": model.version,
        "taxonomy_version": lens.cfg.version,
        "before": as_of if mode == "release" else None,
        "inputs_hash": digest,
        "rating": result["rating"]["value"],
        "low": result["rating"]["low"],
        "high": result["rating"]["high"],
        "result": json.loads(json.dumps(result, default=str)),
        "inputs": json.loads(json.dumps(inputs, default=str)),
        "computed_at": datetime.now(UTC),
    }
    with lens.sf.begin() as s:
        stmt = insert(PersonaRating).values(values)
        rid, at_ = s.execute(
            stmt.on_conflict_do_update(
                constraint="uq_persona_ratings_inputs",
                set_={k: stmt.excluded[k] for k in values},
            ).returning(PersonaRating.id, PersonaRating.computed_at)
        ).one()
    return {**values["result"], "id": rid, "computed_at": at_.isoformat()}


def leveled(traits: dict[str, Any], model: Model) -> dict[str, Any]:
    """The traits with the audience's Whistle level, when there is one, as the base rate."""
    if model.level is None:
        return traits
    b = traits["base"]
    return {**traits, "base": {**b, "rating": {**b["rating"], "weighted": model.level}}}


def learned_for(s: Session, lens: Lens, persona: Persona, subject: Subject) -> ln.Learned | None:
    """What the other watched films taught, for a film we watched."""
    if subject.facts.craft_points is None or subject.movie_id is None:
        return None
    x = ln.measured(subject.outlook.get("va") or {})
    return ln.correct(
        s, lens.tax.language_weights(persona), x, movie_id=subject.movie_id, slug=subject.whistle
    )


def unwatched(f: Facts) -> Facts:
    """The film as its announcement describes it: nothing our analysis measured."""
    ours = bool(f.cbfc_note)  # our indicative certificate, not the board's
    return replace(
        f, craft_points=None, craft_why="", emotions={}, scores={}, themes={}, tags=[],
        has_songs=None, cbfc=None if ours else f.cbfc, cbfc_note="",
    )  # fmt: skip


def compute(
    lens: Lens,
    subject: Subject,
    persona: Persona,
    traits: dict[str, Any],
    as_of: date,
    model: Model,
    *,
    similar: bool = True,
    learned: ln.Learned | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The result and what it was computed from. `similar` looks up similar films and posters."""
    cfg, tax, f = lens.cfg, lens.tax, subject.facts
    sur = lens.surroundings

    def around(x: Facts) -> Market:
        return surround(x, subject.key, sur, persona, traits, lens.history(as_of), lens.atax)

    market = around(f)
    people = PersonIndex(traits)
    shares = segment_shares(traits, cfg)
    segs = traits.get("segments") or {}
    center = sum(w * float(segs[k].get("delta") or 0.0) for k, w in shares.items())
    rest = max(0.0, 1 - sum(shares.values()))

    def score(x: Facts, m: Market) -> list[Scored]:
        out = [
            score_audience(traits, x, m, cfg, tax, model.weights, {"id": k, **segs[k]}, w,
                           people, center)
            for k, w in shares.items()
        ]  # fmt: skip
        if rest > 1e-9 or not out:
            out.append(
                score_audience(traits, x, m, cfg, tax, model.weights, None, rest, people, center)
            )
        return out

    audiences = score(f, market)
    blind = unwatched(f)
    before = sum(a.share * a.points for a in score(blind, around(blind)))
    if learned is not None:  # the same for every sub-audience: Whistle does not tell them apart
        for a in audiences:
            parts = [Part(**p, rating=p["points"]) for p in learned.parts]
            term = Term("learned", parts, why=learned.why, rating=learned.points)
            a.terms.append(term)
    taught = learned.points if learned else 0.0
    breakdown = combine(audiences)
    base = float(traits["base"]["rating"]["weighted"])
    points = sum(a.share * a.points for a in audiences)
    value = min(10.0, max(1.0, points))
    rated = rated_films(persona, as_of, sur.films, tax)
    mae = model.mae if model.mae is not None else 0.8 * float(traits["base"]["rating"]["sd"])
    half = cfg.interval_k * mae
    peers = [r for _, r in rated] if model.peers is None else model.peers
    pooled = FilmTerms(traits, f, market, cfg, tax, None, people)
    loves, dislikes = love_and_dislike(breakdown, cfg)
    sims: dict[str, Any] = {"loved": [], "disliked": [], "pool": 0, "rule": ""}
    if similar:
        sims = similar_films(subject, rated, lens)
        add_posters(sims, lens)
    est = subject.outlook.get("estimate")
    cov = traits.get("coverage") or {}
    result: dict[str, Any] = {
        "movie_id": subject.movie_id,
        "taxonomy_version": cfg.version,
        "model": {
            "version": model.version,
            "status": model.status,
            "note": model.note,
            "mae": _r(mae),
            "craft": None if est is None else est["status"],
            "learned": None if learned is None else {"films": learned.films, "why": learned.why},
        },
        "rating": {
            "value": round(value, 1),
            "exact": _r(value),
            "low": round(max(1.0, value - half), 1),
            "high": round(min(10.0, value + half), 1),
            "base": _r(base),
            "total": _r(points),
            # base + announced + watched + learned = total
            "announced": _r(before - base),
            "watched": _r(points - before - taught),
            "learned": _r(taught),
            "scale": "imdb" if model.peers is None else "whistle",
            "percentile": percentile(peers, value),
            "films": len(peers),
            "clamped": abs(points - value) > 1e-9,
        },
        "breakdown": breakdown,
        "gate": {
            "factor": _r(pooled.gate()),
            "craft_level": _r(pooled.craft_level()),
            "why": "Support and freshness bonuses count in full only for a well-made film.",
        },
        "hype": pooled.hype()[1] | {"missing": (market.hype or {}).get("missing", [])},
        "segments": [
            {
                "id": a.id,
                "label": a.label,
                "share": _r(a.share),
                "status": "ok",
                "posts": segs[a.id]["posts"] if a.id in segs else None,
                "rating": round(a.rating, 1),
                "difference": _r(a.rating - value, 2),
            }
            for a in audiences
        ]
        + [
            {
                "id": k,
                "label": b["label"],
                "share": 0.0,
                "status": "not_enough_data",
                "posts": b.get("posts", 0),
                "rating": None,
                "difference": None,
            }
            for k, b in segs.items()
            if k not in shares
        ],
        "split": split_of(audiences, cfg),
        "similar": sims,
        "loves": loves,
        "dislikes": dislikes,
        "improvements": rerank_improvements(
            subject.outlook.get("improvements") or [], pooled.topic_shares(), cfg
        ),
        "missing": missing_for(subject.outlook, traits),
        "coverage": {
            "rated_films": len(rated),
            "opinion_posts": cov.get("genuine_opinion_posts"),
        },
    }
    inputs = {
        "facts": f.to_json(),
        "market": market.to_json(),
        "weights": model.weights,
        "shares": {**shares, "general": rest},
        "entity": subject.entity,
        "source_film": subject.key,
        "audiences": [
            {
                "id": a.id,
                "share": a.share,
                "rating": a.points,
                "gate": a.gate,
                "terms": {t.id: _r(t.rating) for t in a.terms},
            }
            for a in audiences
        ],
    }
    return result, inputs


# --------------------------------------------------------------------------------------------
# One film against its real audience
# --------------------------------------------------------------------------------------------
def _direction_score(m: Movie) -> float | None:
    a = (((m.story or {}).get("judgement") or {}).get("aspects") or {}).get("direction") or {}
    return None if a.get("value") is None else float(a["value"])


def _entity_id(s: Session, m: Movie) -> int | None:
    """The film in AuraSocialMediaService."""
    eid = ((m.social or {}).get("match") or {}).get("managed_entity_id")
    if eid is None and (row := wh.find(s, m)) is not None:
        eid = row.aura_id
    return None if eid is None else int(eid)


def direction_appeal(
    lens: Lens, movie_id: int, feedback: Sequence[Feedback] | None = None
) -> dict[str, Any] | None:
    """How much of the audience will praise the direction, from other films only; None without a
    direction score. `feedback`: every film's summary, when already loaded."""
    cfg = load_direction_appeal()
    with lens.sf() as s:
        m = s.get(Movie, movie_id)
        if m is None:
            raise LookupError(movie_id)
        score, own = _direction_score(m), _entity_id(s, m)
        if score is None:
            return None
        rows = [
            (x.id, _entity_id(s, x), x.title or f"Movie {x.id}", v)
            for x in s.scalars(select(Movie).where(Movie.kind == "film").order_by(Movie.id))
            if (v := _direction_score(x)) is not None
        ]
    if feedback is None:
        with read_only(lens.engine) as conn:
            feedback = load_feedback(conn, load_social(), lens.tax.source.schema_, {})
    votes: dict[int, list[int]] = {}
    for f in feedback:
        if f.aspect == "direction" and f.polarity in ("liked", "disliked"):
            votes.setdefault(f.entity_id, [0, 0])[f.polarity == "disliked"] += f.post_count
    shares = {i: 100 * a / (a + b) for i, (a, b) in votes.items() if a + b >= cfg.min_posts}
    films = [
        da.Known(i, e, t, v, shares[e]) for i, e, t, v in rows if e is not None and e in shares
    ]
    return da.appeal(movie_id, own, score, films, {i: v for i, _, _, v in rows}, shares, cfg)


def audience_check(lens: Lens, movie_id: int) -> dict[str, Any]:
    """Our scores against the summary of what the film's audience said. Nothing here is an input
    to a rating."""
    soc, marks = load_social(), load_outlook().improvements
    with lens.sf() as s:
        m = s.get(Movie, movie_id)
        if m is None:
            raise LookupError(movie_id)
        eid = _entity_id(s, m)
        subject = movie_facts(s, movie_id, lens)
        persona = default_persona(lens.tax, subject.facts.language)
        version = ps.latest(s, persona) if persona else None
        seen = ln.newest(s)
        compared = [*ln.lessons_of(seen), *ln.left_out_of(seen)]
        lesson = next((g for g in compared if g.movie_id == movie_id), None)
    out = subject.facts.release
    if out is None or out > lens.today:  # posts about it now are buzz, not an audience
        return {"status": "not_released", "why": "Nobody has seen this film yet."}
    rows: list[Feedback] = []
    scores = dict(subject.facts.scores)
    if eid is not None:
        with read_only(lens.engine) as conn:
            every = load_feedback(conn, soc, lens.tax.source.schema_, {})
        rows = [f for f in every if f.entity_id == eid]
        if rows and (praise := direction_appeal(lens, movie_id, every)) is not None:
            scores["direction_praise"] = praise["value"]
    if not rows:
        return {"status": "no_summary", "why": "There is no summary of this film's audience yet."}
    trait = ((version.traits if version else None) or {}).get("reception") or {}
    key = f"reception:{rows[0].entity_id}"
    fans = next((f for f in trait.get("films", []) if f["key"] == key), None)
    keep = ("fan_posts", "other_posts", "fan_net", "other_net", "gap", "driver")
    analysed = max((f.analysed_at for f in rows if f.analysed_at), default=None)
    checked = check(rows, scores, marks.target, marks.works_at)
    said = lesson.points if lesson else None  # what we had said, once compared
    return {
        "status": "ok",
        "analysed_at": analysed.isoformat() if analysed else None,
        "fans": {k: fans[k] for k in keep} if fans else None,
        "points": ln.settle_points(said, checked["aspects"]) if said else None,
        **checked,
    }


# --------------------------------------------------------------------------------------------
# One film, every persona
# --------------------------------------------------------------------------------------------
def default_persona(tax: PersonaTaxonomy, language: str | None) -> str | None:
    """The single-language persona of the film's language, else the first enabled one."""
    single = [p for p in tax.enabled if p.languages == [language]]
    return (single or tax.enabled)[0].id if tax.enabled else None


def across(
    lens: Lens, movie_id: int, *, before_release: bool = False, refresh: bool = False
) -> dict[str, Any]:
    with lens.sf() as s:
        subject = movie_facts(s, movie_id, lens)
    items: list[dict[str, Any]] = []
    for p in lens.tax.enabled:
        head: dict[str, Any] = {"persona": {"id": p.id, "label": p.label}}
        try:
            r = rate(lens, movie_id, p.id, before_release=before_release, refresh=refresh,
                     subject=subject)  # fmt: skip
        except NotRatable as exc:
            items.append(head | {"status": "not_ratable", "why": str(exc)})
            continue
        items.append(
            {
                "status": "ok",
                "persona": r["persona"],
                "rating": r["rating"],
                "hype": {k: r["hype"][k] for k in ("expected", "delivered", "verdict")},
                "model": r["model"],
                "basis": r["basis"],
                "terms": [
                    {
                        "id": t["id"],
                        "label": t["label"],
                        "status": t["status"],
                        "points": t["points"],
                        "top": t["parts"][0]["label"] if t["parts"] else None,
                    }
                    for t in r["breakdown"]
                ],
            }
        )
    lang = subject.facts.language
    return {
        "movie_id": movie_id,
        "default": default_persona(lens.tax, lang),
        "language": lang,
        "items": items,
        "differences": differences([x for x in items if x["status"] == "ok"]),
    }


def differences(items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The base rate and terms ordered by how far apart the audiences are on them."""
    if len(items) < 2:
        return []
    rows: dict[str, dict[str, Any]] = {
        "base": {"id": "base", "label": "Base rate",
                 "points": {x["persona"]["id"]: x["rating"]["base"] for x in items}}
    }  # fmt: skip
    for x in items:
        for t in x["terms"]:
            r = rows.setdefault(t["id"], {"id": t["id"], "label": t["label"], "points": {}})
            r["points"][x["persona"]["id"]] = t["points"]
    out = []
    for r in rows.values():
        v = [r["points"].get(x["persona"]["id"]) or 0.0 for x in items]
        out.append({**r, "spread": _r(max(v) - min(v), 2)})
    out.sort(key=lambda r: -r["spread"])
    return out
