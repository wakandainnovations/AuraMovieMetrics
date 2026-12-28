"""Learns the starting level of each language from Whistle, and measures the accuracy.

`watched` is the accuracy: analysed films against their Whistle. The rest of this module tests the
starting level on films nobody here has watched, which says nothing about how a film is judged.

Every released film with a Whistle score is rated by the persona of its language with only what
was known before its release: no post about the film itself, and no craft, since those films were
not analysed. The model is that language's level plus the terms. Leave-one-out errors decide, by
the margin in whistle.yaml: the level is used when it beats one average for all films and the
rating without Whistle, and fitted term weights only when they beat the default weights.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from amm.db.models import ModelVersion, Movie, WhistleScore
from amm.services import persona_freshness as pf
from amm.services import personas as ps
from amm.services.persona_market import surround, without_entity
from amm.services.persona_rating import (
    Lens,
    NotRatable,
    default_persona,
    persona_model,
    rate,
)
from amm.services.persona_source import Film, split_list
from amm.services.persona_terms import FilmTerms, default_weights, facts_of, features
from amm.services.persona_traits import _r
from amm.services.rating_outlook import language_name, latest_scorecard, truth_candidates
from amm.services.social_source import read_only
from amm.services.whistle import (
    KIND,
    Calibration,
    Scored,
    active,
    calibration,
    fanbase_weights,
    find,
    level,
    rating_of,
    term_weights,
    versions,
)
from amm.taxonomy.outlook import load_outlook
from amm.taxonomy.persona_rating import FITTED, PersonaRatingTaxonomy, persona_rating_hash
from amm.taxonomy.reception import load_reception
from amm.taxonomy.whistle import WhistleTaxonomy, load_whistle, whistle_hash

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]
IMDB = ("imdb", "aura_rating_10")  # IMDb-style ratings, the second opinion beside Whistle
MUSIC_JOBS = ("Original Music Composer", "Music")


def announced_film(
    key: str,
    title: str,
    language: str,
    release: date,
    rel: dict[str, Any],
    tmdb: dict[str, Any],
) -> Film:
    """The film's metadata as announced (`rel`: its tracked release); nothing about how it did."""
    credits = tmdb.get("credits") or {}
    cast = [c["name"] for c in sorted(credits.get("cast") or [], key=lambda c: c.get("order", 99))]
    crew = credits.get("crew") or []

    def job(*jobs: str) -> str | None:
        return next((c["name"] for c in crew if c.get("job") in jobs), None)

    genres = rel["genres"]
    return Film(
        key=key,
        title=title,
        release=release,
        languages=[language],
        genres=split_list(genres) if isinstance(genres, str) else list(genres or []),
        rating_10=None,
        rating_range=None,
        hit_label=None,
        budget=float(tmdb.get("budget") or 0) or None,
        revenue=None,
        screens=None,
        runtime=float(rel["runtime"] or tmdb.get("runtime") or 0) or None,
        cbfc=None,
        remake=None,
        event_type=None,
        event_name=None,
        has_songs=None,
        leads=cast[:5],
        director=job("Director"),
        music_director=job(*MUSIC_JOBS),
        supporting=[(n, i) for i, n in enumerate(cast[5:15], 6)],
    )


def collect(lens: Lens, progress: Progress | None = None) -> tuple[list[Scored], list[str]]:
    """Every scored film of the enabled single-language personas, and why others were skipped."""
    by_lang = {p.languages[0]: p for p in lens.tax.enabled if len(p.languages) == 1}
    with lens.sf() as s:
        rows = [
            (r, y)
            for r in s.scalars(select(WhistleScore).order_by(WhistleScore.slug))
            if r.language in by_lang and (y := rating_of(r, lens.today)) is not None
        ]
        models = {k: persona_model(s, p.id, lens.cfg) for k, p in by_lang.items()}
    with read_only(lens.engine) as conn:
        q = text(
            f'SELECT entity_name, tmdb_id, genres, runtime FROM "{lens.tax.source.schema_}"'
            ".tracked_releases WHERE entity_name = ANY(:names)"
        )
        found = conn.execute(q, {"names": [r.aura_name or r.title for r, _ in rows]}).mappings()
        releases = {str(x["entity_name"]): dict(x) for x in found}
    client = pf.tmdb_for(lens.tax, lens.atax)
    films: dict[date, list[tuple[WhistleScore, float, Film]]] = {}
    skipped = []
    for r, y in rows:
        rel = releases.get(r.aura_name or r.title)
        if rel is None or r.release_date is None:
            skipped.append(f"{r.title}: not in tracked_releases")
            continue
        tmdb: dict[str, Any] = {}
        if client is not None and rel["tmdb_id"]:
            try:
                tmdb = client.movie(int(rel["tmdb_id"]))
            except Exception as exc:  # rated without its cast
                log.info("no TMDB credits for %s: %s", r.slug, type(exc).__name__)
        films.setdefault(r.release_date, []).append(
            (
                r,
                y,
                announced_film(f"whistle:{r.slug}", r.title, r.language, r.release_date, rel, tmdb),
            )
        )
    out = []
    for i, (day, group) in enumerate(sorted(films.items(), key=lambda kv: kv[0])):
        if progress:
            progress(i / len(films), f"what was known before {day}")
        prep, hist = lens.prepared(day), lens.history(day)
        traits: dict[str, dict[str, Any]] = {}
        for r, y, f in group:
            p = by_lang[r.language]
            if p.id not in traits:
                traits[p.id] = ps.persona_traits(prep, lens.tax, p, hist)
            tr = without_entity(traits[p.id], r.aura_name, lens.tax)
            base = tr["base"]["rating"].get("weighted")
            if base is None:
                skipped.append(f"{r.title}: too few rated {p.label} films before it")
                continue
            facts = facts_of(f, [], lens.cfg)
            m = surround(facts, None, lens.surroundings, p, tr, hist, lens.atax)
            x = features(FilmTerms(tr, facts, m, lens.cfg, lens.tax))
            w = models[r.language].weights
            plain = float(base) + sum(w[k] * x[k] for k in FITTED)
            out.append(Scored(r.slug, r.title, r.language, f.release, y, x, round(plain, 3)))
        lens.drop(day)
    return out, skipped


def judge(
    films: Sequence[Scored], cfg: PersonaRatingTaxonomy, tax: WhistleTaxonomy
) -> dict[str, Any]:
    """Each film predicted from all the others, against the simpler guesses."""
    c, n = tax.calibration, len(films)
    out: dict[str, Any] = {"n": n, "accepted": False}
    if n < c.min_films:
        return out | {
            "status": "insufficient",
            "why": f"{n} films with a Whistle score and traits; {c.min_films} needed.",
        }
    y = np.array([f.y for f in films])
    guess: dict[str, list[float]] = {"average": [], "level": [], "default": [], "fitted": []}
    for f in films:
        rest = [g for g in films if g is not f]
        lv = level(rest, f.language, c.level_films)
        guess["average"].append(float(np.mean([g.y for g in rest])))
        guess["level"].append(lv)
        weights = {
            "default": default_weights(cfg),
            "fitted": term_weights(rest, cfg, c.level_films),
        }
        for name, w in weights.items():
            v = lv + sum(w[k] * f.x.get(k, 0.0) for k in FITTED)
            guess[name].append(min(10.0, max(1.0, v)))
    guess["plain"] = [f.plain for f in films]
    err = {k: np.abs(np.array(v) - y) for k, v in guess.items()}
    raw_fanbase = _fanbase_guesses(films, cfg, tax)
    mae = {k: float(v.mean()) for k, v in err.items()}
    ok = mae["default"] <= min(mae["average"], mae["plain"]) - c.accept_mae
    use = "fitted" if mae["fitted"] <= mae["default"] - c.accept_mae else "default"
    fans = _judge_fanbase(films, raw_fanbase[use], y, err[use], tax)
    if fans["counts"]:
        guess[use] = raw_fanbase[use]
        err[use] = np.abs(np.array(guess[use]) - y)
        mae[use] = float(err[use].mean())
        ok = mae[use] <= min(mae["average"], mae["plain"]) - c.accept_mae
    rng = np.random.default_rng(c.seed)
    gain = err["plain"] - err[use]
    boot = [gain[rng.integers(0, n, n)].mean() for _ in range(c.bootstrap)]
    lo, hi = np.quantile(boot, [0.025, 0.975])
    langs = sorted({f.language for f in films})
    return out | {
        "status": "improves" if ok else "rejected",
        "accepted": ok,
        "use": use,
        "fanbase": fans,
        "mae": _r(mae[use]),
        "loo_mae": {k: _r(v) for k, v in mae.items()},
        "within_1": _r(float((err[use] <= 1).mean()), 2),
        "gain": {"mean": _r(float(gain.mean())), "ci_low": _r(float(lo)), "ci_high": _r(float(hi))},
        "languages": {
            q: {
                "n": sum(f.language == q for f in films),
                "level": _r(level(films, q, c.level_films)),
                "mae": _r(float(np.mean([e for e, f in zip(err[use], films, strict=True)
                                         if f.language == q]))),
                "plain_mae": _r(float(np.mean([e for e, f in zip(err["plain"], films, strict=True)
                                               if f.language == q]))),
            }
            for q in langs
        },
        "weights": term_weights(films, cfg, c.level_films)
        if use == "fitted"
        else default_weights(cfg),
        "films": [
            {
                "slug": f.slug,
                "title": f.title,
                "language": f.language,
                "release": f.release.isoformat(),
                "whistle": f.y,
                "predicted": round(p, 1),
                "miss": _r(p - f.y, 2),
            }
            for f, p in zip(films, guess[use], strict=True)
        ],
        "why": f"Unwatched films, each guessed from the other {n - 1}: "
        f"average miss {mae[use]:.2f}, "
        f"against {mae['plain']:.2f} without Whistle, {mae['level']:.2f} for the language's level "
        f"alone and {mae['average']:.2f} for one average. "
        + (
            f"Fitted term weights: {mae['fitted']:.2f}, "
            f"{'used' if use == 'fitted' else 'not better enough, so the default weights stay'}. "
        )
        + (
            "Accepted."
            if ok
            else f"Not better than one average and no Whistle by {c.accept_mae:g}: not used."
        ),
    }  # fmt: skip


def _fanbase_guesses(
    films: Sequence[Scored], cfg: PersonaRatingTaxonomy, tax: WhistleTaxonomy
) -> dict[str, list[float]]:
    """Every film predicted from the others with the fanbase counted, under either term weights."""
    out: dict[str, list[float]] = {"default": [], "fitted": []}
    shrink, ridge = tax.calibration.level_films, load_reception().fanbase.ridge_films
    for name, vals in out.items():
        for f in films:
            rest = [g for g in films if g is not f]
            w = default_weights(cfg) if name == "default" else term_weights(rest, cfg, shrink)
            vals.append(predict_one(f, rest, w | fanbase_weights(rest, w, shrink, ridge), shrink))
    return out


def predict_one(f: Scored, rest: Sequence[Scored], w: dict[str, float], shrink: float) -> float:
    """One film from the others: its language's level, the terms and the fanbase, as rated."""
    v = level(rest, f.language, shrink) + sum(w[k] * f.x.get(k, 0.0) for k in FITTED)
    if b := w.get("fanbase"):
        cap = load_reception().fanbase.cap
        v += max(-cap, min(cap, b * (f.x.get("fanbase", 0.0) - w["fanbase_center"])))
    return min(10.0, max(1.0, v))


def _judge_fanbase(
    films: Sequence[Scored],
    guess: Sequence[float],
    y: np.ndarray[Any, np.dtype[np.float64]],
    without: np.ndarray[Any, np.dtype[np.float64]],
    tax: WhistleTaxonomy,
) -> dict[str, Any]:
    """Whether what fans say about a film's people, before it, helps to predict its Whistle."""
    c, need = tax.calibration, load_reception().fanbase.min_films
    n = sum(1 for f in films if f.x.get("fanbase", 0.0) > 0)
    err = np.abs(np.array(guess) - y)
    out: dict[str, Any] = {
        "counts": False, "films_with_fans": n, "needed": need,
        "mae_without": _r(float(without.mean())), "mae_with": _r(float(err.mean())),
    }  # fmt: skip
    if n < need:
        return out | {
            "why": f"{n} of {len(films)} scored films have earlier fan posts about their lead, "
            f"director or music director; {need} are needed to test it. Not counted in ratings."
        }
    gain = without - err
    rng = np.random.default_rng(c.seed)
    boot = [gain[rng.integers(0, len(gain), len(gain))].mean() for _ in range(c.bootstrap)]
    lo = float(np.quantile(boot, 0.025))
    ok = float(gain.mean()) >= c.accept_mae and lo > 0
    return out | {
        "counts": ok,
        "gain": {"mean": _r(float(gain.mean())), "ci_low": _r(lo)},
        "why": f"With the fanbase the average miss is {err.mean():.2f}, without it "
        f"{without.mean():.2f} ({n} films with fan posts). "
        + ("It counts in ratings." if ok else "Not clearly better, so it is not counted."),
    }


def learn(lens: Lens, *, force: bool = False, progress: Progress | None = None) -> dict[str, Any]:
    """Fit again when enough films got a Whistle since the version in use, and use the result only
    if it is accepted and does not miss by more on the same films. A calibration the user rolled
    back stays off."""
    tax, cfg = load_whistle(), load_reception().learning
    with lens.sf() as s:
        vs = versions(s)
        act = active(s)
        have = {r.slug for r in s.scalars(select(WhistleScore)) if _scored(r, lens)}
    if act is None and any(v.activated_at for v in vs):
        return {"status": "off", "why": "The Whistle calibration was rolled back: not learning."}
    # films the last fit already looked at (some cannot be used) must not trigger it every day
    seen = set(vs[0].report.get("seen") or ()) if vs else set()
    new = len(have - seen - {f.slug for f in act.films}) if act else len(have)
    need = cfg.min_new_films if act else tax.calibration.min_films
    if new < need and not (force and act):
        return {"status": "waiting", "new_films": new,
                "why": f"{new} newly scored films; {need} are needed to learn again."}  # fmt: skip
    v = fit(lens, "automatic", progress)
    with lens.sf.begin() as s:
        row = s.get(ModelVersion, v.id)
        assert row is not None
        res = compare(act, row, lens.cfg)
        row.report = {**row.report, "against_active": res}
        if res["adopted"]:
            activate(s, row.id)
        elif row.status == "proposed":
            row.status = "rejected"
    return {"status": "adopted" if res["adopted"] else "kept", "version": v.version,
            "new_films": new, **res}  # fmt: skip


def _scored(r: WhistleScore, lens: Lens) -> bool:
    langs = {p.languages[0] for p in lens.tax.enabled if len(p.languages) == 1}
    return r.language in langs and rating_of(r, lens.today) is not None


def compare(
    act: Calibration | None, new: ModelVersion, cfg: PersonaRatingTaxonomy
) -> dict[str, Any]:
    """The new version against the one in use on the new version's films, each film predicted
    without its own score."""
    rep = new.report
    mae = rep.get("mae")
    out: dict[str, Any] = {"films": new.n_samples, "new_mae": mae, "active_mae": None,
                           "active": act.version if act else None, "adopted": False}  # fmt: skip
    if not rep.get("accepted") or mae is None:
        return out | {"why": f"Not used: {rep.get('why') or 'not accepted'}"}
    if act is None:
        return out | {"adopted": True, "why": "The first accepted version."}
    errs = []
    for f in calibration(new).films:
        rest = [g for g in act.films if g.slug != f.slug]
        use = act.without(f.slug, {f.language: 1.0}, cfg)
        w = use.weights if use else default_weights(cfg)
        errs.append(abs(predict_one(f, rest, w, act.shrink) - f.y))
    old = float(np.mean(errs))
    ok = mae <= old + load_reception().learning.max_worse + 1e-9
    return out | {
        "active_mae": _r(old),
        "adopted": ok,
        "why": f"On the same {len(errs)} films it misses by {mae:.2f}, the version in use by "
        f"{old:.2f}: " + ("now in use." if ok else "the version in use stays."),
    }


def fit(lens: Lens, note: str | None = None, progress: Progress | None = None) -> ModelVersion:
    """A new version from every scored film: `proposed` when accepted; activating is separate."""
    tax = load_whistle()
    films, skipped = collect(lens, progress)
    rep = judge(films, lens.cfg, tax)
    stamp = f"{datetime.now(UTC):%Y%m%d-%H%M%S%f}"[:18]
    with lens.sf.begin() as s:
        seen = sorted(r.slug for r in s.scalars(select(WhistleScore)) if _scored(r, lens))
        mv = ModelVersion(
            kind=KIND,
            version=f"whistle-{stamp}",
            status="proposed" if rep["accepted"] else rep["status"],
            weights={
                "films": [f.to_json() for f in films],
                "mae": rep.get("mae"),
                "fitted": rep.get("use") == "fitted",
                "fanbase": bool((rep.get("fanbase") or {}).get("counts")),
                "shrink": tax.calibration.level_films,
            },
            baseline={"rating": {str(k): v for k, v in lens.cfg.weights.items()}},
            report={
                **rep,
                "skipped": skipped,
                "seen": seen,
                "as_of": lens.today.isoformat(),
                "taxonomy": {"whistle": whistle_hash(), "persona_rating": persona_rating_hash()},
                "note": "Craft is not fitted: these films were not analysed.",
            },
            n_samples=len(films),
            note=note,
        )
        s.add(mv)
        s.flush()
        s.refresh(mv)
        s.expunge(mv)
    return mv


def activate(s: Session, version_id: int) -> ModelVersion:
    mv = s.get(ModelVersion, version_id)
    if mv is None or mv.kind != KIND:
        raise ValueError(f"no Whistle calibration {version_id}")
    if not mv.report.get("accepted"):
        raise ValueError(f"{mv.version} did not beat the simpler guesses")
    for v in versions(s):
        if v.status == "active" and v.id != mv.id:
            v.status = "retired"
    mv.status, mv.activated_at = "active", datetime.now(UTC)
    s.flush()
    return mv


def rollback(s: Session) -> None:
    """Back to ratings without Whistle."""
    for v in versions(s):
        if v.status == "active":
            v.status = "retired"
    s.flush()


def watched(lens: Lens) -> dict[str, Any]:
    """The accuracy: released films we analysed, each rated by the persona of its language without
    its own score, against its Whistle and its IMDb rating. Films rarely have both, so each source
    has its own count and miss; `n`, `mae` and `range` are Whistle's, the target."""
    tax, films = load_outlook(), []
    with lens.sf() as s:
        todo = []
        for m in s.scalars(select(Movie).where(Movie.kind == "film").order_by(Movie.id)):
            row = find(s, m)
            y = rating_of(row, lens.today) if row else None
            got = [t for t in truth_candidates(s, m, tax) if t["usable"]]
            imdb = next((float(t["value"]) for t in got if t["source"] in IMDB), None)
            if y is None and imdb is None:
                continue  # not released, or nobody has rated it yet
            tmdb = m.tmdb or {}
            language = (
                row.language
                if row
                else language_name(
                    tmdb.get("original_language") or next(iter(m.languages or []), None)
                )
            )
            persona = default_persona(lens.tax, language)
            if language is None or persona is None:
                continue
            if lens.tax.persona(persona).languages != [language]:
                continue  # no audience for this language
            sc = latest_scorecard(s, m.id)
            if ((sc.metrics if sc else None) or {}).get("rating", {}).get("value") is not None:
                title = row.title if row else str(tmdb.get("title") or m.title)
                todo.append((m.id, title, language, y, persona, imdb, row.slug if row else None))
    for mid, title, language, y, persona, imdb, slug in todo:
        try:
            r = rate(lens, mid, persona)["rating"]
        except NotRatable as exc:
            log.info("movie %s has no rating to compare: %s", mid, exc)
            continue
        films.append(
            {
                "movie_id": mid,
                "title": title,
                "language": language,
                "whistle": y,
                "predicted": r["value"],
                "miss": None if y is None else _r(r["value"] - y, 2),
                # without what the other watched films taught
                "plain": _r(min(10.0, max(1.0, r["total"] - r["learned"]))),
                "slug": slug,
                "imdb": imdb,
                "imdb_miss": None if imdb is None else _r(r["value"] - imdb, 2),
            }
        )

    def average(key: str) -> tuple[int, float | None]:
        misses = [abs(f[key]) for f in films if f[key] is not None]
        return len(misses), float(np.mean(misses)) if misses else None

    n, mae = average("miss")
    imdb_n, imdb_mae = average("imdb_miss")
    need = tax.calibration.min_films
    return {
        "n": n,
        "needed": need,
        "mae": _r(mae),
        # half the width of the likely range, once enough watched films have tested it
        "range": _r(lens.cfg.interval_k * mae) if mae is not None and n >= need else None,
        "imdb_n": imdb_n,
        "imdb_mae": _r(imdb_mae),
        "films": films,
    }


def history(vs: Sequence[ModelVersion]) -> list[dict[str, Any]]:
    """What every automatic fit decided, newest first."""
    return [
        {
            "version": v.version,
            "created_at": v.created_at.isoformat() if v.created_at else None,
            "status": v.status,
            "fanbase": (v.report.get("fanbase") or {}).get("why"),
            **{k: a.get(k) for k in ("films", "new_mae", "active_mae", "adopted", "why")},
        }
        for v in vs
        if (a := v.report.get("against_active"))
    ][:12]


def status(s: Session, today: date | None = None) -> dict[str, Any]:
    """The starting level: the active calibration, or the newest one, and what is new since. Its
    films were never watched, so its errors are not the software's accuracy (`watched` is)."""
    vs = versions(s)
    v = next((x for x in vs if x.status == "active"), vs[0] if vs else None)
    rows = list(s.scalars(select(WhistleScore)))
    cal = active(s)
    known = {f.slug for f in cal.films} if cal else set()
    scored = [r for r in rows if rating_of(r, today) is not None]
    return {
        "synced_at": max((r.fetched_at for r in rows), default=None),
        "films": len(rows),
        "scored": len(scored),
        "learning": history(vs),
        "new_since_fit": sum(1 for r in scored if r.slug not in known) if cal else len(scored),
        "calibration": None
        if v is None
        else {
            "id": v.id,
            "version": v.version,
            "status": v.status,
            "created_at": v.created_at,
            "report": v.report,
        },
    }
