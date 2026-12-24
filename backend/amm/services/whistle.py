"""Whistle scores: the audience score from whistle-site, the target of every rating.

- `sync` copies the site's machine feed (`/data/whistle-scores.json`) into `whistle_scores`.
- `find` matches one of our films to its score.
- `Calibration` turns the scored films into each audience's level and term weights. It is always
  asked for a film, and leaves that film's own score out.

The feed's `whistle` is a percentage; everywhere in this app it is shown and used out of 10. Before
the release day the site's number is buzz, not a rating, so `find` ignores it.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import get_settings
from amm.db.models import ModelVersion, Movie, WhistleScore
from amm.services.aura_history import norm_name, parse_date
from amm.services.persona_ridge import fit_rating
from amm.taxonomy.persona_rating import FITTED, PersonaRatingTaxonomy
from amm.taxonomy.reception import load_reception
from amm.taxonomy.whistle import WhistleTaxonomy, load_whistle

log = logging.getLogger(__name__)
KIND = "whistle_rating"


class FeedError(Exception):
    """The feed could not be read; the message says why."""


# --------------------------------------------------------------------------------------------
# The feed
# --------------------------------------------------------------------------------------------
def read_feed(feed: str | None = None) -> dict[str, Any]:
    """The feed from an http(s) address or a file path."""
    src = feed or get_settings().amm_whistle_feed
    try:
        if src.startswith(("http://", "https://")):
            import httpx

            res = httpx.get(src, timeout=20.0, follow_redirects=True)
            res.raise_for_status()
            data = res.json()
        else:
            data = json.loads(Path(src).expanduser().read_text("utf-8"))
    except Exception as exc:
        raise FeedError(f"cannot read the Whistle feed: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("films"), list):
        raise FeedError("the Whistle feed has no film list")
    return data


def _row(f: Mapping[str, Any], at: datetime | None) -> dict[str, Any] | None:
    score = f.get("whistle")
    if not f.get("slug") or not f.get("title") or not f.get("language"):
        return None
    if score is not None and not 0 <= float(score) <= 100:
        return None
    return {
        "slug": str(f["slug"]),
        "aura_id": f.get("auraId"),
        "aura_name": f.get("auraName"),
        "title": str(f["title"]),
        "aka": [str(x) for x in f.get("aka") or []],
        "language": str(f["language"]).lower(),
        "release_date": parse_date(f.get("releaseDate")),
        "score": None if score is None else float(score),
        "generated_at": at,
        "fetched_at": datetime.now(UTC),
    }


def sync(sf: sessionmaker[Session], feed: str | None = None) -> dict[str, Any]:
    """Mirror the feed and keep the day's scores (training_data). A film that left it (postponed,
    withdrawn) loses its row; an empty feed changes nothing."""
    data = read_feed(feed)
    raw = data.get("generatedAt")
    at = datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None
    rows = {r["slug"]: r for f in data["films"] if (r := _row(f, at))}
    if rows:
        from amm.services.training_data import observe_whistle

        with sf.begin() as s:
            stmt = insert(WhistleScore).values(list(rows.values()))
            keep = [k for k in next(iter(rows.values())) if k != "slug"]
            s.execute(
                stmt.on_conflict_do_update(
                    index_elements=["slug"], set_={k: stmt.excluded[k] for k in keep}
                )
            )
            s.execute(delete(WhistleScore).where(WhistleScore.slug.not_in(list(rows))))
            observe_whistle(s, rows.values())
    return {
        "films": len(rows),
        "scored": sum(1 for r in rows.values() if r["score"] is not None),
        "skipped": len(data["films"]) - len(rows),
        "generated_at": raw,
    }


# --------------------------------------------------------------------------------------------
# One of our films
# --------------------------------------------------------------------------------------------
def find(s: Session, m: Movie, tax: WhistleTaxonomy | None = None) -> WhistleScore | None:
    """The film's row: by AuraService id, else by title, language and release date."""
    tax = tax or load_whistle()
    match = (m.social or {}).get("match") or {}
    if (eid := match.get("managed_entity_id")) is not None:
        row = s.scalars(select(WhistleScore).where(WhistleScore.aura_id == int(eid))).first()
        if row is not None:
            return row
    tmdb = m.tmdb or {}
    release = parse_date(tmdb.get("release_date") or match.get("release_date"))
    names = {norm_name(str(x)) for x in (tmdb.get("title"), m.title, match.get("title")) if x}
    if release is None or not names:
        return None
    from amm.services.rating_outlook import language_name

    lang = language_name(tmdb.get("original_language") or next(iter(m.languages or []), None))
    rows = s.scalars(select(WhistleScore).order_by(WhistleScore.slug))
    return match_row(rows, names, lang, release, tax)


def match_row(
    rows: Iterable[WhistleScore],
    names: set[str],
    language: str | None,
    release: date,
    tax: WhistleTaxonomy,
) -> WhistleScore | None:
    """The row with one of these (normalised) names, the language and a nearby release."""
    for row in rows:
        if (
            row.release_date is not None
            and abs((row.release_date - release).days) <= tax.match.release_days
            and (language is None or row.language == language)
            and names & {norm_name(x) for x in (row.title, row.aura_name or "", *row.aka) if x}
        ):
            return row
    return None


def rating_of(row: WhistleScore, today: date | None = None) -> float | None:
    """The score out of 10 once the film is out, else None."""
    out = row.release_date is not None and row.release_date <= (today or date.today())
    return round(row.score / 10, 2) if out and row.score is not None else None


# --------------------------------------------------------------------------------------------
# The calibration
# --------------------------------------------------------------------------------------------
@dataclass
class Scored:
    """A released film with a Whistle score, and its terms as known before its release."""

    slug: str
    title: str
    language: str
    release: date
    y: float  # Whistle out of 10
    x: dict[str, float]  # term → unweighted value
    plain: float  # what the persona said without Whistle (its own base rate and weights)

    def to_json(self) -> dict[str, Any]:
        return {**self.__dict__, "release": self.release.isoformat()}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> Scored:
        return cls(**{**d, "release": date.fromisoformat(d["release"])})


def level(films: Sequence[Scored], language: str, shrink: float) -> float:
    """A language's mean score, pulled towards the mean of all films when it has few."""
    allm = float(np.mean([f.y for f in films]))
    own = [f.y - allm for f in films if f.language == language]
    return allm + sum(own) / (len(own) + shrink) if own else allm


def term_weights(
    films: Sequence[Scored], cfg: PersonaRatingTaxonomy, shrink: float
) -> dict[str, float]:
    """Weights that explain how films differ from their language's level (each film against a
    level that leaves it out), by ridge towards the defaults."""
    d = np.array([cfg.weights[k] for k in FITTED], dtype=float)
    if len(films) < 3:
        return dict(zip(FITTED, map(float, d), strict=True))
    X = np.array([[f.x.get(k, 0.0) for k in FITTED] for f in films], dtype=float)
    y = np.array([f.y - level([g for g in films if g is not f], f.language, shrink)
                  for f in films])  # fmt: skip
    b = fit_rating(X, y, np.ones(len(films)), d, cfg)
    return dict(zip(FITTED, (round(float(v), 4) for v in b), strict=True))


def fanbase_weights(
    films: Sequence[Scored], weights: Mapping[str, float], shrink: float, ridge: float
) -> dict[str, float]:
    """Points per unit of fanbase strength, from what the level and terms leave unexplained. Never
    below 0: a bigger following is not allowed to mean a worse film."""
    x = np.array([f.x.get("fanbase", 0.0) for f in films], dtype=float)
    if len(films) < 3 or x.std() < 1e-9:
        return {"fanbase": 0.0, "fanbase_center": 0.0}
    left = []
    for f in films:
        rest = [g for g in films if g is not f]
        terms = sum(float(weights[k]) * f.x.get(k, 0.0) for k in FITTED)
        left.append(f.y - level(rest, f.language, shrink) - terms)
    z = x - x.mean()
    b = float(z @ np.array(left)) / (float(z @ z) + ridge * float(x.var()))
    return {"fanbase": round(max(0.0, b), 4), "fanbase_center": round(float(x.mean()), 4)}


@dataclass
class Applied:
    level: float
    weights: dict[str, float]
    peers: list[float]  # the scores of the audience's languages, without the film
    left_out: bool


@dataclass
class Calibration:
    version: str
    films: list[Scored]
    mae: float
    shrink: float
    fitted: bool  # term weights learned from these films, else the defaults
    fanbase: bool = False  # the fanbase was shown to help, so it counts

    def without(
        self, slug: str | None, languages: Mapping[str, float], cfg: PersonaRatingTaxonomy
    ) -> Applied | None:
        """The level and weights for an audience (language → weight), not knowing this film."""
        films = [f for f in self.films if f.slug != slug]
        peers = [f.y for f in films if f.language in languages]
        if not peers:
            return None
        w = {str(k): v for k, v in cfg.weights.items()}
        if self.fitted:
            # these films were never analysed: what only an analysis measures keeps its default
            w = term_weights(films, cfg, self.shrink) | {"taste_unseen": w["taste"]}
        if self.fanbase:
            w |= fanbase_weights(films, w, self.shrink, load_reception().fanbase.ridge_films)
        lv = sum(k * level(films, lang, self.shrink) for lang, k in languages.items())
        return Applied(lv, w, peers, len(films) < len(self.films))


def versions(s: Session) -> list[ModelVersion]:
    q = select(ModelVersion).where(ModelVersion.kind == KIND).order_by(ModelVersion.id.desc())
    return list(s.scalars(q))


def active(s: Session) -> Calibration | None:
    v = next((v for v in versions(s) if v.status == "active"), None)
    return None if v is None else calibration(v)


def calibration(v: ModelVersion) -> Calibration:
    w = v.weights
    return Calibration(
        v.version,
        [Scored.from_json(f) for f in w["films"]],
        float(w["mae"]),
        float(w["shrink"]),
        bool(w["fitted"]),
        bool(w.get("fanbase")),
    )
