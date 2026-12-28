"""Data for a future rating model (P26d). Settings: taxonomy/training.yaml.

- `observe`: what audiences say changes daily and its sources hold only the latest, so each day's
  Whistle and every change of the feedback summaries are kept (`outcome_observations`).
- `snapshot`: everything measured on a film that is known before anything is shown to an audience,
  frozen with the versions that measured it (`training_samples`). Taken when an analysis finishes.
- `build`: one folder of tables for a training script. `films` has one row per watched film: inputs
  (`x_`), persona terms as of before the release (`p_`) and labels (`y_`). `market` has the films
  nobody here has watched, for learning what genre, cast and season are worth.
- `status`: how far the data is, and what would make a model learn the wrong thing.

Labels and inputs never share a table column prefix, and a film's own reception is never an input.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from sqlalchemy import Engine, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.core.storage import atomic_output, movie_dir, safe_child
from amm.db.models import (
    LlmCall,
    MetricSeries,
    ModelVersion,
    Movie,
    MovieScorecard,
    OutcomeObservation,
    Region,
    Scene,
    StageRun,
    TrainingSample,
    WhistleScore,
)
from amm.services import predictor_features as pf
from amm.services import rating_outlook as ro
from amm.services import whistle as wh
from amm.services.aura_history import norm_name, parse_date
from amm.services.persona_reception import net
from amm.services.social_source import read_only
from amm.taxonomy.outlook import load_outlook
from amm.taxonomy.persona_rating import FITTED
from amm.taxonomy.personas import load_personas
from amm.taxonomy.predictor import load_predictor
from amm.taxonomy.training import TrainingTaxonomy, load_training
from amm.taxonomy.whistle import load_whistle

log = logging.getLogger(__name__)
INDIA = ZoneInfo("Asia/Kolkata")
DIR = "_training"
STATS = ("mean", "sd", "p10", "p90", "start", "end", "slope")


def today() -> date:
    return datetime.now(INDIA).date()


# --------------------------------------------------------------------------------------------
# Labels, day by day
# --------------------------------------------------------------------------------------------
def observe_whistle(s: Session, rows: Iterable[Mapping[str, Any]]) -> None:
    """The scores of one feed, dated by the day the site made them (an old feed is not news)."""
    values = [
        {
            "source": "whistle",
            "film_ref": r["slug"],
            "metric": "score",
            "observed_on": (r["generated_at"] or datetime.now(UTC)).astimezone(INDIA).date(),
            "title": r["title"],
            "value": r["score"],
        }
        for r in rows
        if r["score"] is not None
    ]
    if values:
        stmt = insert(OutcomeObservation).values(values)
        s.execute(
            stmt.on_conflict_do_update(
                index_elements=["source", "film_ref", "metric", "observed_on"],
                set_={"value": stmt.excluded.value},
            )
        )


def observe_feedback(sf: sessionmaker[Session], engine: Engine | None = None) -> int:
    """Each film's feedback counts per aspect, stored when they changed. Returns the new rows."""
    schema = load_personas().source.schema_
    table = f"{schema}.film_audience_feedback"
    with read_only(engine or sf.kw["bind"]) as conn:
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            return 0
        raw = conn.execute(
            text(
                "SELECT managed_entity_id AS film, aspect, polarity, sum(post_count) AS n "
                f'FROM "{schema}".film_audience_feedback GROUP BY 1, 2, 3'
            )
        ).all()
    counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for film, aspect, polarity, n in raw:
        counts[str(film), str(aspect)[:48]][str(polarity)] += int(n or 0)
    day, new = today(), 0
    with sf.begin() as s:
        last = {
            (o.film_ref, o.metric): o.data
            for o in s.scalars(
                select(OutcomeObservation)
                .where(OutcomeObservation.source == "feedback")
                .order_by(OutcomeObservation.observed_on)
            )
        }
        names = {
            str(i): t
            for i, t in s.execute(
                select(WhistleScore.aura_id, WhistleScore.title).where(
                    WhistleScore.aura_id.is_not(None)
                )
            )
        }
        for (film, aspect), c in counts.items():
            data = {"liked": c["liked"], "disliked": c["disliked"]}
            if last.get((film, aspect)) == data:
                continue
            row = {
                "value": net(c["liked"], c["disliked"]),
                "n": c["liked"] + c["disliked"],
                "data": data,
                "title": names.get(film),
            }
            s.execute(
                insert(OutcomeObservation)
                .values(source="feedback", film_ref=film, metric=aspect, observed_on=day, **row)
                .on_conflict_do_update(
                    index_elements=["source", "film_ref", "metric", "observed_on"], set_=row
                )
            )
            new += 1
    return new


def at_age(
    seen: Sequence[tuple[date, float]], release: date, days: int, window: int
) -> float | None:
    """The score `days` after the release: the last one seen in the `window` days up to then."""
    due = release + timedelta(days=days)
    ok = [(d, v) for d, v in seen if max(release, due - timedelta(days=window)) <= d <= due]
    return max(ok)[1] if ok else None


# --------------------------------------------------------------------------------------------
# A film's inputs
# --------------------------------------------------------------------------------------------
def resample(t: Any, v: Any, start: float, end: float, points: int) -> list[float | None]:
    """The mean of a curve in each of `points` equal parts; None where nothing was measured."""
    t, v = np.asarray(t, dtype=float), np.asarray(v, dtype=float)
    ok = np.isfinite(v) & (t >= start) & (t < end)
    idx = ((t[ok] - start) / (end - start) * points).astype(int).clip(0, points - 1)
    n = np.bincount(idx, minlength=points)
    tot = np.bincount(idx, weights=v[ok], minlength=points)
    return [round(float(a / k), 5) if k else None for a, k in zip(tot, n, strict=True)]


def curve_stats(curve: Sequence[float | None]) -> dict[str, float | None]:
    """A few numbers per curve: with ~100 films a model cannot use the curve itself."""
    x = np.array([i for i, v in enumerate(curve) if v is not None], dtype=float)
    y = np.array([v for v in curve if v is not None], dtype=float)
    if len(y) < 2:
        return dict.fromkeys(STATS)
    fifth = max(1, len(y) // 5)
    out = {
        "mean": y.mean(),
        "sd": y.std(),
        "p10": np.quantile(y, 0.1),
        "p90": np.quantile(y, 0.9),
        "start": y[:fifth].mean(),
        "end": y[-fifth:].mean(),
        "slope": np.polyfit(x / len(curve), y, 1)[0],
    }
    return {k: round(float(v), 5) for k, v in out.items()}


def story_span(s: Session, m: Movie) -> tuple[float, float]:
    """The film without its opening and end credits."""
    lo, hi = 0.0, float(m.duration_s or 0)
    for r in s.scalars(select(Region).where(Region.movie_id == m.id)):
        if r.kind == "opening_credits" and r.end_s < hi / 2:
            lo = max(lo, r.end_s)
        elif r.kind == "end_credits" and r.start_s > hi / 2:
            hi = min(hi, r.start_s)
    return lo, hi


def _curves(
    s: Session, m: Movie, base: Path, span: tuple[float, float], points: int
) -> dict[str, list[float | None]]:
    import pyarrow.parquet as pq

    out = {}
    q = select(MetricSeries).where(MetricSeries.movie_id == m.id).order_by(MetricSeries.series_key)
    for row in s.scalars(q):
        path = safe_child(base, row.parquet_path)
        if not path.is_file():
            continue
        tab = pq.read_table(path)
        t = tab.column("t").to_numpy()
        for name in tab.column_names:
            if name != "t":
                v = tab.column(name).to_numpy(zero_copy_only=False)
                out[f"{row.series_key}.{name}"] = resample(t, v, *span, points)
    return out


def _embeddings(base: Path, span: tuple[float, float], parts: int) -> dict[str, Any]:
    """Average picture and music fingerprints: how the film looks per part, how its score and
    songs sound. The full vectors stay in the film's own folder."""

    def pooled(x: Any) -> list[float]:
        return [round(float(v), 5) for v in np.asarray(x, dtype=float).mean(axis=0)]

    out: dict[str, Any] = {}
    shots = base / "embeddings" / "shots.npz"
    if shots.is_file():
        with np.load(shots) as z:
            t, emb, model = z["t"], z["emb"], str(z["model"])
        edges = np.linspace(*span, parts + 1)
        for i in range(parts):
            ok = (t >= edges[i]) & (t < edges[i + 1])
            if ok.any():
                out[f"picture_{i + 1}"] = {"model": model, "vector": pooled(emb[ok])}
    for name, rel in (("score", "embeddings/bgm.npz"), ("songs", "songs/embeddings.npz")):
        path = base / rel
        if path.is_file():
            with np.load(path) as z:
                if len(z["emb"]):
                    out[name] = {"model": str(z["model"]), "vector": pooled(z["emb"])}
    return out


def _lineage(s: Session, movie_id: int) -> dict[str, Any]:
    """Which version of every stage and model measured the film."""
    stages: dict[str, Any] = {}
    q = (
        select(StageRun)
        .where(StageRun.movie_id == movie_id, StageRun.status == "done")
        .order_by(StageRun.id)
    )
    for r in s.scalars(q):
        stages[r.stage] = {"version": r.stage_version, "config": r.config_hash}
    llm = {
        str(p): model
        for p, model in s.execute(
            select(LlmCall.purpose, LlmCall.model)
            .where(LlmCall.movie_id == movie_id, LlmCall.error.is_(None))
            .order_by(LlmCall.id)
        )
    }
    active = s.scalars(select(ModelVersion.version).where(ModelVersion.status == "active"))
    return {"stages": stages, "llm": llm, "active_models": sorted(active)}


def collect_inputs(
    s: Session, m: Movie, data_dir: Path, cfg: TrainingTaxonomy | None = None
) -> dict[str, Any]:
    from amm.services import archetype_tags as at
    from amm.taxonomy.archetypes import load_archetypes

    cfg, schema = cfg or load_training(), load_predictor()
    base = movie_dir(data_dir, m.id)
    inp = pf.gather(s, m.id, base)
    span = story_span(s, m)
    if span[1] <= span[0]:
        raise ValueError(f"{m.title} has no duration: analyse it first")
    movie, _ = pf.movie_features(inp, schema)
    card = s.scalars(
        select(MovieScorecard)
        .where(MovieScorecard.movie_id == m.id)
        .order_by(MovieScorecard.id.desc())
    ).first()
    syn = (m.story or {}).get("synthesis") or {}
    return {
        "features": {
            k: v for k, v in schema.pre_release(movie).items() if k not in cfg.exclude
        },
        "scenes": [schema.pre_release(r, "scene") for r in pf.scene_features(inp, schema)],
        "songs": [schema.pre_release(r, "song") for r in pf.song_features(inp, schema)],
        "archetypes": [
            {k: t[k] for k in ("id", "weight", "confidence")}
            for t in at.movie_view(s, m, load_archetypes())["archetypes"]
        ],
        "curves": _curves(s, m, base, span, cfg.curves.points),
        "embeddings": _embeddings(base, span, cfg.embeddings.parts),
        "scorecard": {"metrics": card.metrics, "rubrics": card.segment_rubrics} if card else {},
        "text": {
            "synthesis": syn,
            "scenes": [
                {"summary": r.summary, "location": r.location, "analysis": r.llm_analysis}
                for r in s.scalars(
                    select(Scene).where(Scene.movie_id == m.id).order_by(Scene.idx)
                )
            ],
        },
    }  # fmt: skip


def _identity(m: Movie) -> tuple[str | None, date | None]:
    tmdb, match = m.tmdb or {}, (m.social or {}).get("match") or {}
    return (
        ro.language_name(tmdb.get("original_language") or next(iter(m.languages or []), None)),
        parse_date(tmdb.get("release_date") or match.get("release_date")),
    )


def snapshot(sf: sessionmaker[Session], movie_id: int, data_dir: Path) -> tuple[int, bool]:
    """Freeze the film's inputs. (sample id, whether anything changed since the last one)."""
    cfg = load_training()
    with sf.begin() as s:
        m = s.get(Movie, movie_id)
        if m is None:
            raise LookupError(f"movie {movie_id} not found")
        # through JSON first, so that the hash is of what the database will hold
        inputs = json.loads(json.dumps(collect_inputs(s, m, data_dir, cfg), default=str))
        lang, release = _identity(m)
        schema = load_predictor().version
        key = [cfg.version, schema, lang, str(release), inputs]
        digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
        last = s.scalars(
            select(TrainingSample)
            .where(TrainingSample.movie_id == movie_id)
            .order_by(TrainingSample.id.desc())
        ).first()
        if last is not None and last.content_hash == digest:
            return last.id, False
        row = TrainingSample(
            movie_id=movie_id,
            title=m.title or f"Movie {movie_id}",
            tmdb_id=m.tmdb_id,
            file_hash=m.file_hash,
            language=lang,
            release_date=release,
            version=cfg.version,
            schema_version=schema,
            content_hash=digest,
            inputs=inputs,
            lineage=_lineage(s, movie_id),
        )
        s.add(row)
        s.flush()
        return row.id, True


def latest(s: Session) -> list[TrainingSample]:
    """The newest sample of every film."""
    ids = select(func.max(TrainingSample.id)).group_by(TrainingSample.movie_id)
    return list(
        s.scalars(
            select(TrainingSample)
            .where(TrainingSample.id.in_(ids))
            .order_by(TrainingSample.movie_id)
        )
    )


# --------------------------------------------------------------------------------------------
# Labels of a film
# --------------------------------------------------------------------------------------------
def labels(s: Session, sample: TrainingSample, cfg: TrainingTaxonomy) -> dict[str, Any]:
    """Everything known of how the film was received, out of 10 (aspects: net liking, -1..1)."""
    out: dict[str, Any] = {"y_whistle": None, "y_imdb": None, "y_rating_10": None}
    out |= {f"y_whistle_d{d}": None for d in cfg.labels.days}
    m = s.get(Movie, sample.movie_id)
    if m is None or sample.release_date is None or sample.release_date > today():
        return out
    names = {"whistle": "y_whistle", "imdb": "y_imdb", "aura_rating_10": "y_rating_10"}
    for c in ro.truth_candidates(s, m, load_outlook()):
        if c["usable"] and c["source"] in names:
            out[names[c["source"]]] = c["value"]
    row = wh.find(s, m)
    entity = ((m.social or {}).get("match") or {}).get("managed_entity_id")
    if row is not None:
        entity = entity or row.aura_id
        seen = [
            (o.observed_on, o.value / 10)
            for o in s.scalars(
                select(OutcomeObservation).where(
                    OutcomeObservation.source == "whistle",
                    OutcomeObservation.film_ref == row.slug,
                )
            )
            if o.value is not None
        ]
        for d in cfg.labels.days:
            out[f"y_whistle_d{d}"] = at_age(seen, sample.release_date, d, cfg.labels.window_days)
    if entity is not None:
        q = (
            select(OutcomeObservation)
            .where(
                OutcomeObservation.source == "feedback",
                OutcomeObservation.film_ref == str(entity),
            )
            .order_by(OutcomeObservation.observed_on)
        )
        for o in s.scalars(q):
            clear = (o.n or 0) >= cfg.labels.clear_posts
            out[f"y_aspect_{o.metric}"] = o.value if clear else None
    return out


# --------------------------------------------------------------------------------------------
# The dataset
# --------------------------------------------------------------------------------------------
def announced_terms(lens: Any, movie_id: int) -> dict[str, float]:
    """The persona terms of a watched film exactly as an unwatched one gets them: unweighted, from
    its announcement and what was known before its release. The persona's level is left out: it is
    an average of other films' labels, which would leak them into a model."""
    from amm.services import persona_rating as pr
    from amm.services import personas as ps
    from amm.services.persona_market import surround, without_entity
    from amm.services.persona_terms import FilmTerms, features

    with lens.sf() as s:
        sub = pr.movie_facts(s, movie_id, lens)
    pid = pr.default_persona(lens.tax, sub.facts.language)
    if pid is None:
        return {}
    persona = lens.persona(pid)
    day = min(sub.facts.release or lens.today, lens.today)
    hist = lens.history(day)
    traits = ps.persona_traits(lens.prepared(day), lens.tax, persona, hist)
    lens.drop(day)
    traits = without_entity(traits, sub.entity, lens.tax)
    if traits["base"]["rating"].get("weighted") is None:
        return {}
    facts = pr.unwatched(sub.facts)
    market = surround(facts, sub.key, lens.surroundings, persona, traits, hist, lens.atax)
    return features(FilmTerms(traits, facts, market, lens.cfg, lens.tax))


def market_films(lens: Any, watched: set[str]) -> list[dict[str, Any]]:
    """Released films with a real rating that nobody here has watched (`watched`: Whistle slugs
    and film keys to leave out)."""
    from amm.services.persona_source import truth

    tax = load_whistle()
    with lens.sf() as s:
        scores = [r for r in s.scalars(select(WhistleScore)) if wh.rating_of(r) is not None]
        cal = wh.active(s)
    terms = {f.slug: f.x for f in cal.films} if cal else {}

    def whistle(r: WhistleScore | None) -> dict[str, Any]:
        x = terms.get(r.slug, {}) if r else {}
        return {"y_whistle": wh.rating_of(r) if r else None} | {
            f"p_{k}": x.get(k) for k in (*FITTED, "fanbase")
        }

    out, used = [], set()
    for f in lens.surroundings.films:
        if f.release > lens.today or f.key in watched:
            continue
        r = wh.match_row(scores, {norm_name(f.title)}, f.language, f.release, tax)
        if r is not None:
            used.add(r.slug)
            if r.slug in watched:
                continue
        y, _ = truth(f, lens.tax)
        if y is None and r is None:
            continue
        out.append(
            {
                "film_key": f.key,
                "title": f.title,
                "language": f.language,
                "release_date": f.release.isoformat(),
                "x_genres": f.genres,
                "x_leads": f.leads,
                "x_director": f.director,
                "x_music_director": f.music_director,
                "x_runtime_min": f.runtime,
                "x_cbfc": f.cbfc,
                "x_remake": f.remake,
                "x_event_type": f.event_type,
                "x_budget_usd": f.budget,
                "x_archetypes": [str(t["id"]) for t in lens.tags.get(f.key)],
                "y_rating_10": y,
                "y_hit": f.hit_label,
                "y_revenue_usd": f.revenue,
            }
            | whistle(r)
        )
    for r in scores:
        if r.slug not in used and r.slug not in watched and r.release_date is not None:
            out.append(
                {
                    "film_key": f"whistle:{r.slug}",
                    "title": r.title,
                    "language": r.language,
                    "release_date": r.release_date.isoformat(),
                }
                | whistle(r)
            )
    return out


def film_row(x: TrainingSample, y: Mapping[str, Any], terms: Mapping[str, float]) -> dict[str, Any]:
    archetypes = x.inputs.get("archetypes") or []
    return {
        "movie_id": x.movie_id,
        "sample_id": x.id,
        "title": x.title,
        "language": x.language,
        "release_date": x.release_date.isoformat() if x.release_date else None,
        # False: analysed after the release (its inputs still hold nothing from after it)
        "frozen_before_release": bool(
            x.release_date and x.created_at.astimezone(INDIA).date() < x.release_date
        ),
        **{f"x_{k}": v for k, v in x.inputs["features"].items()},
        "x_archetypes": [a["id"] for a in archetypes],
        **{f"p_{k}": v for k, v in terms.items()},
        **y,
    }


def _table(rows: Sequence[Mapping[str, Any]]) -> Any:
    """Rows with different keys as one table: the missing ones are null."""
    import pyarrow as pa

    cols = list(dict.fromkeys(k for r in rows for k in r))

    def column(k: str) -> Any:
        vals = [r.get(k) for r in rows]
        if any(isinstance(v, float) for v in vals):  # a column can mix 3 and 3.5
            vals = [None if v is None else float(v) for v in vals]
        return pa.array(vals)

    return pa.table({k: column(k) for k in cols})


def _role(col: str) -> str:
    kind = {"x_": "input", "p_": "input", "y_": "label"}
    return kind.get(col[:2], "id")


def dictionary(films: Any, market: Any) -> list[dict[str, Any]]:
    """What every column of the two film tables is."""
    known = {f"x_{f.key}": f for f in load_predictor().features("movie")}
    out = []
    for table, tab in (("films", films), ("market", market)):
        for field in tab.schema:
            f = known.get(field.name) if table == "films" else None
            out.append(
                {
                    "table": table,
                    "column": field.name,
                    "role": _role(field.name),
                    "type": str(field.type),
                    "unit": f.unit if f else "",
                    "definition": f.definition if f else "",
                }
            )
    return out


def build(
    sf: sessionmaker[Session],
    data_dir: Path,
    *,
    lens: Any = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Refresh every film's sample and write the tables to `<data dir>/_training/<time>/`."""
    import pyarrow.parquet as pq

    from amm.services import persona_rating as pr

    say = progress or (lambda msg: None)
    cfg = load_training()
    lens = lens or pr.Lens(sf)
    observe_feedback(sf, lens.engine)
    with sf() as s:
        analysed = select(Movie.id).where(Movie.status == "analyzed", Movie.kind == "film")
        ids = list(s.scalars(analysed.order_by(Movie.id)))
    problems = []
    for mid in ids:
        try:
            snapshot(sf, mid, data_dir)
        except Exception as exc:  # one broken film must not stop the others
            log.exception("no snapshot of movie %s", mid)
            problems.append(f"movie {mid}: no snapshot ({type(exc).__name__}: {exc})")
    with sf() as s:
        samples = latest(s)
        ys = {x.movie_id: labels(s, x, cfg) for x in samples}
        slugs = set()
        for x in samples:
            m = s.get(Movie, x.movie_id)
            row = wh.find(s, m) if m is not None else None
            if row is not None:
                slugs.add(row.slug)
    films, keys = [], set(slugs)
    for x in samples:
        say(f"{x.title}: what was known before its release")
        terms: dict[str, float] = {}
        try:
            terms = announced_terms(lens, x.movie_id)
            with sf() as s:
                if key := pr.movie_facts(s, x.movie_id, lens).key:
                    keys.add(key)
        except (pr.NotRatable, LookupError) as exc:
            problems.append(f"{x.title}: no persona terms ({exc})")
        films.append(film_row(x, ys[x.movie_id], terms))
    say("films nobody here has watched")
    lead = [(x, {"movie_id": x.movie_id}) for x in samples]
    tables = {
        "films": films,
        "market": market_films(lens, keys),
        "scenes": [i | {f"x_{k}": v for k, v in r.items()} for x, i in lead
                   for r in x.inputs["scenes"]],
        "songs": [i | {f"x_{k}": v for k, v in r.items()} for x, i in lead
                  for r in x.inputs["songs"]],
        "curves": [i | {"curve": k} | curve_stats(c) | {"points": c} for x, i in lead
                   for k, c in x.inputs["curves"].items()],
        "embeddings": [i | {"part": k} | e for x, i in lead
                       for k, e in x.inputs["embeddings"].items()],
        "texts": [i | {"text": json.dumps(x.inputs["text"], ensure_ascii=False)}
                  for x, i in lead],
    }  # fmt: skip
    made = {k: _table(v) for k, v in tables.items()}
    rep = readiness(samples, ys, cfg) | {"problems": problems}
    out = data_dir.resolve() / DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    for name, tab in made.items():
        with atomic_output(out / f"{name}.parquet") as tmp:
            pq.write_table(tab, tmp)
    manifest = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "training_version": cfg.version,
        "schema_version": load_predictor().version,
        "rows": {k: t.num_rows for k, t in made.items()},
        "samples": {x.movie_id: {"id": x.id, "hash": x.content_hash} for x in samples},
        "readiness": rep,
        "dictionary": dictionary(made["films"], made["market"]),
    }
    with atomic_output(out / "manifest.json") as tmp:
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    return {"dir": str(out), "rows": manifest["rows"], **rep}


# --------------------------------------------------------------------------------------------
# Readiness
# --------------------------------------------------------------------------------------------
def readiness(
    samples: Sequence[TrainingSample], ys: Mapping[int, Mapping[str, Any]], cfg: TrainingTaxonomy
) -> dict[str, Any]:
    r = cfg.readiness
    done = [x for x in samples if ys[x.movie_id]["y_whistle"] is not None]
    score = [float(ys[x.movie_id]["y_whistle"]) for x in done]
    langs = Counter(x.language or "unknown" for x in done)
    warn = []
    # A stage that changed between films moves its numbers, and a model would learn the change.
    for what, seen in (
        ("stage", lambda x: {k: v["version"] for k, v in x.lineage.get("stages", {}).items()}),
        ("AI model for", lambda x: x.lineage.get("llm", {})),
    ):
        by: dict[str, set[str]] = defaultdict(set)
        for x in samples:
            for k, v in seen(x).items():
                by[k].add(str(v))
        warn += [
            f"{what} {k} differs between films ({', '.join(sorted(v))}): re-run the older films"
            for k, v in sorted(by.items())
            if len(v) > 1
        ]
    if len({(x.version, x.schema_version) for x in samples}) > 1:
        warn.append("samples have different versions: run `amm dataset build`")
    unfilled = []
    if samples:
        n = Counter(k for x in samples for k, v in x.inputs["features"].items() if v is not None)
        keys = {k for x in samples for k in x.inputs["features"]}
        unfilled = sorted(k for k in keys if n[k] / len(samples) < r.min_filled)
    if len(score) >= r.min_language and float(np.std(score)) < 1.0:
        warn.append("the scores are close together: add films audiences disliked and loved")
    return {
        "watched": len(samples),
        "labelled": len(done),
        "first_test": r.first_test,
        "target": r.target,
        "languages": {
            k: {"films": v, "enough": v >= r.min_language} for k, v in langs.most_common()
        },
        "scores": {
            "low (under 5)": sum(v < 5 for v in score),
            "middle (5 to 7)": sum(5 <= v < 7 for v in score),
            "high (7 and up)": sum(v >= 7 for v in score),
        },
        "unfilled": unfilled,
        "warnings": warn,
    }


def status(sf: sessionmaker[Session]) -> dict[str, Any]:
    cfg = load_training()
    with sf() as s:
        samples = latest(s)
        rep = readiness(samples, {x.movie_id: labels(s, x, cfg) for x in samples}, cfg)
        days = s.execute(
            select(
                OutcomeObservation.source,
                func.count(func.distinct(OutcomeObservation.observed_on)),
                func.count(func.distinct(OutcomeObservation.film_ref)),
            ).group_by(OutcomeObservation.source)
        )
        rep["history"] = {src: {"days": d, "films": f} for src, d, f in days}
        done = select(Movie.id).where(Movie.status == "analyzed", Movie.kind == "film")
        analysed = set(s.scalars(done))
        rep["not_captured"] = sorted(analysed - {x.movie_id for x in samples})
    return rep


def disk(data_dir: Path) -> dict[str, float]:
    """GB per analysed film, GB free, and how many more films that is."""
    import shutil

    if not data_dir.is_dir():
        return {}
    films = [d for d in data_dir.iterdir() if d.is_dir() and d.name.isdigit()]
    if not films:
        return {}
    used = sum(f.stat().st_size for d in films for f in d.rglob("*") if f.is_file()) / 1e9
    free = shutil.disk_usage(data_dir).free / 1e9
    per = used / len(films)
    return {
        "per_film_gb": round(per, 1),
        "free_gb": round(free),
        "room_for": math.floor(free / per),
    }
