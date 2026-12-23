"""Fits a persona's term weights on the films it already rated (P25).

- Backtest: for every rated or hit-labelled film in the window, the persona's traits are computed
  from films and posts **before its release day**, and the same term code as a live rating gives
  its unweighted terms. Its own outcome never enters its own terms.
- Fit: the terms' weights by ridge towards the YAML defaults, within [0, max_weight]. Craft is not
  fitted (these films were not analysed); an average film is assumed.
- Judgement: leave-one-out error of base rate alone, defaults and fit. A target's fit is accepted
  only when it beats the base rate by the YAML margin; a rejected one keeps the defaults.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
from scipy.optimize import minimize
from sqlalchemy.orm import Session

from amm.db.models import ModelVersion
from amm.services import persona_capture as cap
from amm.services import personas as ps
from amm.services.persona_market import surround
from amm.services.persona_rating import KIND, Lens, model_versions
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
    load_posts,
    naive_utc,
    truth,
    window,
)
from amm.services.persona_terms import (
    CLASSES,
    TARGETS,
    FilmTerms,
    base_shares,
    default_weights,
    facts_of,
    features,
    logit,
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
    x: dict[str, dict[str, float]]  # target → term → unweighted value
    base: float  # the persona's rating base rate then
    shares: dict[str, float]  # … and its hit / average / flop shares
    rating: float | None
    label: str | None
    weight: float  # review-bombed films count less, languages by market size
    bombed: bool
    expected: float | None  # hype level, 0-1
    posts: int  # opinion posts the traits rested on


def backtest(
    lens: Lens, personas: Sequence[Persona], as_of: date, progress: Progress | None = None
) -> dict[str, list[Case]]:
    """Every persona's films with an outcome, each with the terms known on the eve of release."""
    tl = Timeline(lens, as_of)
    sur, tax, cfg = lens.surroundings, lens.tax, lens.cfg
    start, _ = window(as_of, tax.window_years)
    todo: dict[date, list[tuple[Persona, Film]]] = {}
    now = tl.prepare(as_of, list(personas))
    bombed = {p.id: set(ps.bombed(now.data, tax, p)) for p in personas}
    for f in tl.films:
        if f.release < start or (truth(f, tax)[0] is None and f.hit_label not in CLASSES):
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
            if tr["base"]["rating"].get("weighted") is None or not tr["base"]["hit"].get("counts"):
                continue
            facts = facts_of(f, lens.tags.get(f.key), cfg)
            views = sur.views_of(f)
            m = surround(facts, f.key, sur, p, tr, hist, lens.atax, views=views)
            out[p.id].append(
                Case(
                    film=f,
                    x=features(FilmTerms(tr, facts, m, cfg, tax)),
                    base=float(tr["base"]["rating"]["weighted"]),
                    shares=base_shares(tr),
                    rating=truth(f, tax)[0],
                    label=f.hit_label if f.hit_label in CLASSES else None,
                    weight=tax.rating_bombing.weight if f.key in bombed[p.id] else 1.0,
                    bombed=f.key in bombed[p.id],
                    expected=(m.hype or {}).get("level"),
                    posts=int(tr["base"]["sentiment"].get("n") or 0),
                )
            )
        if progress and i % 10 == 0:
            progress(i / len(todo), f"traits before {day} ({i + 1} of {len(todo)} dates)")
    for p in personas:  # each language counts by its market, as in the persona itself
        cs = out[p.id]
        ws = composite_weights(cs, lambda c: c.film.language, tax.language_weights(p))
        for c, k in zip(cs, ws, strict=True):
            c.weight *= k
    return out


# --------------------------------------------------------------------------------------------
# The two models
# --------------------------------------------------------------------------------------------
Array = np.ndarray[Any, Any]


def _penalty(X: Array, w: Array, films: float) -> Array:
    """Ridge strength per term: `films` average films' worth of its own spread."""
    return np.asarray(films * (w[:, None] * X * X).sum(0) / max(float(w.sum()), 1e-9))


def fit_rating(X: Array, y: Array, w: Array, d: Array, cfg: PersonaRatingTaxonomy) -> Array:
    """argmin Σ w (y - X b)² + λ (b - d)², 0 ≤ b ≤ max. A term that is always 0 stays put."""
    lam = _penalty(X, w, cfg.fit.ridge_films)
    H = (w[:, None] * X).T @ X + np.diag(lam)
    g = (w[:, None] * X).T @ y + lam * d
    b = d.copy()
    live = np.diag(H) > 1e-12
    for _ in range(500):
        old = b.copy()
        for k in np.flatnonzero(live):
            r = g[k] - H[k] @ b + H[k, k] * b[k]
            b[k] = min(cfg.max_weight, max(0.0, r / H[k, k]))
        if float(np.abs(b - old).max(initial=0.0)) < 1e-9:
            break
    return b


def class_probs(eta: Array, cuts: Array) -> Array:
    """(n, 3) in CLASSES order; `cuts` = logits of flop and of flop-or-average per film."""
    lo = 1 / (1 + np.exp(-(cuts[:, 0] - eta)))
    hi = 1 / (1 + np.exp(-(cuts[:, 1] - eta)))
    return np.asarray(np.clip(np.stack([1 - hi, hi - lo, lo], axis=1), 1e-9, 1.0))


def fit_hit(X: Array, y: Array, cuts: Array, w: Array, d: Array,
            cfg: PersonaRatingTaxonomy) -> Array:  # fmt: skip
    """The ordered-logit weights: likelihood plus the same ridge towards the defaults."""
    # a film carries p(1-p) ≈ 0.25 of information per squared logit
    lam = 0.25 * _penalty(X, w, cfg.fit.ridge_films)
    live = np.flatnonzero((X * X).sum(0) > 1e-12)
    if not len(live):
        return d.copy()
    Z = X[:, live]
    rest = X @ d - Z @ d[live]

    def loss(b: Array) -> float:
        p = class_probs(rest + Z @ b, cuts)[np.arange(len(y)), y]
        return float(-(w * np.log(p)).sum() + 0.5 * (lam[live] * (b - d[live]) ** 2).sum())

    res = minimize(loss, d[live], method="L-BFGS-B", bounds=[(0.0, cfg.max_weight)] * len(live))
    out = d.copy()
    out[live] = res.x
    return out


def _wmean(v: Array, w: Array) -> float:
    return float((v * w).sum() / w.sum())


def _matrix(cases: Sequence[Case], target: str) -> Array:
    return np.array([[c.x[target][k] for k in FITTED] for c in cases], dtype=float)


def judge_rating(cases: Sequence[Case], d: Array, cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    use = [c for c in cases if c.rating is not None]
    out: dict[str, Any] = {"n": len(use), "accepted": False}
    if len(use) < cfg.fit.min_films:
        return out | {
            "status": "insufficient",
            "why": f"{len(use)} rated films with traits; {cfg.fit.min_films} needed.",
        }
    X = _matrix(use, "rating")
    y = np.array([float(c.rating or 0) - c.base for c in use])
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


def judge_hit(cases: Sequence[Case], d: Array, cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    use = [c for c in cases if c.label is not None]
    out: dict[str, Any] = {"n": len(use), "accepted": False}
    if len(use) < cfg.fit.min_films:
        return out | {
            "status": "insufficient",
            "why": f"{len(use)} hit-labelled films with traits; {cfg.fit.min_films} needed.",
        }
    X = _matrix(use, "hit")
    y = np.array([CLASSES.index(str(c.label)) for c in use])
    w = np.array([c.weight for c in use])
    cuts = np.array(
        [[logit(c.shares["flop"]), logit(c.shares["flop"] + c.shares["avg"])] for c in use]
    )
    n = np.arange(len(use))
    loo = np.array(
        [
            X[i]
            @ fit_hit(np.delete(X, i, 0), np.delete(y, i), np.delete(cuts, i, 0), np.delete(w, i),
                      d, cfg)
            for i in n
        ]
    )  # fmt: skip
    ll, acc = {}, {}
    for k, eta in (("base", np.zeros(len(use))), ("default", X @ d), ("fitted", loo)):
        p = class_probs(eta, cuts)
        ll[k] = _wmean(-np.log(p[n, y]), w)
        acc[k] = _wmean((p.argmax(1) == y).astype(float), w)
    ok = ll["fitted"] <= ll["base"] - cfg.fit.accept_log_loss and acc["fitted"] >= acc["base"]
    b = fit_hit(X, y, cuts, w, d, cfg)
    return out | {
        "status": "improves" if ok else "rejected",
        "accepted": ok,
        "log_loss": {k: _r(v) for k, v in ll.items()},
        "accuracy": {k: _r(v) for k, v in acc.items()},
        "weights": dict(zip(FITTED, (round(float(v), 4) for v in b), strict=True)),
        "why": f"Leave-one-out log loss {ll['fitted']:.3f} against {ll['base']:.3f} for the base "
        f"shares (defaults {ll['default']:.3f}); accuracy {acc['fitted']:.0%} against "
        f"{acc['base']:.0%}; {len(use)} films. "
        + ("Accepted." if ok else "Not better by enough, so the default weights stay."),
    }


# --------------------------------------------------------------------------------------------
# Does hype cost rating?
# --------------------------------------------------------------------------------------------
def hype_effect(cases: Sequence[Case], cfg: PersonaRatingTaxonomy) -> dict[str, Any]:
    """Slope of the rating residual on the expected level (0 to 1), with a bootstrap interval.
    Craft is unknown for these films, so this says what expectation did to films on average."""
    use = [c for c in cases if c.rating is not None and c.expected is not None]
    out: dict[str, Any] = {"n": len(use)}
    if len(use) < cfg.fit.min_films:
        return out | {"status": "insufficient", "text": f"{len(use)} films with an expected level."}
    x = np.array([float(c.expected or 0) for c in use])
    y = np.array([float(c.rating or 0) - c.base for c in use])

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
    rated = [c for c in cases if c.rating is not None and c.expected is not None]
    vals = [float(c.rating or 0) for c in rated]
    rows = []
    for c in rated:
        got = float(percentile(vals, float(c.rating or 0)) or 0) / 100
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
                    "penalty": _r(-min(cfg.hype.cap, gap) * cfg.weights.rating["disappointment"]),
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
    vec = {t: np.array([d[t][k] for k in FITTED], dtype=float) for t in TARGETS}
    return {
        "rating": judge_rating(cases, vec["rating"], cfg),
        "hit": judge_hit(cases, vec["hit"], cfg),
        "films": len(cases),
        "bombed": sum(1 for c in cases if c.bombed),
        "with_posts": sum(1 for c in cases if c.posts),
        "term_coverage": {
            t: {k: sum(1 for c in cases if abs(c.x[t][k]) > 1e-9) for k in FITTED} for t in TARGETS
        },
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
) -> list[ModelVersion]:
    """One new model version per persona: `proposed` when a target's fit is accepted, else
    `rejected` (kept for its report; it cannot be activated)."""
    cfg = lens.cfg
    personas = [lens.persona(x) for x in persona_ids or [p.id for p in lens.tax.enabled]]
    on = as_of or lens.today
    cases = backtest(lens, personas, on, progress)
    stamp = f"{datetime.now(UTC):%Y%m%d-%H%M%S%f}"[:18]
    out = []
    with lens.sf.begin() as s:
        for p in personas:
            rep = report_of(cases[p.id], cfg)
            acc = {t: bool(rep[t]["accepted"]) for t in TARGETS}
            d = default_weights(cfg)
            weights: dict[str, Any] = {"persona": p.id, "accepted": acc}
            for t in TARGETS:
                weights[t] = rep[t]["weights"] if acc[t] else d[t]
            few = all(rep[t]["status"] == "insufficient" for t in TARGETS)
            mv = ModelVersion(
                kind=KIND,
                version=f"pr-{p.id}-{stamp}"[:48],
                status="proposed" if any(acc.values()) else "insufficient" if few else "rejected",
                weights=weights,
                baseline=d,
                report={
                    **rep,
                    "as_of": on.isoformat(),
                    "taxonomy": {"version": cfg.version, "hash": persona_rating_hash()},
                    "note": "Craft is not fitted: these films were not analysed.",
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
    if not any(mv.weights["accepted"].values()):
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
        "accepted": v.weights["accepted"],
        "weights": {t: v.weights[t] for t in TARGETS},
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
    using = {t: "fitted" if act and act.weights["accepted"][t] else "default" for t in TARGETS}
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
        "accept": {"mae": cfg.fit.accept_mae, "log_loss": cfg.fit.accept_log_loss},
    }
