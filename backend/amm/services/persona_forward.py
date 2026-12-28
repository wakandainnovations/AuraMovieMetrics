"""Forward predictions (P26): each persona rates the films about to be released, and is scored
once their Whistle is known. A back-test can overfit; a prediction frozen before release cannot.

- `upcoming`: the films of the enabled languages releasing within forward.yaml `horizon_days`, from
  tracked_releases and the film table. Only what was announced is read: no post, trailer or teaser.
- `predict`: one frozen `persona_predictions` row per persona and film. A film we have analysed is
  rated as on its Outlook page (craft included, `watched`), any other from announced facts. The
  same inputs give no second row; a new persona version, model or fact adds one.
- `score`: compares predictions with the Whistle, from the release day on. Whistle keeps moving, so
  the score follows it; the prediction never changes (a DB trigger refuses it).
- `training_cases`: scored films as cases for `amm persona fit --include-forward`.
- `track`: the daily run: predict films that appeared since, score, propose new weights when due.

Days are counted in India: a film is out when its release day starts there.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import (
    ModelVersion,
    Movie,
    PersonaPrediction,
    PersonaPredictionScore,
    WhistleScore,
)
from amm.services import archetype_tags as at
from amm.services import persona_freshness as pf
from amm.services import personas as ps
from amm.services import whistle as wh
from amm.services.aura_history import norm_name, parse_date
from amm.services.persona_fit import Case
from amm.services.persona_fit import fit as fit_weights
from amm.services.persona_llm import resolve_provider
from amm.services.persona_market import surround, without_entity
from amm.services.persona_rating import (
    Lens,
    NotRatable,
    Subject,
    compute,
    learned_for,
    leveled,
    model_for,
    model_versions,
    movie_facts,
)
from amm.services.persona_record import alerts, load_entries
from amm.services.persona_source import Film, load_films
from amm.services.persona_terms import FilmTerms, facts_of, features
from amm.services.persona_traits import _r
from amm.services.social_source import read_only
from amm.services.whistle_fit import announced_film
from amm.taxonomy.archetypes import archetypes_hash
from amm.taxonomy.forward import ForwardTaxonomy, load_forward
from amm.taxonomy.persona_rating import FITTED, persona_rating_hash
from amm.taxonomy.personas import Persona, PersonaTaxonomy, load_personas
from amm.taxonomy.whistle import WhistleTaxonomy, load_whistle

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]
# Terms the fit leaves alone: their points belong to the starting point of a training case.
NOT_FITTED = ("mood", "craft", "themes", "cross_language", "fanbase", "learned")
RELEASE_COLS = ("genres", "runtime", "excluded")


def now() -> datetime:
    return datetime.now(UTC)


def day_of(t: datetime, cfg: ForwardTaxonomy) -> date:
    return t.astimezone(ZoneInfo(cfg.timezone)).date()


# --------------------------------------------------------------------------------------------
# The films about to be released
# --------------------------------------------------------------------------------------------
@dataclass
class Upcoming:
    film: Film
    entity: str | None  # its name in tracked_releases
    tmdb_id: int | None = None
    whistle: str | None = None  # its slug on whistle-site, once listed there

    @property
    def key(self) -> str:
        return self.film.key


def find_score(
    rows: Sequence[WhistleScore], entity: str | None, title: str, language: str, release: date,
    tax: WhistleTaxonomy,
) -> WhistleScore | None:  # fmt: skip
    """The film's Whistle row: by its name at AuraService, else by title and a nearby release."""
    for r in rows:
        if entity and r.aura_name == entity and r.language == language:
            return r
    return wh.match_row(rows, {norm_name(x) for x in (entity, title) if x}, language, release, tax)


def _tracked(lens: Lens, languages: Sequence[str], lo: date, hi: date) -> list[dict[str, Any]]:
    schema = lens.tax.source.schema_
    with read_only(lens.engine) as conn:
        cols = {
            c
            for (c,) in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = :s AND table_name = 'tracked_releases'"
                ),
                {"s": schema},
            )
        }
        extra = ", ".join(c if c in cols else f"NULL AS {c}" for c in RELEASE_COLS)
        rows = conn.execute(
            text(
                f"SELECT entity_name, title, tmdb_id, lower(language) AS language, release_date, "
                f'{extra} FROM "{schema}".tracked_releases '
                "WHERE release_date > :lo AND release_date <= :hi AND lower(language) = ANY(:langs)"
                " ORDER BY release_date, entity_name"
            ),
            {"lo": lo, "hi": hi, "langs": list(languages)},
        ).mappings()
        return [dict(r) for r in rows]


def _announced(lens: Lens, r: Mapping[str, Any], release: date, days: int) -> dict[str, Any]:
    """TMDB's details; empty when it has none, or describes another film of that name."""
    client = pf.tmdb_for(lens.tax, lens.atax)
    if client is None or not r["tmdb_id"]:
        return {}
    try:
        d = client.movie(int(r["tmdb_id"]))
    except Exception as exc:  # rated without its cast
        log.info("no TMDB details for %s: %s", r["entity_name"], type(exc).__name__)
        return {}
    out = parse_date(d.get("release_date"))
    if out is not None and abs((out - release).days) > days:
        log.info("TMDB %s is another film than %s", r["tmdb_id"], r["entity_name"])
        return {}
    return d


def _merge(a: Film, b: Film) -> Film:
    """`a` with what it lacks taken from the film table's row."""
    keys = ("genres", "leads", "supporting", "budget", "screens", "runtime", "cbfc", "remake",
            "event_type", "event_name", "has_songs", "director", "music_director")  # fmt: skip
    return replace(a, **{k: getattr(b, k) for k in keys if getattr(a, k) in (None, [])})


def upcoming(lens: Lens, day: date, cfg: ForwardTaxonomy) -> tuple[list[Upcoming], list[str]]:
    """Films out after `day` and within the horizon, and why others were left out."""
    wtax = load_whistle()
    languages = sorted({x for p in lens.tax.enabled for x in p.languages})
    hi = day + timedelta(days=cfg.horizon_days)
    with lens.sf() as s:
        scores = list(s.scalars(select(WhistleScore).order_by(WhistleScore.slug)))
    skipped: list[str] = []
    out: list[Upcoming] = []

    def known(f: Film) -> Upcoming | None:
        return next(
            (
                u
                for u in out
                if u.film.language == f.language
                and norm_name(u.film.title) == norm_name(f.title)
                and abs((u.film.release - f.release).days) <= wtax.match.release_days
            ),
            None,
        )

    for r in _tracked(lens, languages, day, hi):
        title, lang = str(r["title"] or r["entity_name"]), str(r["language"])
        row = find_score(scores, r["entity_name"], title, lang, r["release_date"], wtax)
        if r["excluded"] and row is None:
            skipped.append(f"{title}: no longer tracked")
            continue
        # the earlier of two dates: a prediction must precede both
        release = min(r["release_date"], (row and row.release_date) or r["release_date"])
        if release <= day:
            skipped.append(f"{title}: already out on whistle-site")
            continue
        tmdb = _announced(lens, r, release, wtax.match.release_days)
        key = f"tmdb:{r['tmdb_id']}" if tmdb else f"{norm_name(title)}|{lang}|{release.year}"
        f = announced_film(key, title, lang, release, dict(r), tmdb)
        if known(f) is None:
            out.append(
                Upcoming(
                    f,
                    r["entity_name"],
                    int(r["tmdb_id"]) if tmdb else None,
                    row.slug if row else None,
                )
            )
    with read_only(lens.engine) as conn:
        table = load_films(conn, lens.tax, day + timedelta(days=1), hi + timedelta(days=1), {})
    for g in table:
        if g.language not in languages:
            continue
        # nothing about how a film did may be read, whatever the table already says
        g = replace(g, rating_10=None, rating_range=None, hit_label=None, revenue=None, imdb=None)
        if (u := known(g)) is not None:
            u.film = _merge(u.film, g)
            continue
        row = find_score(scores, None, g.title, g.language, g.release, wtax)
        if row is not None and row.release_date is not None and row.release_date <= day:
            skipped.append(f"{g.title}: already out on whistle-site")
            continue
        out.append(Upcoming(g, row.aura_name if row else None, None, row.slug if row else None))
    out.sort(key=lambda u: (u.film.release, u.key))
    return out, skipped


# --------------------------------------------------------------------------------------------
# Predict
# --------------------------------------------------------------------------------------------
def _analysed(lens: Lens, films: Sequence[Upcoming]) -> dict[str, Subject]:
    """The upcoming films we have watched: rated with everything the analysis measured."""
    out: dict[str, Subject] = {}
    with lens.sf() as s:
        movies = list(s.scalars(select(Movie).where(Movie.kind == "film").order_by(Movie.id)))
        for u in films:
            for m in movies:
                entity = ((m.social or {}).get("match") or {}).get("entity_name")
                same = u.tmdb_id is not None and (m.tmdb or {}).get("id") == u.tmdb_id
                if not same and not (u.entity and entity == u.entity):
                    continue
                try:
                    subject = movie_facts(s, m.id, lens)
                except NotRatable:
                    continue
                if subject.facts.craft_points is None:
                    continue  # not analysed far enough to have a scorecard
                subject.facts = replace(subject.facts, release=u.film.release)
                subject.entity = subject.entity or u.entity
                subject.whistle = subject.whistle or u.whistle
                out[u.key] = subject  # the newest analysis wins
    return out


def average_whistle(
    rows: Sequence[WhistleScore], weights: Mapping[str, float], day: date, slug: str | None
) -> float | None:
    """The naive guess: the mean Whistle of the audience's released films, languages weighted as in
    the persona, without the film itself."""
    by: dict[str, list[float]] = {}
    for r in rows:
        if r.slug != slug and r.language in weights and (y := wh.rating_of(r, day)) is not None:
            by.setdefault(r.language, []).append(y)
    tot = sum(weights[k] for k in by)
    if not tot:
        return None
    return round(sum(weights[k] * sum(v) / len(v) for k, v in by.items()) / tot, 3)


def _one(
    lens: Lens, s: Session, persona: Persona, u: Upcoming, subject: Subject, watched: bool,
    scores: Sequence[WhistleScore], at_: datetime, day: date,
) -> dict[str, Any]:  # fmt: skip
    version = ps.latest(s, persona.id)
    if version is None:
        raise NotRatable(f"{persona.label} has not been built yet")
    model = model_for(s, persona, lens.cfg, lens.tax, subject.whistle)
    traits = without_entity(version.traits, subject.entity, lens.tax)
    if traits["base"]["rating"].get("weighted") is None:
        raise NotRatable(f"too few rated {persona.label} films")
    traits = leveled(traits, model)
    learned = learned_for(s, lens, persona, subject)
    result, inputs = compute(lens, subject, persona, traits, version.as_of, model, similar=False,
                             learned=learned)  # fmt: skip
    f = subject.facts
    market = surround(f, subject.key, lens.surroundings, persona, traits,
                      lens.history(version.as_of), lens.atax)  # fmt: skip
    x = features(FilmTerms(traits, f, market, lens.cfg, lens.tax))
    fixed = sum(t["points"] or 0.0 for t in result["breakdown"] if t["id"] in NOT_FITTED)
    rating = result["rating"]
    key = {
        "persona_version": version.id,
        "model": [model.version, model.level, model.mae, model.weights],
        "facts": f.to_json(),
        "watched": watched,
        "taxonomies": [persona_rating_hash(), lens.tax.version, archetypes_hash()],
    }
    if learned is not None:  # absent for unwatched films, so their hashes stay as they were
        key["learned"] = learned.parts
    values = {
        "persona_id": persona.id,
        "persona_version_id": version.id,
        "persona_version": version.version,
        "model_version": model.version,
        "taxonomy_version": lens.cfg.version,
        "film_key": u.key,
        "title": u.film.title,
        "entity": subject.entity,
        "language": u.film.language,
        "release_date": u.film.release,
        "movie_id": subject.movie_id,
        "watched": watched,
        "rating": rating["value"],
        "low": rating["low"],
        "high": rating["high"],
        "baseline": average_whistle(scores, lens.tax.language_weights(persona), day, u.whistle),
        "segments": [
            {k: g[k] for k in ("id", "label", "share", "rating")}
            for g in result["segments"]
            if g["rating"] is not None and g["id"] != "general"
        ],
        "terms": result["breakdown"],
        "inputs": inputs
        | {
            "rating": rating,
            "model": result["model"],
            "hype": result["hype"],
            "features": {k: _r(v, 4) for k, v in x.items()},
            "offset": _r(rating["base"] + fixed),
        },
        "inputs_hash": hashlib.sha256(
            json.dumps(key, sort_keys=True, default=str).encode()
        ).hexdigest(),
        "predicted_at": at_,
    }
    for k in ("segments", "terms", "inputs"):
        values[k] = json.loads(json.dumps(values[k], default=str))
    return values


def predict(
    sf: sessionmaker[Session],
    personas: Sequence[str] | None = None,
    *,
    tax: PersonaTaxonomy | None = None,
    provider: Any = "auto",
    source_engine: Engine | None = None,
    only_new: bool = False,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Freeze every persona's rating of the films about to be released. `only_new` leaves out films
    the persona's newest version already predicted. `provider` tags the films' types (cached)."""
    cfg = load_forward()
    at_ = now()
    day = day_of(at_, cfg)
    lens = Lens(sf, tax=tax or load_personas(), source_engine=source_engine, today=day)
    todo = ps.targets(lens.tax, list(personas) if personas else None)
    films, skipped = upcoming(lens, day, cfg)
    pairs = [(p, u) for p in todo for u in films if u.film.language in p.languages]
    if only_new:
        with sf() as s:
            current = {p.id: v.id for p in todo if (v := ps.latest(s, p.id)) is not None}
            q = select(PersonaPrediction.persona_id, PersonaPrediction.film_key).where(
                PersonaPrediction.persona_version_id.in_(list(current.values()))
            )
            done = {(a, b) for a, b in s.execute(q)}
        pairs = [(p, u) for p, u in pairs if p.id in current and (p.id, u.key) not in done]
    out: dict[str, Any] = {
        "day": day.isoformat(),
        "until": (day + timedelta(days=cfg.horizon_days)).isoformat(),
        "films": len(films),
        "new": 0,
        "unchanged": 0,
        "personas": {p.id: {"new": 0, "unchanged": 0} for p in todo},
        "skipped": skipped,
        "tagging": {},
    }
    if not pairs:
        return out
    wanted = {u.key for _, u in pairs}
    films = [u for u in films if u.key in wanted]
    if progress:
        progress(0.1, f"{len(films)} films release by {out['until']}")
    prov = resolve_provider(lens.tax, "film_archetypes") if provider == "auto" else provider
    hist = at.HistoryFilms(
        [u.film for u in films], {u.key: u.tmdb_id for u in films if u.tmdb_id}, {}
    )
    out["tagging"] = at.tag_history(sf, hist, lens.atax, prov, pf.tmdb_for(lens.tax, lens.atax))
    lens.add_films([u.film for u in films])  # they clash with each other
    watched = _analysed(lens, films)
    rows = []
    with sf() as s:
        scores = list(s.scalars(select(WhistleScore)))
        for i, (p, u) in enumerate(pairs):
            subject = watched.get(u.key) or Subject(
                None, facts_of(u.film, lens.tags.get(u.key), lens.cfg), u.entity, {}, u.film,
                u.whistle,
            )  # fmt: skip
            try:
                rows.append(_one(lens, s, p, u, subject, u.key in watched, scores, at_, day))
            except NotRatable as exc:
                skipped.append(f"{u.film.title} for {p.label}: {exc}")
            if progress and i % 10 == 9:
                progress(0.1 + 0.8 * i / len(pairs), f"{i + 1} of {len(pairs)} predictions")
    with sf.begin() as s:
        for values in rows:
            got = s.scalar(
                insert(PersonaPrediction)
                .values(values)
                .on_conflict_do_nothing(constraint="uq_persona_predictions_inputs")
                .returning(PersonaPrediction.id)
            )
            state = "unchanged" if got is None else "new"
            out[state] += 1
            out["personas"][values["persona_id"]][state] += 1
    return out


# --------------------------------------------------------------------------------------------
# Score
# --------------------------------------------------------------------------------------------
def score(sf: sessionmaker[Session]) -> dict[str, Any]:
    """Compare every prediction whose film is out with its Whistle, as last synced."""
    cfg, wtax, at_ = load_forward(), load_whistle(), now()
    day = day_of(at_, cfg)
    n = {"new": 0, "updated": 0, "waiting": 0, "not_forward": 0}
    titles: set[str] = set()
    with sf.begin() as s:
        rows = list(s.scalars(select(WhistleScore).order_by(WhistleScore.slug)))
        have = {x.prediction_id: x for x in s.scalars(select(PersonaPredictionScore))}
        P = PersonaPrediction
        for p in s.execute(
            select(P.id, P.entity, P.title, P.language, P.release_date, P.rating, P.low, P.high,
                   P.predicted_at).order_by(P.id)
        ):  # fmt: skip
            row = find_score(rows, p.entity, p.title, p.language, p.release_date, wtax)
            y = wh.rating_of(row, day) if row else None
            if row is None or row.release_date is None or y is None:
                n["waiting"] += p.release_date <= day
                continue
            if row.generated_at and day_of(row.generated_at, cfg) < row.release_date:
                n["waiting"] += 1  # the number is from before the release: buzz
                continue
            if day_of(p.predicted_at, cfg) >= row.release_date:
                n["not_forward"] += 1  # it came out earlier than announced
                continue
            old = have.get(p.id)
            if old is None:
                old = PersonaPredictionScore(
                    prediction_id=p.id, slug=row.slug, first_actual=y, scored_at=at_
                )
                s.add(old)
                n["new"] += 1
                titles.add(p.title)
            elif old.actual == y and old.release_date == row.release_date:
                continue
            else:
                n["updated"] += 1
            old.slug, old.release_date, old.actual = row.slug, row.release_date, y
            old.error, old.covered = round(p.rating - y, 3), p.low <= y <= p.high
            old.updated_at = at_
    return {**n, "films": sorted(titles)}


# --------------------------------------------------------------------------------------------
# Back into the fit
# --------------------------------------------------------------------------------------------
def training_cases(s: Session, persona_id: str) -> list[Case]:
    """Scored films as they were known when predicted. The starting point is the frozen level plus
    the terms the fit leaves alone, so what is left to explain is on the same scale as the
    back-test's residuals although the real rating here is a Whistle."""
    out = []
    for e in load_entries(s, persona_id, inputs=True):
        if e.actual is None:
            continue
        f, i = e.inputs["facts"], e.inputs
        film = Film(
            key=e.slug or e.film_key, title=e.title, release=e.release, languages=[e.language],
            genres=f["genres"], rating_10=None, rating_range=None, hit_label=None,
            budget=f["budget"], revenue=None, screens=None, runtime=f["runtime"], cbfc=f["cbfc"],
            remake=f["remake"], event_type=f["event_type"], event_name=None,
            has_songs=f["has_songs"], leads=f["leads"], director=f["director"],
            music_director=f["music_director"],
        )  # fmt: skip
        out.append(
            Case(
                film=film,
                x={k: float(i["features"][k] or 0.0) for k in FITTED},
                base=float(i["offset"]),
                rating=e.actual,
                weight=1.0,
                bombed=False,
                expected=None,  # the hype report compares real ratings on one scale
                posts=0,
            )
        )
    return out


def refit_due(s: Session, persona_id: str, cfg: ForwardTaxonomy) -> int:
    """Films scored since the last fit that included forward films, when that is enough, else 0."""
    last = last_forward_fit(s, persona_id)
    seen = set(last.report["forward"]["films"]) if last else set()
    new = sum(1 for e in load_entries(s, persona_id) if e.actual is not None and e.slug not in seen)
    return new if new >= cfg.refit.new_films else 0


def last_forward_fit(s: Session, persona_id: str) -> ModelVersion | None:
    return next((v for v in model_versions(s, persona_id) if v.report.get("forward")), None)


# --------------------------------------------------------------------------------------------
# The daily run
# --------------------------------------------------------------------------------------------
def track(
    sf: sessionmaker[Session],
    *,
    tax: PersonaTaxonomy | None = None,
    provider: Any = "auto",
    source_engine: Engine | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Score what is out, predict what appeared since the last build, propose weights when due."""
    tax, cfg = tax or load_personas(), load_forward()
    scored = score(sf)
    pred = predict(sf, tax=tax, provider=provider, source_engine=source_engine, only_new=True,
                   progress=progress)  # fmt: skip
    with sf() as s:
        due = [p.id for p in tax.enabled if refit_due(s, p.id, cfg)]
    fits: list[ModelVersion] = []
    if due:
        if progress:
            progress(0.95, f"fitting with forward films: {', '.join(due)}")
        lens = Lens(sf, tax=tax, source_engine=source_engine)
        fits = fit_weights(lens, due, note="forward films", include_forward=True)
    day = day_of(now(), cfg)
    warn = []
    with sf() as s:
        for p in tax.enabled:
            warn += [f"{p.label}: {a['text']}" for a in alerts(load_entries(s, p.id), cfg, day)]
    return {
        "scored": scored,
        "predicted": pred,
        "fits": [{"id": v.id, "version": v.version, "status": v.status} for v in fits],
        "alerts": warn,
        "summary": f"{scored['new']} predictions scored, {pred['new']} new predictions"
        + (f", {len(fits)} weight sets tested" if fits else ""),
    }
