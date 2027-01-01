"""Rating outlook (P22): an IMDb-style audience rating for a film, and what to change to raise it.

The virtual-audience (VA) rating (scorecard `rating`, 0-10) is our measurement. It is not on IMDb's
scale, so it is mapped onto it, and what the map is depends on how many films have real ratings:

* **Base rate**: the rating_10 of well-voted films in the same language in AuraPredictor's
  `india_movies_data_collection` (read-only). It is the estimate that knows nothing about the film.
* **Provisional** (no active calibration): base rate + `slope` x (VA - `va_center`), a judgement
  from outlook.yaml. Its interval is the base rate's own spread (± k x MAE of guessing the mean),
  because it has not been tested.
* **Calibrated** (an active `audience_rating` model version): a fit on films that have both a VA
  rating and a real rating, chosen only if its leave-one-out error beats the base rate and the
  provisional map. Affine (rating - base rate = a + b x (VA - center), shrunk towards the
  provisional map) from `min_films` films; ridge over the eight components and three penalties
  from `min_films_components`. The interval is ± k x its leave-one-out MAE.

Real ratings come from an entered IMDb rating (`rating_truths`), else AuraPredictor's
rating_10, else TMDB's vote average, each used only with enough votes (outlook.yaml `truth`).

Improvements are counterfactuals of the same rating formula the scorecard uses: raise one component
to `target` or remove one penalty, recompute the VA rating, map both through the estimate, and
the difference is the fix's impact on the IMDb-style rating. Each fix names its scenes and
timecodes. "Missing" is a genre checklist (outlook.yaml `expectations`) against the scene types and
metrics we detected.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from amm.db.models import ModelVersion, Movie, MovieScorecard, RatingTruth, Scene
from amm.services import whistle as wh
from amm.services.benchmarks import title_key
from amm.services.learned import fix_factor, shifts_for
from amm.services.movie_scorecard import ELEMENTS, SCORECARD_VERSION, exact_verdict
from amm.services.partial_film import teaches
from amm.taxonomy.learning import load_learning
from amm.taxonomy.outlook import OutlookTaxonomy, load_outlook
from amm.taxonomy.scorecard import load_scorecard

KIND = "audience_rating"
COMPONENTS = (
    "engagement",
    "first_act",
    "interval",
    "climax",
    "craft",
    "songs",
    "variety",
    "repeat",
    "story",
    "direction",
    "supporting",
    "emotion",
)
PENALTIES = ("sagging_middle", "second_half_drop", "drag_share")
LABELS = {
    "engagement": "Audience engagement",
    "first_act": "First act",
    "interval": "Interval hook",
    "climax": "Climax payoff",
    "craft": "Craft",
    "songs": "Songs",
    "variety": "Emotional variety",
    "repeat": "Memorable moments",
    "story": "Story",
    "direction": "Direction",
    "supporting": "Supporting cast",
    "emotion": "Emotion",
}
METRIC_OF = {
    "first_act": "first_act_grip",
    "interval": "interval_hook",
    "climax": "climax_payoff",
    "variety": "variety",
    "repeat": "repeat_value",
    "story": "judged_story",
    "direction": "judged_direction",
    "supporting": "judged_supporting",
    "emotion": "judged_emotion",
}

_KEY = "regexp_replace(lower(coalesce(movie_name, '')), '[^a-z0-9]', '', 'g')"
TRUTH_SQL = text(
    f"""
    SELECT movie_name, release_date, language, rating_10, rating_range
    FROM public.india_movies_data_collection
    WHERE {_KEY} = :key AND rating_10 IS NOT NULL
    ORDER BY release_date
    """
)
BASE_SQL = text(
    """
    SELECT lower(language) AS language, rating_10
    FROM public.india_movies_data_collection
    WHERE rating_10 IS NOT NULL AND rating_10 > 0 AND rating_range >= :min_range
    """
)
CANDIDATES_SQL = text(
    """
    SELECT movie_name, release_date, lower(language) AS language, rating_10, rating_range,
           hit_flop_avg
    FROM public.india_movies_data_collection
    WHERE rating_10 IS NOT NULL AND rating_10 > 0 AND rating_range >= :min_range
      AND (:language = '' OR lower(language) = :language)
    ORDER BY release_date DESC
    """
)


def _r(x: float | None, nd: int = 2) -> float | None:
    return None if x is None else round(float(x), nd)


def tc(t: float) -> str:
    t = max(0, round(float(t)))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _year(x: Any) -> int | None:
    s = str(x or "")[:4]
    return int(s) if s.isdigit() else None


def language_name(code: str | None) -> str | None:
    """Our ISO code (TMDB original_language) → AuraPredictor's language name."""
    if not code:
        return None
    from amm.taxonomy.predictor import load_predictor

    langs = load_predictor().aura_predictor.languages
    return langs.get(code.lower(), code.lower())


def tables_available(s: Session) -> bool:
    return bool(
        s.execute(text("SELECT to_regclass('public.india_movies_data_collection')")).scalar()
    )


# --------------------------------------------------------------------------------------------
# Base rate
# --------------------------------------------------------------------------------------------
@dataclass
class Prior:
    mean: float
    sd: float
    mae: float  # mean |rating - mean|: the error of guessing the base rate
    n: int
    language: str | None
    basis: str
    quartiles: tuple[float, float, float] | None = None
    values: list[float] = field(default_factory=list, repr=False)

    def percentile(self, x: float) -> float | None:
        if not self.values:
            return None
        return round(100.0 * sum(v <= x for v in self.values) / len(self.values), 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "mean": _r(self.mean),
            "sd": _r(self.sd),
            "mae": _r(self.mae),
            "n": self.n,
            "language": self.language,
            "basis": self.basis,
            "quartiles": list(self.quartiles) if self.quartiles else None,
        }


def _prior_from(vals: list[float], language: str | None, basis: str) -> Prior:
    a = np.asarray(vals, dtype=float)
    q = np.percentile(a, [25, 50, 75])
    return Prior(
        mean=float(a.mean()),
        sd=float(a.std(ddof=1)) if len(a) > 1 else 1.0,
        mae=float(np.abs(a - a.mean()).mean()),
        n=len(a),
        language=language,
        basis=basis,
        quartiles=(round(float(q[0]), 2), round(float(q[1]), 2), round(float(q[2]), 2)),
        values=sorted(float(v) for v in a),
    )


class BaseRates:
    """rating_10 by language, loaded once per request / calibration."""

    def __init__(self, s: Session | None, cfg: OutlookTaxonomy):
        self.cfg = cfg
        self.by_lang: dict[str, list[float]] = {}
        if s is not None and tables_available(s):
            for row in s.execute(BASE_SQL, {"min_range": cfg.prior.min_rating_range}):
                self.by_lang.setdefault(str(row.language), []).append(float(row.rating_10))

    def get(self, language: str | None) -> Prior:
        p = self.cfg.prior
        vals = self.by_lang.get(language or "", [])
        if len(vals) >= p.min_films:
            return _prior_from(
                vals,
                language,
                f"{len(vals)} {language} films, ≥ {p.min_rating_range} votes, "
                "AuraPredictor rating_10",
            )
        indian = [
            v for lang, vs in self.by_lang.items() if lang not in ("english", "french") for v in vs
        ]
        if len(indian) >= p.min_films:
            return _prior_from(
                indian,
                language,
                f"too few {language or 'same-language'} films ({len(vals)}): "
                f"{len(indian)} Indian-language films with ≥ {p.min_rating_range} votes",
            )
        fb = p.fallback
        return Prior(
            mean=fb["mean"],
            sd=fb["sd"],
            mae=0.8 * fb["sd"],
            n=0,
            language=language,
            basis="AuraPredictor data unavailable: outlook.yaml fallback",
        )


# --------------------------------------------------------------------------------------------
# Real ratings
# --------------------------------------------------------------------------------------------
def truth_candidates(s: Session, m: Movie, cfg: OutlookTaxonomy) -> list[dict[str, Any]]:
    """Every real-rating source for the film, each marked usable or not, best first."""
    out: list[dict[str, Any]] = []
    rules = {src.id: src for src in cfg.truth.sources}
    for src in cfg.truth.sources:
        if src.id == "whistle":
            row = wh.find(s, m)
            if row is not None and (y := wh.rating_of(row)) is not None:
                out.append(
                    {
                        "source": "whistle",
                        "label": src.label,
                        "value": y,
                        "votes": None,
                        "usable": True,
                        "why": f"{row.score:.0f}% on whistle-site, "
                        f"read {row.fetched_at.date().isoformat()}",
                    }
                )
        elif src.id == "imdb":
            rt = s.get(RatingTruth, m.id)
            if rt is not None and rt.imdb_rating is not None:
                votes = rt.imdb_votes
                ok = votes is None or votes >= src.min_votes
                out.append(
                    {
                        "source": "imdb",
                        "label": src.label,
                        "value": rt.imdb_rating,
                        "votes": votes,
                        "imdb_id": rt.imdb_id,
                        "usable": ok,
                        "why": "entered by a user"
                        + ("" if ok else f"; fewer than {src.min_votes} votes"),
                    }
                )
        elif src.id == "aura_rating_10" and tables_available(s):
            key = title_key(m.title or "")
            year = _year((m.tmdb or {}).get("release_date")) or m.year
            rows = list(s.execute(TRUTH_SQL, {"key": key})) if key else []
            near = [
                r
                for r in rows
                if year is None or ((y := _year(r.release_date)) is not None and abs(y - year) <= 1)
            ]
            if near:
                r = near[-1]
                rr = int(r.rating_range or 0)
                ok = rr >= rules["aura_rating_10"].min_rating_range
                out.append(
                    {
                        "source": "aura_rating_10",
                        "label": src.label,
                        "value": float(r.rating_10),
                        "votes": rr,
                        "matched": {
                            "movie_name": r.movie_name,
                            "release_date": str(r.release_date)[:10],
                            "language": r.language,
                        },
                        "usable": ok,
                        "why": f"vote band {rr}"
                        + ("" if ok else f" (< {src.min_rating_range}: too few votes)"),
                    }
                )
        elif src.id == "tmdb":
            t = m.tmdb or {}
            va, vc = t.get("vote_average"), t.get("vote_count")
            if isinstance(va, (int, float)) and va > 0:
                ok = int(vc or 0) >= src.min_votes
                out.append(
                    {
                        "source": "tmdb",
                        "label": src.label,
                        "value": float(va),
                        "votes": int(vc or 0),
                        "usable": ok,
                        "why": f"{int(vc or 0)} TMDB votes"
                        + ("" if ok else f" (< {src.min_votes}: too few to trust)"),
                    }
                )
    return out


def best_truth(cands: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    return next((c for c in cands if c["usable"]), None)


# --------------------------------------------------------------------------------------------
# The VA rating formula (same as movie_scorecard.rating_block) and model features
# --------------------------------------------------------------------------------------------
def va_value(
    components: Mapping[str, float | None], penalties: Mapping[str, float]
) -> float | None:
    w = load_scorecard().rating.weights
    got = {k: v for k, v in components.items() if v is not None and k in w}
    if not got:
        return None
    base = sum(w[k] * v for k, v in got.items()) / sum(w[k] for k in got)
    return float(min(10.0, max(0.0, base / 10 - sum(penalties.values()))))


def rating_inputs(rating: dict[str, Any]) -> tuple[dict[str, float | None], dict[str, float]]:
    comps = {
        k: (None if (c := (rating.get("components") or {}).get(k)) is None else c.get("value"))
        for k in COMPONENTS
    }
    pens = {k: float((rating.get("penalties") or {}).get(k) or 0.0) for k in PENALTIES}
    return comps, pens


def feature_vector(comps: Mapping[str, float | None], pens: Mapping[str, float]) -> list[float]:
    """Components on 0-10 (a missing one takes the film's own mean), then penalties."""
    got = [v for v in comps.values() if v is not None]
    fill = (sum(got) / len(got)) if got else 60.0
    return [(fill if comps.get(k) is None else float(comps[k] or 0)) / 10 for k in COMPONENTS] + [
        pens.get(k, 0.0) for k in PENALTIES
    ]


# --------------------------------------------------------------------------------------------
# Models: all predict the residual r = rating - base rate
# --------------------------------------------------------------------------------------------
def center_of(values: Sequence[float], cfg: OutlookTaxonomy) -> float:
    """What an average film scores with our virtual audience: the mean of the films watched, held
    back by `center_films` films at `va_center` while there are few."""
    pv = cfg.provisional
    return (pv.center_films * pv.va_center + sum(values)) / (pv.center_films + len(values))


def va_center(s: Session, movie_id: int, cfg: OutlookTaxonomy) -> tuple[float, int]:
    """`center_of` the other watched films scored like this one, and how many. A film is never
    compared with itself (nor with another analysis of it). No audience score is involved."""
    own = s.get(Movie, movie_id)
    rows = s.execute(
        select(Movie.id, Movie.tmdb_id, MovieScorecard.metrics["rating"].label("rating"))
        .join(MovieScorecard, MovieScorecard.movie_id == Movie.id)
        .where(
            Movie.kind == "film",
            MovieScorecard.version == SCORECARD_VERSION,
            MovieScorecard.overall_rating.is_not(None),
        )
        .order_by(Movie.id)
    )
    same = own.tmdb_id if own else None
    values = [
        v
        for r in rows
        if r.id != movie_id
        and (same is None or r.tmdb_id != same)
        and (v := exact_verdict(r.rating)) is not None
    ]
    return center_of(values, cfg), len(values)


def provisional_residual(va: float, cfg: OutlookTaxonomy, center: float | None = None) -> float:
    pv = cfg.provisional
    return pv.slope * (va - (pv.va_center if center is None else center))


def fit_affine(
    x: np.ndarray, r: np.ndarray, cfg: OutlookTaxonomy, center: float | None = None
) -> tuple[float, float]:
    """r ≈ a + b · (x - center), penalised towards (a = 0, b = slope) with the weight of
    `ridge_films` films spread like the sample."""
    c = cfg.provisional.va_center if center is None else center
    s0 = cfg.provisional.slope
    d = x - c
    lam = cfg.calibration.ridge_films
    var = float(np.var(d)) if len(d) > 1 else 1.0
    lam_a, lam_b = lam, lam * max(var, 0.25)
    # normal equations of Σ (r - a - b d)² + lam_a a² + lam_b (b - s0)²
    A = np.array([[len(d) + lam_a, d.sum()], [d.sum(), (d * d).sum() + lam_b]])
    y = np.array([r.sum(), (d * r).sum() + lam_b * s0])
    a, b = np.linalg.solve(A, y)
    return float(a), float(b)


def fit_components(X: np.ndarray, r: np.ndarray, cfg: OutlookTaxonomy) -> dict[str, Any]:
    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd < 1e-6] = 1.0
    Z = (X - mu) / sd
    lam = cfg.calibration.ridge_components
    a0 = float(r.mean())
    coef = np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ (r - a0))
    return {"intercept": a0, "coef": coef.tolist(), "mu": mu.tolist(), "sd": sd.tolist()}


def predict_components(model: dict[str, Any], X: np.ndarray) -> np.ndarray:
    Z = (X - np.asarray(model["mu"])) / np.asarray(model["sd"])
    return np.asarray(model["intercept"] + Z @ np.asarray(model["coef"]), dtype=float)


def residual(
    model: dict[str, Any] | None,
    va: float,
    feats: list[float],
    cfg: OutlookTaxonomy,
    center: float | None = None,
) -> float:
    if model is None or model.get("model") == "provisional":
        return provisional_residual(va, cfg, center)
    if model["model"] == "affine":
        return float(model["a"] + model["b"] * (va - model["center"]))
    if model["model"] == "components":
        return float(predict_components(model, np.asarray([feats]))[0])
    if model["model"] == "base_rate":
        return 0.0
    raise ValueError(f"unknown audience_rating model {model['model']!r}")


# --------------------------------------------------------------------------------------------
# Calibration
# --------------------------------------------------------------------------------------------
@dataclass
class Sample:
    movie_id: int
    title: str
    va: float
    feats: list[float]
    rating: float
    source: str
    prior: float


def gather(s: Session, cfg: OutlookTaxonomy, rates: BaseRates) -> list[Sample]:
    out, learning = [], load_learning()
    for sc in s.scalars(select(MovieScorecard).order_by(MovieScorecard.movie_id)):
        rating = (sc.metrics or {}).get("rating") or {}
        va = exact_verdict(rating)
        if va is None:
            continue
        m = s.get(Movie, sc.movie_id)
        if m is None or not teaches(m, learning):
            continue
        t = best_truth(truth_candidates(s, m, cfg))
        if t is None:
            continue
        comps, pens = rating_inputs(rating)
        lang = language_name(
            (m.tmdb or {}).get("original_language") or next(iter(m.languages or []), None)
        )
        out.append(
            Sample(
                m.id,
                m.title or f"movie {m.id}",
                float(va),
                feature_vector(comps, pens),
                float(t["value"]),
                t["source"],
                rates.get(lang).mean,
            )
        )
    return out


def _loo(samples: Sequence[Sample], cfg: OutlookTaxonomy, kind: str) -> list[float]:
    n = len(samples)
    x = np.array([p.va for p in samples])
    r = np.array([p.rating - p.prior for p in samples])
    X = np.array([p.feats for p in samples])
    errs = []
    for i in range(n):
        keep = np.arange(n) != i
        if kind == "base_rate":
            pred = 0.0
        elif kind == "provisional":
            pred = provisional_residual(x[i], cfg, center_of(x[keep].tolist(), cfg))
        elif kind == "affine":
            c = center_of(x[keep].tolist(), cfg)
            a, b = fit_affine(x[keep], r[keep], cfg, c)
            pred = a + b * (x[i] - c)
        else:
            mdl = fit_components(X[keep], r[keep], cfg)
            pred = float(predict_components(mdl, X[i : i + 1])[0])
        errs.append(abs(float(r[i]) - pred))
    return errs


def calibrate(s: Session, note: str | None = None) -> ModelVersion:
    """Fit and store a proposed `audience_rating` version (or an `insufficient` one saying how
    many rated films are still needed). Activating is a separate step."""
    cfg = load_outlook()
    rates = BaseRates(s, cfg)
    samples = gather(s, cfg, rates)
    n = len(samples)
    cal = cfg.calibration
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    report: dict[str, Any] = {
        "n": n,
        "needed": cal.min_films,
        "needed_components": cal.min_films_components,
        "outlook_version": cfg.version,
        "films": [
            {
                "movie_id": p.movie_id,
                "title": p.title,
                "va": p.va,
                "rating": p.rating,
                "source": p.source,
                "base_rate": _r(p.prior),
            }
            for p in samples
        ],
    }
    if n < cal.min_films:
        report["status"] = "insufficient"
        report["why"] = (
            f"{n} film(s) have both a virtual-audience rating and a real rating; "
            f"calibration needs {cal.min_films}"
        )
        mv = ModelVersion(
            kind=KIND,
            version=f"{KIND}-{stamp}",
            status="insufficient",
            weights={"model": "provisional"},
            baseline={},
            report=report,
            n_samples=n,
            note=note,
        )
        s.add(mv)
        s.flush()
        return mv
    kinds = ["base_rate", "provisional", "affine"] + (
        ["components"] if n >= cal.min_films_components else []
    )
    loo = {k: float(np.mean(_loo(samples, cfg, k))) for k in kinds}
    ref = min(loo["base_rate"], loo["provisional"])
    best = min(kinds, key=lambda k: loo[k])
    x = np.array([p.va for p in samples])
    r = np.array([p.rating - p.prior for p in samples])
    if best == "affine":
        center = center_of(x.tolist(), cfg)
        a, b = fit_affine(x, r, cfg, center)
        weights: dict[str, Any] = {
            "model": "affine",
            "a": a,
            "b": b,
            "center": center,
        }
    elif best == "components":
        weights = {
            "model": "components",
            "features": [*COMPONENTS, *PENALTIES],
            **fit_components(np.array([p.feats for p in samples]), r, cfg),
        }
    else:
        weights = {"model": best}
    improves = best in ("affine", "components") and loo[best] <= ref - cal.accept_gain
    weights["loo_mae"] = loo[best]
    report |= {
        "status": "improves" if improves else "no_gain",
        "loo_mae": {k: round(v, 3) for k, v in loo.items()},
        "chosen": best,
        "why": (
            f"{best} leave-one-out MAE {loo[best]:.2f} vs base rate {loo['base_rate']:.2f} and "
            f"provisional {loo['provisional']:.2f} on {n} films"
        ),
    }
    mv = ModelVersion(
        kind=KIND,
        version=f"{KIND}-{stamp}",
        status="proposed",
        weights=weights,
        baseline={"model": "provisional", **cfg.provisional.model_dump()},
        report=report,
        n_samples=n,
        note=note,
    )
    s.add(mv)
    s.flush()
    return mv


def activate(s: Session, version_id: int) -> ModelVersion:
    mv = s.get(ModelVersion, version_id)
    if mv is None or mv.kind != KIND:
        raise ValueError(f"no {KIND} model version {version_id}")
    if mv.status == "insufficient":
        raise ValueError(f"version {version_id} has too few films to activate")
    for old in s.scalars(
        select(ModelVersion).where(ModelVersion.kind == KIND, ModelVersion.status == "active")
    ):
        old.status = "retired"
    mv.status = "active"
    mv.activated_at = datetime.now().astimezone()
    s.flush()
    return mv


def rollback(s: Session) -> None:
    for old in s.scalars(
        select(ModelVersion).where(ModelVersion.kind == KIND, ModelVersion.status == "active")
    ):
        old.status = "retired"
    s.flush()


def active_model(s: Session) -> ModelVersion | None:
    return s.scalars(
        select(ModelVersion)
        .where(ModelVersion.kind == KIND, ModelVersion.status == "active")
        .order_by(ModelVersion.id.desc())
    ).first()


def calibration_status(s: Session) -> dict[str, Any]:
    cfg = load_outlook()
    act = active_model(s)
    rows = list(
        s.scalars(
            select(ModelVersion).where(ModelVersion.kind == KIND).order_by(ModelVersion.id.desc())
        )
    )[:10]
    n_rated = len(gather(s, cfg, BaseRates(None, cfg)))
    return {
        "active": None if act is None else _version(act),
        "versions": [_version(v) for v in rows],
        "rated_films": n_rated,
        "needed": cfg.calibration.min_films,
        "needed_components": cfg.calibration.min_films_components,
    }


def _version(v: ModelVersion) -> dict[str, Any]:
    return {
        "id": v.id,
        "version": v.version,
        "status": v.status,
        "n_samples": v.n_samples,
        "model": (v.weights or {}).get("model"),
        "report": v.report,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }


# --------------------------------------------------------------------------------------------
# The estimate
# --------------------------------------------------------------------------------------------
def estimate(
    va: float,
    feats: list[float],
    prior: Prior,
    model: ModelVersion | None,
    cfg: OutlookTaxonomy,
    center: tuple[float, int] | None = None,
) -> dict[str, Any]:
    mid, others = center or (cfg.provisional.va_center, 0)
    w = None if model is None else dict(model.weights or {})
    res = residual(w, va, feats, cfg, mid)
    value = float(min(10.0, max(1.0, prior.mean + res)))
    k = cfg.calibration.interval_k
    if w is None or w.get("model") == "provisional":
        status = "provisional"
        half = k * prior.mae
        why = (
            f"base rate {prior.mean:.1f} ({prior.basis}) "
            f"{'+' if res >= 0 else '-'} {abs(res):.2f} for a virtual-audience rating of {va:.1f} "
            f"({cfg.provisional.slope:g} per point around {mid:.1f}, what an average film scores "
            + (
                f"with our virtual audience going by {others} other watched "
                f"film{'' if others == 1 else 's'}). "
                if others
                else "by our assumption). "
            )
            + "Not calibrated yet: no film with a real rating has tested this mapping, so the "
            "range is as wide as the base rate's own spread."
        )
    else:
        status = "calibrated"
        half = k * float(w.get("loo_mae") or prior.mae)
        why = (
            f"base rate {prior.mean:.1f} {'+' if res >= 0 else '-'} {abs(res):.2f} from the active "
            f"calibration {model.version if model else ''} ({w['model']}, "
            f"{model.n_samples if model else 0} films, "
            f"leave-one-out MAE {float(w.get('loo_mae') or 0):.2f})"
        )
    return {
        "value": round(value, 1),
        "low": round(max(1.0, value - half), 1),
        "high": round(min(10.0, value + half), 1),
        "status": status,
        "model_version": None if model is None else model.version,
        "va_rating": round(va, 1),
        "residual": _r(res, 3),
        "base_rate": prior.as_dict(),
        "percentile": prior.percentile(value),
        "why": why,
    }


# --------------------------------------------------------------------------------------------
# Scenes (evidence for fixes)
# --------------------------------------------------------------------------------------------
@dataclass
class SceneRef:
    idx: int
    start: float
    end: float
    label: str
    engagement: float | None
    craft: dict[str, float]
    types: list[tuple[str, float]]
    summary: str | None

    @property
    def dur(self) -> float:
        return self.end - self.start

    def moment(self, label: str | None = None) -> dict[str, Any]:
        return {"t": round(self.start, 2), "label": label or self.label, "scene": self.idx}

    def ref(self) -> str:
        return f"S{self.idx + 1} {tc(self.start)} ({self.label.lower()})"


def scene_type_labels() -> dict[str, str]:
    import yaml

    from amm.taxonomy.outlook import SCENE_TYPES_FILE

    st = yaml.safe_load(SCENE_TYPES_FILE.read_text())
    return {t["id"]: t["label"] for t in st["scene_types"]}


def load_scenes(s: Session, movie_id: int) -> list[SceneRef]:
    labels = scene_type_labels()
    out = []
    for sc in s.scalars(select(Scene).where(Scene.movie_id == movie_id).order_by(Scene.idx)):
        types = sorted(
            (
                (str(t.get("type")), float(t.get("confidence") or 0))
                for t in (sc.scene_types or [])
                if isinstance(t, dict) and t.get("type")
            ),
            key=lambda x: -x[1],
        )
        craft = {
            k: float(v["value"])
            for k, v in ((sc.scores or {}).get("craft") or {}).items()
            if isinstance(v, dict) and isinstance(v.get("value"), (int, float))
        }
        out.append(
            SceneRef(
                idx=sc.idx,
                start=float(sc.start_s),
                end=float(sc.end_s),
                label=labels.get(types[0][0], types[0][0]) if types else f"Scene {sc.idx + 1}",
                engagement=(sc.engagement or {}).get("mean"),
                craft=craft,
                types=types,
                summary=sc.summary,
            )
        )
    return out


def _weakest(
    scenes: Sequence[SceneRef], key: Any, n: int, window: tuple[float, float] | None = None
) -> list[SceneRef]:
    pool = [
        sc
        for sc in scenes
        if sc.dur >= 45
        and key(sc) is not None
        and (window is None or (sc.start >= window[0] and sc.start < window[1]))
    ]
    return sorted(pool, key=key)[:n]


# --------------------------------------------------------------------------------------------
# Improvements, strengths, expectations
# --------------------------------------------------------------------------------------------
def _fmt(template: str, **kw: Any) -> str:
    class _D(dict):  # type: ignore[type-arg]
        def __missing__(self, k: str) -> str:
            return "{" + k + "}"

    return template.format_map(_D(**kw))


def improvements(
    scorecard: dict[str, Any],
    scenes: Sequence[SceneRef],
    to_rating: Any,
    cfg: OutlookTaxonomy,
) -> list[dict[str, Any]]:
    """Ranked fixes. `to_rating(comps, pens)` maps a (counterfactual) rating input to the
    IMDb-style estimate, so impacts are in the same units as the headline number."""
    ic = cfg.improvements
    rating = scorecard.get("rating") or {}
    metrics = scorecard.get("metrics") or {}
    comps, pens = rating_inputs(rating)
    now_va = va_value(comps, pens)
    if now_va is None:
        return []
    now = to_rating(comps, pens)
    by_idx = {sc.idx: sc for sc in scenes}
    out: list[dict[str, Any]] = []

    def add(item: dict[str, Any], c2: dict[str, float | None], p2: dict[str, float]) -> None:
        va2 = va_value(c2, p2)
        if va2 is None:
            return
        d_va = va2 - now_va
        if d_va < ic.min_impact:
            return
        item["impact_va"] = round(d_va, 2)
        item["impact_rating"] = round(to_rating(c2, p2) - now, 2)
        out.append(item)

    for cid in COMPONENTS:
        v = comps.get(cid)
        rule = ic.components.get(cid)
        if v is None or rule is None or v >= ic.works_at.get(cid, ic.target):
            continue
        refs: list[SceneRef] = []
        detail = ""
        moments: list[dict[str, Any]] = []
        mname = METRIC_OF.get(cid)
        mblock = metrics.get(mname, {}) if mname else {}
        if cid == "engagement":
            refs = _weakest(scenes, lambda sc: sc.engagement, ic.weakest_scenes)
        elif cid == "first_act":
            w = (mblock.get("inputs") or {}).get("window_s") or [0, 1200]
            refs = _weakest(scenes, lambda sc: sc.engagement, ic.weakest_scenes, (w[0], w[1]))
            detail = mblock.get("rationale") or ""
        elif cid in ("interval", "climax"):
            detail = mblock.get("rationale") or ""
            moments = list(mblock.get("moments") or [])[:4]
        elif cid == "craft":
            parts = (metrics.get("craft") or {}).get("parts") or {}
            vals: dict[str, float] = {
                k: float(p["value"])
                for k, p in parts.items()
                if isinstance(p, dict) and isinstance(p.get("value"), (int, float))
            }
            if vals:
                part = min(vals, key=lambda k: vals[k])
                detail = f"{part.replace('_', ' ')} ({vals[part]:.0f}/100)"
                refs = _weakest(scenes, lambda sc, p=part: sc.craft.get(p), ic.weakest_scenes)
        elif cid == "songs":
            smap = (metrics.get("songs") or {}).get("map") or []
            scored = [x for x in smap if isinstance(x.get("overall"), (int, float))]
            if scored:
                w0 = min(scored, key=lambda x: x["overall"])
                name = w0.get("title") or f"song {int(w0.get('idx', 0)) + 1}"
                detail = f"{name} at {tc(w0.get('start_s') or 0)} ({w0['overall']:.0f}/100)"
                moments = [{"t": w0.get("start_s") or 0, "label": name, "scene": w0.get("scene")}]
        elif cid == "variety":
            fam = (mblock.get("inputs") or {}).get("families") or {}
            low = [k for k, x in sorted(fam.items(), key=lambda kv: kv[1]) if x < 0.03][:3]
            detail = (
                f"The audience rarely feels {', '.join(low)}: "
                "a scene that earns one of them widens the range."
                if low
                else "The mix is narrow: give the dominant emotion a counterweight."
            )
        elif cid == "repeat":
            parts = ((mblock.get("inputs") or {}).get("parts")) or {}
            if parts:
                k0 = min(parts, key=lambda k: parts[k])
                detail = f"{k0.replace('_', ' ')} ({parts[k0]:.0f}/100)"
        elif mname and mname.startswith("judged_"):
            crit = (mblock.get("inputs") or {}).get("criteria") or []
            if crit:
                c0 = min(crit, key=lambda c: c["score"])
                detail = f"{c0['label'].lower()} ({c0['score']:g}/10). {c0['why']}"
                moments = [by_idx[n - 1].moment() for n in c0["scenes"] if n - 1 in by_idx]
        moments = moments or [sc.moment() for sc in refs]
        item = {
            "id": cid,
            "kind": "component",
            "title": rule.title,
            "area": LABELS[cid],
            "current": round(v, 1),
            "target": ic.target,
            "suggestion": _fmt(
                rule.suggestion,
                value=f"{v:.0f}",
                target=f"{ic.target:.0f}",
                detail=detail or "see the scorecard",
                scenes=", ".join(sc.ref() for sc in refs) or "the scenes marked below",
            ),
            "moments": moments,
            "evidence": mblock.get("rationale") if mblock else None,
        }
        add(item, {**comps, cid: ic.target}, pens)

    for pid in PENALTIES:
        pv = pens.get(pid, 0.0)
        rule = ic.penalties.get(pid)
        if not pv or rule is None:
            continue
        kw: dict[str, Any] = {}
        moments = []
        if pid == "drag_share":
            ids = list(rating.get("drag_scenes") or [])
            refs = [by_idx[i] for i in ids if i in by_idx]
            kw = {
                "n": len(ids),
                "minutes": f"{sum(sc.dur for sc in refs) / 60:.0f}",
                "scenes": ", ".join(sc.ref() for sc in refs[:8])
                + (f" and {len(refs) - 8} more" if len(refs) > 8 else ""),
            }
            moments = [sc.moment(f"drag: {sc.label}") for sc in refs]
        elif pid == "sagging_middle":
            mb = metrics.get("sagging_middle") or {}
            sags = (mb.get("inputs") or {}).get("sags") or []
            if sags:
                a, b = max(sags, key=lambda ab: ab[1] - ab[0])
                kw = {"span": f"{tc(a)}-{tc(b)}", "minutes": f"{(b - a) / 60:.1f}"}
                moments = [sc.moment() for sc in scenes if sc.end > a and sc.start < b][:6]
        elif pid == "second_half_drop":
            mb = metrics.get("second_half_drop") or {}
            kw = {"detail": mb.get("rationale") or ""}
            moments = list(mb.get("moments") or [])
            kw["scenes"] = ", ".join(tc(x["t"]) for x in moments) or "the second half"
        item = {
            "id": pid,
            "kind": "penalty",
            "title": rule.title,
            "area": "Pacing",
            "current": pv,
            "target": 0.0,
            "suggestion": _fmt(rule.suggestion, **kw),
            "moments": moments,
            "evidence": (metrics.get(pid) or {}).get("rationale"),
        }
        add(item, comps, {**pens, pid: 0.0})

    out.sort(key=lambda x: -x["impact_va"])
    for i, x in enumerate(out[: ic.max_items]):
        x["rank"] = i + 1
    return out[: ic.max_items]


def _shift(lessons: Mapping[str, Mapping[str, Any]] | None, key: str) -> float:
    return float(((lessons or {}).get(key) or {}).get("shift") or 0.0)


def _lesson(lessons: Mapping[str, Mapping[str, Any]] | None, key: str) -> dict[str, Any]:
    got = (lessons or {}).get(key)
    return {"lesson": got["why"]} if got else {}


def apply_lessons(
    items: list[dict[str, Any]], lessons: Mapping[str, Mapping[str, Any]], good_at: float
) -> list[dict[str, Any]]:
    """Fixes with their gain scaled by what audience summaries of other films taught about the
    score, ranked again. A fix goes only when the score, read that way, is a strength."""
    cfg = load_learning()
    items = [x for x in items if x["current"] + _shift(lessons, x["id"]) < good_at]
    for x in items:
        if x["kind"] != "component" or x["id"] not in lessons:
            continue
        k = fix_factor(x["current"], x["target"], _shift(lessons, x["id"]), cfg)
        x["impact_va"] = round(x["impact_va"] * k, 2)
        x["impact_rating"] = round(x["impact_rating"] * k, 2)
        x |= _lesson(lessons, x["id"])
    items.sort(key=lambda x: -x["impact_va"])
    for i, x in enumerate(items):
        x["rank"] = i + 1
    return items


def strengths(
    scorecard: dict[str, Any],
    cfg: OutlookTaxonomy,
    lessons: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """What worked very well. `lessons` (learned.shifts) move where a score counts as good."""
    st = cfg.strengths
    rating = scorecard.get("rating") or {}
    metrics = scorecard.get("metrics") or {}
    comps, _ = rating_inputs(rating)
    out = []
    for cid, v in sorted(comps.items(), key=lambda kv: -(kv[1] or 0)):
        if v is None or v + _shift(lessons, cid) < st.good_at:
            continue
        mb = metrics.get(METRIC_OF.get(cid, ""), {}) if cid in METRIC_OF else {}
        if cid == "craft":
            parts = (metrics.get("craft") or {}).get("parts") or {}
            good = sorted(
                (
                    (str(k), float(p["value"]))
                    for k, p in parts.items()
                    if isinstance(p, dict) and isinstance(p.get("value"), (int, float))
                ),
                key=lambda kv: -kv[1],
            )
            why = ", ".join(f"{k.replace('_', ' ')} {x:.0f}" for k, x in good[:3])
        else:
            why = mb.get("rationale") or ""
        out.append(
            {
                "id": cid,
                "title": LABELS[cid],
                "value": round(v, 1),
                "why": why,
                "moments": list(mb.get("moments") or [])[:4],
                "source": "metric",
                **_lesson(lessons, cid),
            }
        )
    for k, title in ELEMENTS.items():
        mb = metrics.get(f"judged_{k}") or {}
        x = mb.get("value")
        if isinstance(x, (int, float)) and x + _shift(lessons, k) >= st.good_at:
            out.append(
                {
                    "id": k,
                    "title": title,
                    "value": round(float(x), 1),
                    "why": mb.get("rationale") or "",
                    "moments": list(mb.get("moments") or [])[:4],
                    "source": "metric",
                    **_lesson(lessons, k),
                }
            )
    # Strong craft parts are strengths in their own right even when craft overall is not.
    parts = (metrics.get("craft") or {}).get("parts") or {}
    for k, p in parts.items():
        x = p.get("value") if isinstance(p, dict) else None
        if (
            isinstance(x, (int, float))
            and x + _shift(lessons, f"craft.{k}") >= st.good_at + 10
            and (comps.get("craft") or 0) < st.good_at
        ):
            out.append(
                {
                    "id": f"craft.{k}",
                    "title": f"Craft: {k.replace('_', ' ')}",
                    "value": round(float(x), 1),
                    "why": p.get("rationale") or "",
                    "moments": list(p.get("moments") or [])[:3],
                    "source": "metric",
                    **_lesson(lessons, f"craft.{k}"),
                }
            )
    peaks = ((scorecard.get("arc") or {}).get("peaks") or [])[: st.peaks]
    for pk in peaks:
        out.append(
            {
                "id": f"peak.{pk.get('scene')}",
                "title": f"Peak at {tc(pk.get('t') or 0)}: {pk.get('label') or 'scene'}",
                "value": pk.get("value"),
                "why": (pk.get("summary") or pk.get("why") or "")[:240],
                "moments": [{"t": pk.get("t"), "label": pk.get("label"), "scene": pk.get("scene")}],
                "source": "metric",
            }
        )
    return out[: st.max_items]


def _path(d: dict[str, Any], dotted: str) -> Any:
    cur: Any = d
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    if isinstance(cur, dict):
        cur = cur.get("value")
    return cur


def expectations(
    scorecard: dict[str, Any],
    scenes: Sequence[SceneRef],
    genre: dict[str, Any] | None,
    cfg: OutlookTaxonomy,
    story: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ex = cfg.expectations
    primary = (genre or {}).get("primary")
    secondary = list((genre or {}).get("secondary") or [])
    order = ["all"] + ([primary] if primary else []) + secondary
    seen: set[tuple[str, str]] = set()
    items = []
    metrics = scorecard.get("metrics") or {}
    story = story or {}
    segs = [x for x in story.get("key_segments") or [] if isinstance(x, dict)]
    roles = [x for x in story.get("roles") or [] if isinstance(x, dict)]
    by_idx = {sc.idx: sc for sc in scenes}

    def check(kind: str, cid: str) -> tuple[float | None, list[dict[str, Any]], str]:
        if kind == "type":
            hits = [
                sc for sc in scenes if any(t == cid and c >= ex.min_confidence for t, c in sc.types)
            ]
            return float(len(hits)), [sc.moment() for sc in hits[:3]], "scenes"
        if kind == "segment":
            hit = [x for x in segs if x.get("kind") == cid]
            mom = [
                by_idx[x["start_scene"]].moment()
                for x in hit
                if isinstance(x.get("start_scene"), int) and x["start_scene"] in by_idx
            ]
            return float(len(hit)), mom[:3], "key segments"
        if kind == "role":
            hit = [x for x in roles if x.get("role") == cid]
            return float(len(hit)), [], ", ".join(str(x.get("name")) for x in hit) or "roles"
        v = _path(metrics, cid)
        return (float(v) if isinstance(v, (int, float)) else None), [], ""

    for g in order:
        for e in ex.genres.get(g, ()):
            if (e.kind, e.id) in seen:
                continue
            seen.add((e.kind, e.id))
            found, moments, unit = check(e.kind, e.id)
            present = found is not None and found >= e.min
            via = None
            for a in e.alt:
                if present:
                    break
                f2, m2, u2 = check(a.kind, a.id)
                if f2 is not None and f2 >= a.min:
                    present, via, moments = True, f"{a.kind} {a.id}: {u2}", m2 or moments
            items.append(
                {
                    "genre": g,
                    "kind": e.kind,
                    "id": e.id,
                    "label": e.label,
                    "why": e.why,
                    "need": e.min,
                    "found": found,
                    "unit": unit,
                    "via": via,
                    "present": present,
                    "moments": moments,
                }
            )
    return {
        "genre": {"primary": primary, "secondary": secondary, "why": (genre or {}).get("why")},
        "items": items,
        "missing": [i for i in items if not i["present"]],
    }


# --------------------------------------------------------------------------------------------
# The outlook of one film
# --------------------------------------------------------------------------------------------
def latest_scorecard(s: Session, movie_id: int) -> MovieScorecard | None:
    return s.scalars(
        select(MovieScorecard)
        .where(MovieScorecard.movie_id == movie_id)
        .order_by(MovieScorecard.id.desc())
    ).first()


def outlook(s: Session, movie_id: int) -> dict[str, Any]:
    cfg = load_outlook()
    m = s.get(Movie, movie_id)
    if m is None:
        raise LookupError(movie_id)
    sc = latest_scorecard(s, movie_id)
    card = (sc.metrics if sc else None) or {}
    rating = card.get("rating") or {}
    va = exact_verdict(rating)
    lang = language_name(
        (m.tmdb or {}).get("original_language") or next(iter(m.languages or []), None)
    )
    rates = BaseRates(s, cfg)
    prior = rates.get(lang)
    model = active_model(s)
    cands = truth_candidates(s, m, cfg)
    truth = best_truth(cands)
    n_rated = len(gather(s, cfg, rates))
    cal = cfg.calibration
    readiness = {
        "rated_films": n_rated,
        "needed": cal.min_films,
        "needed_components": cal.min_films_components,
        "still_needed": max(0, cal.min_films - n_rated),
        "calibration": None if model is None else _version(model),
        "this_film_has_truth": truth is not None,
    }
    base = {
        "movie_id": movie_id,
        "outlook_version": cfg.version,
        "truth": {"best": truth, "candidates": cands},
        "readiness": readiness,
        "critic": {
            "what_worked": card.get("what_worked") or [],
            "what_didnt": card.get("what_didnt") or [],
        },
    }
    if va is None:
        return base | {
            "estimate": None,
            "why": rating.get("rationale")
            or "the scorecard has not run for this film (movie_scorecard stage)",
            "strengths": [],
            "improvements": [],
            "expectations": None,
        }
    comps, pens = rating_inputs(rating)
    w = None if model is None else dict(model.weights or {})
    center = va_center(s, movie_id, cfg)

    def to_rating(c2: dict[str, float | None], p2: dict[str, float]) -> float:
        va2 = va_value(c2, p2) or 0.0
        r = residual(w, va2, feature_vector(c2, p2), cfg, center[0])
        return float(min(10.0, max(1.0, prior.mean + r)))

    est = estimate(float(va), feature_vector(comps, pens), prior, model, cfg, center)
    if truth is not None:
        est["vs_truth"] = round(est["value"] - float(truth["value"]), 2)
    scenes = load_scenes(s, movie_id)
    own = wh.find(s, m)
    ic = cfg.improvements
    lessons = shifts_for(s, movie_id, own.slug if own else None, ic.target, ic.works_at)
    imps = apply_lessons(improvements(card, scenes, to_rating, cfg), lessons, cfg.strengths.good_at)
    total = sum(x["impact_rating"] for x in imps)
    ceiling = to_rating(
        {k: (max(v, cfg.improvements.target) if v is not None else None) for k, v in comps.items()},
        dict.fromkeys(pens, 0.0),
    )
    return base | {
        "estimate": est,
        "va": {
            "value": rating.get("value"),
            "exact": va,
            "verdict": rating.get("verdict"),
            "rationale": rating.get("rationale"),
            "components": rating.get("components"),
            "penalties": rating.get("penalties"),
        },
        "strengths": strengths(card, cfg, lessons),
        "improvements": imps,
        "potential": {
            "value": round(ceiling, 1),
            "gain": round(ceiling - est["value"], 2),
            "sum_of_fixes": round(total, 2),
            "why": (
                f"every component at ≥ {cfg.improvements.target:.0f} and no pacing penalties; "
                "fixes overlap, so the gains do not simply add up"
            ),
        },
        "expectations": expectations(
            card, scenes, (m.story or {}).get("synthesis", {}).get("genre"), cfg, m.story
        ),
    }


# --------------------------------------------------------------------------------------------
# Films to run next
# --------------------------------------------------------------------------------------------
def candidates(
    s: Session, language: str | None, per_band: int = 3, bands: Sequence[float] = (5.5, 6.5, 7.5)
) -> list[dict[str, Any]]:
    """Well-voted released films in AuraPredictor's data, the most recent `per_band` from each
    rating band: a calibration set that spans weak to strong films."""
    cfg = load_outlook()
    if not tables_available(s):
        return []
    rows = list(
        s.execute(
            CANDIDATES_SQL,
            {"min_range": cfg.prior.min_rating_range, "language": (language or "").lower()},
        )
    )
    edges = [-math.inf, *bands, math.inf]
    out = []
    for lo, hi in itertools.pairwise(edges):
        pick = [r for r in rows if lo < float(r.rating_10) <= hi][:per_band]
        for r in pick:
            out.append(
                {
                    "band": f"<= {hi}"
                    if lo == -math.inf
                    else (f"> {lo}" if hi == math.inf else f"{lo}-{hi}"),
                    "movie_name": r.movie_name,
                    "release_date": str(r.release_date)[:10],
                    "language": r.language,
                    "rating_10": float(r.rating_10),
                    "rating_range": int(r.rating_range or 0),
                    "box_office": r.hit_flop_avg,
                }
            )
    return out
