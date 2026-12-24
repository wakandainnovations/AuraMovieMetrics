"""Fits a persona's term weights on the films it already rated (P25).

- Backtest: for every rated film in the window, the persona's traits are computed
  from films and posts **before its release day**, and the same term code as a live rating gives
  its unweighted terms. Its own outcome never enters its own terms.
- Fit: the terms' weights by ridge towards the YAML defaults, within [0, max_weight]. Craft is not
  fitted (these films were not analysed); an average film is assumed.
- Judgement: leave-one-out error of base rate alone, defaults and fit. A fit is accepted
  only when it beats the base rate by the YAML margin; a rejected one keeps the defaults.

With `include_forward`, films this persona predicted before their release and whose Whistle is known
(P26) join the training set with the terms frozen then. That fit is only ever proposed.

The Whistle calibration (services/whistle_fit.py) takes precedence over these fits when active.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from amm.db.models import ModelVersion
from amm.services import persona_capture as cap
from amm.services import personas as ps
from amm.services.aura_history import norm_name
from amm.services.persona_market import surround
from amm.services.persona_rating import KIND, Lens, model_versions
from amm.services.persona_ridge import Array, fit_rating
from amm.services.persona_signals import composite_weights, film_in
from amm.services.persona_source import (
    Film,
    Post,
    SourceData,
    imdb_truths,
    load_cast,
    load_entities,
    load_feedback,
    load_films,
    load_genders,
    load_posts,
    naive_utc,
    truth,
    window,
)
from amm.services.persona_terms import (
    FilmTerms,
    default_weights,
    facts_of,
    features,
    percentile,
)
from amm.services.persona_traits import _r
from amm.services.social_source import read_only
from amm.taxonomy.persona_rating import FITTED, PersonaRatingTaxonomy, persona_rating_hash
from amm.taxonomy.personas import Persona
from amm.taxonomy.social import load_social

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]


# --------------------------------------------------------------------------------------------
# History as it stood before each release
# --------------------------------------------------------------------------------------------
class Timeline:
    """All films and posts of the backtest, loaded once and cut per release date in memory."""

    def __init__(self, lens: Lens, as_of: date) -> None:
        self.lens = lens
        self.tax, self.soc = lens.tax, load_social()
        self.pad = timedelta(days=self.tax.traits.clash.days)
        lo = window(window(as_of, self.tax.window_years)[0], self.tax.window_years)[0]
        with lens.sf() as s:
            imdb = imdb_truths(s)
        with read_only(lens.engine) as conn:
            self.films = load_films(conn, self.tax, lo - self.pad, as_of, imdb)
            self.roles = load_cast(conn, self.tax, self.films)
            self.entities = load_entities(conn, self.soc, self.tax.source.schema_, self.films)
            pd = load_posts(
                conn, self.tax, self.soc, naive_utc(lo) or datetime.min,
                naive_utc(as_of) or datetime.max, self.entities,
            )  # fmt: skip
            self.feedback = load_feedback(conn, self.soc, self.tax.source.schema_, self.entities)
            self.genders = load_genders(conn, self.tax, self.films)
        self.posts, self.author_posts, self.counts = pd.posts, pd.author_posts, pd.counts
        self.stored = cap.load_stored(lens.sf)

    def data_before(self, day: date) -> SourceData:
        """Exactly what `load_all` would return as of `day`, on fresh post objects."""
        start, _ = window(day, self.tax.window_years)
        lo, hi = naive_utc(start) or datetime.min, naive_utc(day) or datetime.max
        return SourceData(
            as_of=day,
            window_start=start,
            films=[f for f in self.films if start - self.pad <= f.release < day],
            roles=self.roles,
            entities=self.entities,
            posts=[_fresh(p) for p in self.posts if lo <= p.at < hi],
            author_posts=self.author_posts,
            feedback=[f for f in self.feedback if f.analysed_at is None or f.analysed_at < hi],
            counts=self.counts,
            genders=self.genders,
        )

    def prepare(self, day: date, personas: list[Persona]) -> ps.Prepared:
        return ps.prepare(
            self.data_before(day), self.tax, self.soc, personas, None, stored=self.stored
        )


def _fresh(p: Post) -> Post:
    """A post without what an earlier `prepare` derived from it."""
    return replace(
        p, kind="other", polarity=None, polarity_source=None, people=set(), film_key=None,
        genres=[], segments=set(), tags={}, kw={}, flags=[], text_people={}, stored_words=None,
        from_capture=False,
    )  # fmt: skip


@dataclass
class Case:
    """One historical film: its terms as of its release, and what happened."""

    film: Film
    x: dict[str, float]  # term → unweighted value
    base: float  # the persona's rating base rate then
    rating: float
    weight: float  # review-bombed films count less, languages by market size
    bombed: bool
    expected: float | None  # hype level, 0-1
    posts: int  # opinion posts the traits rested on


def merge_forward(cases: Sequence[Case], forward: Sequence[Case]) -> list[Case]:
    own = {(norm_name(c.film.title), c.film.language) for c in forward}
    return [c for c in cases if (norm_name(c.film.title), c.film.language) not in own] + list(
        forward
    )


def backtest(
    lens: Lens,
    personas: Sequence[Persona],
    as_of: date,
    progress: Progress | None = None,
    forward: Mapping[str, list[Case]] | None = None,
) -> dict[str, list[Case]]:
    """Every persona's rated films, each with the terms known on the eve of release. A `forward`
    case replaces the reconstructed one of the same film."""
    tl = Timeline(lens, as_of)
    sur, tax, cfg = lens.surroundings, lens.tax, lens.cfg
    start, _ = window(as_of, tax.window_years)
    todo: dict[date, list[tuple[Persona, Film]]] = {}
    now = tl.prepare(as_of, list(personas))
    bombed = {p.id: set(ps.bombed(now.data, tax, p)) for p in personas}
    for f in tl.films:
        if f.release < start or truth(f, tax)[0] is None:
            continue
        for p in personas:
            if film_in(f, p):
                todo.setdefault(f.release, []).append((p, f))
    out: dict[str, list[Case]] = {p.id: [] for p in personas}
    for i, (day, pairs) in enumerate(sorted(todo.items(), key=lambda kv: kv[0])):
        here = {p.id: p for p, _ in pairs}
        prep = tl.prepare(day, list(here.values()))
        hist = lens.history(day)
        traits = {
            pid: ps.persona_traits(prep, tax, p, hist, films_only=True) for pid, p in here.items()
        }
        lens.forget(day)
        for p, f in pairs:
            tr = traits[p.id]
            rating = truth(f, tax)[0]
            if tr["base"]["rating"].get("weighted") is None or rating is None:
                continue
            facts = facts_of(f, lens.tags.get(f.key), cfg)
            m = surround(facts, f.key, sur, p, tr, hist, lens.atax)
            out[p.id].append(
                Case(
                    film=f,
                    x=features(FilmTerms(tr, facts, m, cfg, tax)),
                    base=float(tr["base"]["rating"]["weighted"]),
                    rating=rating,
                    weight=tax.rating_bombing.weight if f.key in bombed[p.id] else 1.0,
                    bombed=f.key in bombed[p.id],
                    expected=(m.hype or {}).get("level"),
                    posts=int(tr["base"]["sentiment"].get("n") or 0),
                )
            )
        if progress and i % 10 == 0:
            progress(i / len(todo), f"traits before {day} ({i + 1} of {len(todo)} dates)")
    for p in personas:  # each language counts by its market, as in the persona itself
        cs = out[p.id] = merge_forward(out[p.id], (forward or {}).get(p.id, []))
        ws = composite_weights(cs, lambda c: c.film.language, tax.language_weights(p))
        for c, k in zip(cs, ws, strict=True):
            c.weight *= k
    return out


# --------------------------------------------------------------------------------------------
# The model
# --------------------------------------------------------------------------------------------
def _wmean(v: Array, w: Array) -> float:
    return float((v * w).sum() / w.sum())


def _matrix(cases: Sequence[Case]) -> Array:
    return np.array([[c.x[k] for k in FITTED] for c in cases], dtype=float)


def judge_rating(cases: Sequence[Case], d: Array, cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    use = cases
    out: dict[str, Any] = {"n": len(use), "accepted": False}
    if len(use) < cfg.fit.min_films:
        return out | {
            "status": "insufficient",
            "why": f"{len(use)} rated films with traits; {cfg.fit.min_films} needed.",
        }
    X = _matrix(use)
    y = np.array([c.rating - c.base for c in use])
    w = np.array([c.weight for c in use])
    loo = np.array(
        [
            X[i] @ fit_rating(np.delete(X, i, 0), np.delete(y, i), np.delete(w, i), d, cfg)
            for i in range(len(use))
        ]
    )
    mae = {
        "base": _wmean(np.abs(y), w),
        "default": _wmean(np.abs(y - X @ d), w),
        "fitted": _wmean(np.abs(y - loo), w),
    }
    ok = mae["fitted"] <= mae["base"] - cfg.fit.accept_mae
    b = fit_rating(X, y, w, d, cfg)
    return out | {
        "status": "improves" if ok else "rejected",
        "accepted": ok,
        "loo_mae": {k: _r(v) for k, v in mae.items()},
        "weights": dict(zip(FITTED, (round(float(v), 4) for v in b), strict=True)),
        "why": f"Leave-one-out error {mae['fitted']:.3f} against {mae['base']:.3f} for the base "
        f"rate alone (defaults {mae['default']:.3f}), {len(use)} films. "
        + (
            "Accepted."
            if ok
            else f"Not better by {cfg.fit.accept_mae:g}, so the default weights stay."
        ),
    }


# --------------------------------------------------------------------------------------------
# Does hype cost rating?
# --------------------------------------------------------------------------------------------
def hype_effect(cases: Sequence[Case], cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    """Slope of the rating residual on the expected level (0 to 1), with a bootstrap interval.
    Craft is unknown for these films, so this says what expectation did to films on average."""
    use = [c for c in cases if c.expected is not None]
    out: dict[str, Any] = {"n": len(use)}
    if len(use) < cfg.fit.min_films:
        return out | {"status": "insufficient", "text": f"{len(use)} films with an expected level."}
    x = np.array([float(c.expected or 0) for c in use])
    y = np.array([c.rating - c.base for c in use])

    def slope(i: Array) -> float:
        a = x[i] - x[i].mean()
        s = float((a * a).sum())
        return float((a * y[i]).sum() / s) if s > 1e-9 else 0.0

    rng = np.random.default_rng(cfg.fit.seed)
    boot = [slope(rng.integers(0, len(use), len(use))) for _ in range(cfg.fit.hype_bootstrap)]
    lo, hi = (float(v) for v in np.quantile(boot, [0.025, 0.975]))
    b = slope(np.arange(len(use)))
    if hi < 0:
        verdict = "Films expected to be big were rated lower: history supports a hype penalty."
    elif lo > 0:
        verdict = "Films expected to be big were rated higher: history shows no hype penalty."
    else:
        verdict = "The interval includes 0: history does not settle whether hype costs rating."
    return out | {"status": "ok", "slope": _r(b), "ci_low": _r(lo), "ci_high": _r(hi),
                  "text": verdict}  # fmt: skip


def hype_penalties(cases: Sequence[Case], cfg: PersonaRatingTaxonomy, top: int = 5
                   ) -> list[dict[str, Any]]:  # fmt: skip
    """The films that fell furthest below their expectation. A sanity check, not an input: the
    delivered level here is the real rating's place among this audience's ratings."""
    rated = [c for c in cases if c.expected is not None]
    vals = [c.rating for c in rated]
    rows = []
    for c in rated:
        got = float(percentile(vals, c.rating) or 0) / 100
        gap = float(c.expected or 0) - got - cfg.hype.dead_zone
        if gap > 0:
            rows.append(
                {
                    "key": c.film.key,
                    "title": c.film.title,
                    "year": c.film.year,
                    "language": c.film.language,
                    "rating": c.rating,
                    "expected": _r(c.expected),
                    "delivered": _r(got),
                    "penalty": _r(-min(cfg.hype.cap, gap) * cfg.weights["disappointment"]),
                    "gap": _r(gap),
                }
            )
    rows.sort(key=lambda r: -float(r["gap"] or 0))  # type: ignore[arg-type]
    return rows[:top]


# --------------------------------------------------------------------------------------------
# Fit, activate, roll back
# --------------------------------------------------------------------------------------------
def report_of(cases: Sequence[Case], cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    d = default_weights(cfg)
    vec = np.array([d[k] for k in FITTED], dtype=float)
    return {
        "rating": judge_rating(cases, vec, cfg),
        "films": len(cases),
        "bombed": sum(1 for c in cases if c.bombed),
        "with_posts": sum(1 for c in cases if c.posts),
        "term_coverage": {k: sum(1 for c in cases if abs(c.x[k]) > 1e-9) for k in FITTED},
        "hype_effect": hype_effect(cases, cfg),
        "hype_penalties": hype_penalties(cases, cfg),
    }


def fit(
    lens: Lens,
    persona_ids: Sequence[str] | None = None,
    *,
    as_of: date | None = None,
    note: str | None = None,
    progress: Progress | None = None,
    include_forward: bool = False,
) -> list[ModelVersion]:
    """One new model version per persona: `proposed` when the fit is accepted, else
    `rejected` (kept for its report; it cannot be activated)."""
    cfg = lens.cfg
    personas = [lens.persona(x) for x in persona_ids or [p.id for p in lens.tax.enabled]]
    on = as_of or lens.today
    forward: dict[str, list[Case]] = {}
    if include_forward:
        from amm.services.persona_forward import training_cases

        with lens.sf() as s:
            forward = {p.id: training_cases(s, p.id) for p in personas}
    cases = backtest(lens, personas, on, progress, forward)
    stamp = f"{datetime.now(UTC):%Y%m%d-%H%M%S%f}"[:18]
    out = []
    with lens.sf.begin() as s:
        for p in personas:
            rep = report_of(cases[p.id], cfg)
            r = rep["rating"]
            acc, d = bool(r["accepted"]), default_weights(cfg)
            weights = {
                "persona": p.id,
                "accepted": {"rating": acc},
                "rating": r["weights"] if acc else d,
            }
            mv = ModelVersion(
                kind=KIND,
                version=f"pr-{p.id}-{stamp}"[:48],
                status="proposed"
                if acc
                else "insufficient"
                if r["status"] == "insufficient"
                else "rejected",
                weights=weights,
                baseline={"rating": d},
                report={
                    **rep,
                    "as_of": on.isoformat(),
                    "taxonomy": {"version": cfg.version, "hash": persona_rating_hash()},
                    "note": "Craft is not fitted: these films were not analysed.",
                    **(
                        {"forward": {"n": len(fw), "films": sorted(c.film.key for c in fw)}}
                        if (fw := forward.get(p.id)) is not None
                        else {}
                    ),
                },
                n_samples=int(rep["films"]),
                note=note,
            )
            s.add(mv)
            out.append(mv)
        s.flush()
        for mv in out:
            s.refresh(mv)
            s.expunge(mv)
    if progress:
        progress(1.0, "done")
    return out


def activate(s: Session, version_id: int) -> ModelVersion:
    mv = s.get(ModelVersion, version_id)
    if mv is None or mv.kind != KIND:
        raise ValueError(f"no persona rating version {version_id}")
    if not mv.weights["accepted"].get("rating"):
        raise ValueError(f"version {mv.version} did not beat the base rate; the defaults stay")
    for v in model_versions(s, mv.weights["persona"]):
        if v.status == "active" and v.id != mv.id:
            v.status = "retired"
    mv.status, mv.activated_at = "active", datetime.now(UTC)
    s.flush()
    return mv


def rollback(s: Session, persona_id: str) -> None:
    """Back to the YAML defaults for this persona."""
    for v in model_versions(s, persona_id):
        if v.status == "active":
            v.status = "retired"
    s.flush()


def version_view(v: ModelVersion) -> dict[str, Any]:
    return {
        "id": v.id,
        "version": v.version,
        "status": v.status,
        "persona": v.weights["persona"],
        "accepted": bool(v.weights["accepted"].get("rating")),
        "weights": v.weights["rating"],
        "n_samples": v.n_samples,
        "report": v.report,
        "note": v.note,
        "created_at": v.created_at.isoformat() if v.created_at else None,
        "activated_at": v.activated_at.isoformat() if v.activated_at else None,
    }


def status(s: Session, persona_id: str, cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    vs = model_versions(s, persona_id)
    act = next((v for v in vs if v.status == "active"), None)
    d = default_weights(cfg)
    using = "fitted" if act and act.weights["accepted"].get("rating") else "default"
    if act:
        text = f"Version {act.version} is active."
    elif not vs:
        text = "Never fitted: the default weights are used."
    elif vs[0].status == "proposed":
        text = f"Version {vs[0].version} beat the base rate and waits to be activated."
    else:
        text = "The last fit did not beat the base rate, so the default weights are used."
    return {
        "persona": persona_id,
        "active": version_view(act) if act else None,
        "latest": version_view(vs[0]) if vs else None,
        "versions": [version_view(v) for v in vs[:10]],
        "defaults": d,
        "using": using,
        "text": text,
        "terms": list(FITTED),
        "accept": {"mae": cfg.fit.accept_mae},
    }
