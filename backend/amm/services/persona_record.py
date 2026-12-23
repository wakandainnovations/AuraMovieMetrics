"""The track record (P26): how close the frozen predictions came. Read-only maths over
`persona_predictions` and `persona_prediction_scores`; services/persona_forward.py writes them.

- One film counts once per persona: the last prediction made before its release.
- `watched` films were analysed before release; the others were predicted from announced facts only
  and say how good the persona is, not how well the software judges a film. Always shown apart.
- The naive baseline is the audience's average Whistle on the day of the prediction. `gain` = its
  mean miss minus ours, on the same films: above 0 the persona adds something.
- A sub-audience has no Whistle of its own, so its rating is compared with the film's.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from amm.db.models import PersonaPrediction, PersonaPredictionScore
from amm.services.persona_traits import _r
from amm.taxonomy.forward import ForwardTaxonomy


@dataclass
class Entry:
    """A film's last prediction, and its Whistle once known."""

    id: int
    film_key: str
    title: str
    language: str
    release: date
    predicted_at: str
    persona_version: str
    model_version: str | None
    movie_id: int | None
    watched: bool
    rating: float
    low: float
    high: float
    baseline: float | None
    segments: list[dict[str, Any]] = field(default_factory=list)
    terms: list[dict[str, Any]] = field(default_factory=list)
    earlier: int = 0  # predictions this one replaced
    slug: str | None = None
    actual: float | None = None
    first_actual: float | None = None
    inputs: dict[str, Any] = field(default_factory=dict)

    @property
    def error(self) -> float:
        assert self.actual is not None
        return self.rating - self.actual

    @property
    def month(self) -> str:
        return f"{self.release:%Y-%m}"


def load_entries(s: Session, persona_id: str, *, inputs: bool = False) -> list[Entry]:
    """One entry per film, by release. Among scored predictions the last one counts, even when a
    later one turned out to be made after the release."""
    P, S = PersonaPrediction, PersonaPredictionScore
    q = select(P, S).outerjoin(S, S.prediction_id == P.id).where(P.persona_id == persona_id)
    if not inputs:
        q = q.options(defer(P.inputs))
    groups: dict[str, list[tuple[PersonaPrediction, PersonaPredictionScore | None]]] = {}
    slug_key: dict[str, str] = {}
    for row in s.execute(q.order_by(P.predicted_at, P.id)):
        p: PersonaPrediction = row[0]
        sc: PersonaPredictionScore | None = row[1]
        k = p.film_key
        if sc is not None:  # its key may have changed when TMDB got to know it
            k = slug_key.setdefault(sc.slug, k)
        groups.setdefault(k, []).append((p, sc))
    out = []
    for rows in groups.values():
        p, sc = ([r for r in rows if r[1] is not None] or rows)[-1]
        out.append(
            Entry(
                id=p.id,
                film_key=p.film_key,
                title=p.title,
                language=p.language,
                release=sc.release_date if sc else p.release_date,
                predicted_at=p.predicted_at.isoformat(),
                persona_version=p.persona_version,
                model_version=p.model_version,
                movie_id=p.movie_id,
                watched=p.watched,
                rating=p.rating,
                low=p.low,
                high=p.high,
                baseline=p.baseline,
                segments=p.segments,
                terms=p.terms,
                earlier=len(rows) - 1,
                slug=sc.slug if sc else None,
                actual=sc.actual if sc else None,
                first_actual=sc.first_actual if sc else None,
                inputs=p.inputs if inputs else {},
            )
        )
    out.sort(key=lambda e: (e.release, e.title))
    return out


# --------------------------------------------------------------------------------------------
# The numbers
# --------------------------------------------------------------------------------------------
def _mean(v: Sequence[float]) -> float | None:
    return sum(v) / len(v) if v else None


def stats(entries: Sequence[Entry]) -> dict[str, Any]:
    """Scored films only: mean miss, share inside the interval, and the baseline on the films that
    have one (`gain` compares like with like)."""
    es = [e for e in entries if e.actual is not None]
    based = [e for e in es if e.baseline is not None]
    base = _mean([abs(float(e.baseline or 0) - float(e.actual or 0)) for e in based])
    same = _mean([abs(e.error) for e in based])
    inside = [1.0 if e.low <= float(e.actual or 0) <= e.high else 0.0 for e in es]
    return {
        "n": len(es),
        "mae": _r(_mean([abs(e.error) for e in es])),
        "bias": _r(_mean([e.error for e in es])),
        "coverage": _r(_mean(inside)),
        "baseline_mae": _r(base),
        "gain": None if base is None or same is None else _r(base - same),
    }


def segment_stats(entries: Sequence[Entry]) -> list[dict[str, Any]]:
    """The same for each sub-audience, its rating with the persona's interval width."""
    by: dict[str, list[Entry]] = {}
    label: dict[str, str] = {}
    for e in entries:
        for g in e.segments:
            half = max(e.high - e.rating, e.rating - e.low)
            v = float(g["rating"])
            label[g["id"]] = g["label"]
            by.setdefault(g["id"], []).append(
                Entry(**{**e.__dict__, "rating": v, "low": v - half, "high": v + half})
            )
    return [{"id": k, "label": label[k], **stats(v)} for k, v in by.items()]


def _months(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while (cur := f"{y:04d}-{m:02d}") <= last:
        out.append(cur)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def monthly(entries: Sequence[Entry], cfg: ForwardTaxonomy) -> list[dict[str, Any]]:
    """Every month from the first to the last scored release, with the rolling window that ends in
    it."""
    es = [e for e in entries if e.actual is not None]
    if not es:
        return []
    months = _months(min(e.month for e in es), max(e.month for e in es))
    out = []
    for i, m in enumerate(months):
        win = set(months[max(0, i - cfg.rolling_months + 1) : i + 1])
        out.append(
            {
                "month": m,
                **stats([e for e in es if e.month == m]),
                "rolling": stats([e for e in es if e.month in win]),
            }
        )
    return out


def alerts(entries: Sequence[Entry], cfg: ForwardTaxonomy, day: date) -> list[dict[str, str]]:
    """What says the persona is getting worse. Silent while a window has too few films."""
    rows, d = monthly(entries, cfg), cfg.drift
    out = []
    if rows:
        now = rows[-1]["rolling"]
        if now["n"] >= d.min_films and now["gain"] is not None and now["gain"] < 0:
            out.append(
                {
                    "kind": "below_baseline",
                    "text": f"The audience's average Whistle is a better guess than this persona: "
                    f"it misses by {now['baseline_mae']:.2f}, the persona by {now['mae']:.2f} "
                    f"({now['n']} films over {cfg.rolling_months} months).",
                }
            )
    # a month still running gains films daily: only finished ones show a trend
    done = [r for r in rows if r["month"] < f"{day:%Y-%m}"][-(d.months + 1) :]
    if len(done) == d.months + 1 and all(r["rolling"]["n"] >= d.min_films for r in done):
        v = [float(r["rolling"]["mae"]) for r in done]
        if all(b - a >= d.min_rise - 1e-9 for a, b in pairwise(v)):
            out.append(
                {
                    "kind": "drift",
                    "text": f"The average miss got worse {d.months} months in a row: "
                    + " → ".join(f"{x:.2f}" for x in v)
                    + f" by {done[-1]['month']}.",
                }
            )
    return out


def drivers(e: Entry, top: int = 3) -> list[dict[str, Any]]:
    """The terms behind a prediction: for a miss, those that pushed it the wrong way."""
    ts = [t for t in e.terms if abs(t["points"] or 0.0) >= 0.01]
    if e.actual is not None and not e.low <= e.actual <= e.high:
        ts = [t for t in ts if (t["points"] > 0) == (e.error > 0)]
    ts.sort(key=lambda t: -abs(t["points"]))
    return [
        {
            "id": t["id"],
            "label": t["label"],
            "points": t["points"],
            "top": t["parts"][0]["label"] if t["parts"] else None,
        }
        for t in ts[:top]
    ]


# --------------------------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------------------------
def entry_view(e: Entry, day: date) -> dict[str, Any]:
    status = "scored" if e.actual is not None else "waiting" if e.release <= day else "pending"
    return {
        "id": e.id,
        "title": e.title,
        "language": e.language,
        "release_date": e.release.isoformat(),
        "status": status,
        "watched": e.watched,
        "movie_id": e.movie_id,
        "predicted": e.rating,
        "low": e.low,
        "high": e.high,
        "baseline": _r(e.baseline, 2),
        "actual": e.actual,
        "first_actual": e.first_actual,
        "error": None if e.actual is None else _r(e.error, 2),
        "covered": None if e.actual is None else e.low <= e.actual <= e.high,
        "predicted_at": e.predicted_at,
        "persona_version": e.persona_version,
        "model_version": e.model_version,
        "earlier_predictions": e.earlier,
        "segments": e.segments,
        "terms": e.terms,
        "drivers": drivers(e),
    }


def accuracy(entries: Sequence[Entry], cfg: ForwardTaxonomy) -> dict[str, Any]:
    """The line on the Outlook tab, over the films forward.yaml `outlook_basis` counts."""
    only = cfg.outlook_basis == "watched"
    st = stats([e for e in entries if e.watched or not only])
    ok = st["n"] >= cfg.min_films
    kind = "watched forward films" if only else "forward films"
    return {
        "basis": cfg.outlook_basis,
        "status": "ok" if ok else "not_enough",
        "n": st["n"],
        "needed": cfg.min_films,
        "mae": st["mae"] if ok else None,
        "text": f"Persona accuracy: ±{st['mae']:.1f} over {st['n']} {kind}"
        if ok
        else f"Not enough forward films yet: {st['n']} of {cfg.min_films} {kind} scored",
    }


def record(s: Session, persona_id: str, cfg: ForwardTaxonomy, day: date) -> dict[str, Any]:
    """GET /personas/{id}/track-record."""
    es = load_entries(s, persona_id)
    scored = sorted((e for e in es if e.actual is not None), key=lambda e: abs(e.error))
    ahead = [e for e in es if e.actual is None and e.release > day]
    waiting = [e for e in es if e.actual is None and e.release <= day]
    inside = [e for e in scored if e.low <= float(e.actual or 0) <= e.high]
    k = cfg.examples
    hits = inside[:k]
    return {
        "accuracy": accuracy(es, cfg),
        "needed": cfg.min_films,
        "rolling_months": cfg.rolling_months,
        "pending": {
            "upcoming": len(ahead),
            "waiting": len(waiting),
            "next_release": min((e.release for e in ahead), default=None),
            "last_release": max((e.release for e in ahead), default=None),
        },
        "groups": [
            {"id": "all", "label": "All forward films", **stats(es)},
            {"id": "watched", "label": "Watched before release",
             **stats([e for e in es if e.watched])},
            {"id": "announced", "label": "Announced facts only",
             **stats([e for e in es if not e.watched])},
        ],
        "segments": segment_stats(es),
        "months": monthly(es, cfg),
        "hits": [entry_view(e, day) for e in hits],
        "misses": [entry_view(e, day) for e in reversed(scored) if e not in hits][:k],
        "alerts": alerts(es, cfg, day),
    }  # fmt: skip
