"""Learns from every film we watched that has a Whistle or an audience summary (P26e).

`learn` runs by itself after every analysis, every persona job and every daily Whistle sync:

1. Each watched film with a Whistle becomes a lesson: our rating without this learning, what we
   measured, and how far off we were.
2. Its audience summary is compared with our scores, and with the strengths and fixes we had listed.
   The summary covers a few aspects only, so points of ours it does not mention are not mistakes.
3. The kind of correction with the lowest leave-one-out miss is used, or none when none helps.

The result is a `model_versions` row (kind `watched_learning`); services/learned.py applies it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import zlib
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from amm.core.config import get_settings
from amm.db.models import ModelVersion, Movie, MovieScorecard, WhistleScore
from amm.llm.prompts import load_prompt
from amm.llm.provider import LLMError, LLMProvider, call_json, purpose_config
from amm.llm.schema import strict_schema
from amm.services import learned as ln
from amm.services import persona_rating as pr
from amm.services import rating_outlook as ro
from amm.services import whistle_fit as wf
from amm.services.persona_llm import resolve_provider
from amm.taxonomy.learning import LearningTaxonomy, learning_hash, load_learning
from amm.taxonomy.outlook import load_outlook
from amm.taxonomy.reception import load_reception

log = logging.getLogger(__name__)
PURPOSE = "audience_match"


class _Match(BaseModel):
    audience: int
    match: Literal["same", "opposite", "none"]
    ours: str | None
    reason: str


class _Matches(BaseModel):
    answers: list[_Match]


# --------------------------------------------------------------------------------------------
# What the audience said against what we said
# --------------------------------------------------------------------------------------------
def our_points(outlook: dict[str, Any], cap: int) -> list[dict[str, str]]:
    """The strengths, fixes, critic's points and missing elements we listed, with ids."""
    critic = outlook["critic"]
    works = [(x["title"], x.get("why") or "") for x in outlook["strengths"]]
    works += [(x["point"], x.get("why") or "") for x in critic["what_worked"]]
    needs = [(x["title"], x["suggestion"]) for x in outlook["improvements"]]
    needs += [(x["point"], x.get("why") or "") for x in critic["what_didnt"]]
    missing = (outlook.get("expectations") or {}).get("missing") or []
    needs += [(f"Missing: {x['label']}", x["why"]) for x in missing]
    out = []
    for side, rows in (("works", works), ("needs_work", needs)):
        # the critic often repeats a measured strength word for word
        unique = list(dict.fromkeys(rows))[:cap]
        out += [
            {"id": f"{side[0]}{i + 1}", "side": side, "text": t, "why": w[:240]}
            for i, (t, w) in enumerate(unique)
        ]
    return out


def score_lessons(check: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Our scores the audience was clear about. A score behind two aspects (songs: music, songs)
    counts once, on the side of most posts."""
    aspects = load_reception().aspects
    votes: dict[str, dict[str, Any]] = {}
    for a in check["aspects"]:
        keys = aspects[a["aspect"]].scores if a["aspect"] in aspects else []
        if a["audience"] not in ("liked", "disliked") or a["score"] is None or len(keys) != 1:
            continue
        v = votes.setdefault(keys[0], {"value": a["score"], "for": 0, "against": 0})
        v["for" if a["audience"] == "liked" else "against"] += a["liked"] + a["disliked"]
    return {
        k: {"value": v["value"], "liked": v["for"] > v["against"]}
        for k, v in votes.items()
        if v["for"] != v["against"]
    }


def _plain(reason: str, instead: str) -> str:
    """The model's reason, unless it names our prompt's lists: users read it."""
    return instead if re.search(r"\b(OURS|AUDIENCE)\b", reason) else reason


def compare_points(
    title: str,
    check: dict[str, Any],
    ours: Sequence[dict[str, str]],
    provider: LLMProvider | None,
    cache_dir: Path,
    *,
    movie_id: int | None = None,
    sessions: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """Every aspect the audience was clear about: `said` (we said it too), `opposite`, `missed`, or
    `unknown` when no LLM compared the points and we have no score for it."""
    clear = [
        a
        for a in check["aspects"]
        if a["audience"] in ("liked", "disliked") and a["aspect"] != "overall"
    ]
    found: dict[int, _Match] = {}
    method, error = "scores", None
    if provider is not None and clear and ours:
        prompt, pc = load_prompt(PURPOSE), purpose_config(PURPOSE)
        audience = []
        for i, a in enumerate(clear):
            lines = a["praise"] if a["audience"] == "liked" else a["criticism"]
            said = " ".join(x["text"] for x in lines)
            audience.append(f"{i + 1}. {a['label']} ({a['audience']}): {said}")
        listed = [
            f"{p['id']} [{'WORKS' if p['side'] == 'works' else 'NEEDS WORK'}] {p['text']}: "
            f"{p['why']}"
            for p in ours
        ]
        try:
            res = call_json(
                provider,
                prompt.render_system(),
                prompt.render_user(
                    film=title, audience="\n".join(audience), ours="\n".join(listed)
                ),
                strict_schema(_Matches),
                max_tokens=int(pc.get("max_tokens", 6000)),
                effort=pc.get("effort"),
                cache_dir=cache_dir,
                purpose=prompt.tag,
                movie_id=movie_id,
                sessions=sessions,
                model_cls=_Matches,
            )
            found = {m.audience: m for m in _Matches.model_validate(res.data).answers}
            method = "llm"
        except LLMError as exc:  # the scores still say something
            error = str(exc)[:300]
            log.warning("comparing points of %s failed: %s", title, exc)
    by_id = {p["id"]: p for p in ours}
    items = []
    for i, a in enumerate(clear):
        m = found.get(i + 1)
        p = by_id.get(m.ours or "") if m else None
        if m is not None and p is not None and m.match != "none":
            # the direction is a fact, not the model's opinion
            same = (p["side"] == "works") == (a["audience"] == "liked")
            status, text = ("said" if same else "opposite"), p["text"]
            why = _plain(m.reason, "")
        else:  # `settle_points` lets a score speak
            status, text = ("missed" if m else "unknown"), None
            why = _plain(m.reason, ln.NOT_MENTIONED) if m else ""
        items.append(
            {
                "aspect": a["aspect"],
                "label": a["label"],
                "audience": a["audience"],
                "posts": a["liked"] + a["disliked"],
                "status": status,
                "ours": text,
                "why": why,
            }
        )
    points = {"method": method, "error": error, "items": items, "ours": len(ours)}
    return ln.settle_points(points, check["aspects"])


# --------------------------------------------------------------------------------------------
# Learning
# --------------------------------------------------------------------------------------------
def collect(lens: pr.Lens, provider: LLMProvider | None, cfg: LearningTaxonomy) -> list[ln.Lesson]:
    """A lesson per watched film with a Whistle; the newest analysis when a film has two."""
    today = lens.today.isoformat()
    with lens.sf() as s:
        act = ln.newest(s)
        since = {g.slug: g.since for g in [*ln.lessons_of(act), *ln.left_out_of(act)]}
    out: dict[str, ln.Lesson] = {}
    for f in wf.watched(lens)["films"]:
        if f["whistle"] is None:
            continue
        mid, slug = f["movie_id"], str(f["slug"])
        with lens.sf() as s:
            o = ro.outlook(s, mid)
        g = ln.Lesson(
            movie_id=mid,
            slug=slug,
            title=f["title"],
            language=f["language"],
            whistle=f["whistle"],
            plain=f["plain"],
            x=ln.measured(o["va"]),
            since=since.get(slug, today),
        )
        check = pr.audience_check(lens, mid)
        if check["status"] == "ok":
            g.scores = score_lessons(check)
            g.points = compare_points(
                g.title,
                check,
                our_points(o, cfg.points.per_side),
                provider,
                get_settings().amm_data_dir / "learning",
                movie_id=mid,
                sessions=lens.sf,
            )
        out[slug] = g
    return list(out.values())


def split_left_out(
    s: Session, lessons: Sequence[ln.Lesson], cfg: LearningTaxonomy
) -> tuple[list[ln.Lesson], list[ln.Lesson]]:
    """The films that teach, and those learning.yaml leaves out."""
    ids = [g.movie_id for g in lessons]
    skip = set(
        s.scalars(select(Movie.id).where(Movie.id.in_(ids), Movie.tmdb_id.in_(cfg.leave_out)))
    )
    return (
        [g for g in lessons if g.movie_id not in skip],
        [g for g in lessons if g.movie_id in skip],
    )


def summary(
    lessons: Sequence[ln.Lesson],
    cfg: LearningTaxonomy,
    good_at: float,
    works_at: dict[str, float] | None = None,
) -> dict[str, Any]:
    """What is used and what it is worth, for the UI, the CLI and the log."""
    kind, mae = ln.choose(lessons, cfg.rating)
    steps = ln.replay(lessons, cfg.rating)
    n = len(lessons)
    # the first film had nothing to learn from
    later = steps[1:]
    before = float(np.mean([abs(x["plain_miss"]) for x in later])) if later else None
    after = float(np.mean([abs(x["miss"]) for x in later])) if later else None
    points = [g.points for g in lessons if g.points]
    missed = Counter(x["label"] for p in points for x in p["items"] if x["status"] == "missed")
    start = min(k.min_films for k in cfg.rating.kinds.values())
    if n < start:
        why = f"{n} watched film{'' if n == 1 else 's'} with a Whistle: learning starts at {start}."
    elif kind == "none":
        why = f"Learning from {n} watched films did not lower the average miss, so it is off."
    else:
        why = (
            f"Each of {n} watched films rated with what the others taught: average miss "
            f"{mae[kind]:.2f}, against {mae['none']:.2f} without learning."
        )
    return {
        "films": n,
        "kind": kind,
        "why": why,
        "mae": {k: round(v, 3) for k, v in mae.items()},
        "steps": steps,
        "replayed": None
        if before is None or after is None
        else {"films": len(later), "without": round(before, 2), "with": round(after, 2)},
        "scores": ln.shifts(lessons, good_at, cfg, works_at),
        "points": {
            "films": len(points),
            **{k: sum(p[k] for p in points) for k in ("compared", "said", "opposite", "missed")},
            "often_missed": [
                {"label": k, "films": c} for k, c in missed.most_common(cfg.points.max_misses)
            ],
        },
    }


def _digest(lessons: Sequence[ln.Lesson]) -> str:
    body = json.dumps([ln.to_json(g) for g in lessons], sort_keys=True)
    return hashlib.sha256(f"{learning_hash()}{body}".encode()).hexdigest()


def learn(
    lens: pr.Lens, provider: LLMProvider | None = None, *, force: bool = False
) -> dict[str, Any]:
    """`_learn`, one at a time: the backend, the worker and the CLI may all want to learn at once,
    and the second one then finds the first one's result and cached answers."""
    key = zlib.crc32(f"amm:{ln.KIND}:{get_settings().amm_db_schema}".encode())
    with lens.sf() as lock:  # released when this transaction ends, also after a crash
        lock.execute(select(func.pg_advisory_xact_lock(key)))
        return _learn(lens, provider, force)


def _learn(lens: pr.Lens, provider: LLMProvider | None, force: bool) -> dict[str, Any]:
    """Learn again when a film, a score or a summary changed (or `force`); the result replaces the
    version in use."""
    with lens.sf() as s:
        act = ln.newest(s)
        any_film = s.scalar(select(MovieScorecard.id).limit(1)) is not None
        any_score = s.scalar(select(WhistleScore.slug).limit(1)) is not None
    if act is None and not (any_film and any_score):
        return {"status": "waiting", "why": "No watched film has a Whistle yet."}
    cfg, marks = load_learning(), load_outlook().improvements
    lessons = collect(lens, provider or resolve_provider(lens.tax, PURPOSE), cfg)
    if not lessons and act is None:
        return {"status": "waiting", "why": "No watched film has a Whistle yet."}
    with lens.sf() as s:
        lessons, left_out = split_left_out(s, lessons, cfg)
    digest = _digest([*lessons, *left_out])
    if act is not None and act.weights["digest"] == digest and not force:
        return {"status": "unchanged", "version": act.version, "why": act.report["why"]}
    rep = summary(lessons, cfg, marks.target, marks.works_at)
    if left_out:
        rep["why"] += f" Left out: {', '.join(g.title for g in left_out)}."
    with lens.sf.begin() as s:
        for v in s.scalars(
            select(ModelVersion).where(
                ModelVersion.kind == ln.KIND, ModelVersion.status == "active"
            )
        ):
            v.status = "retired"
        mv = ModelVersion(
            kind=ln.KIND,
            version=f"watched-{datetime.now(UTC):%Y%m%d-%H%M%S%f}"[:26],
            status="active",
            weights={
                "kind": rep["kind"],
                "digest": digest,
                "lessons": [ln.to_json(g) for g in lessons],
                "left_out": [ln.to_json(g) for g in left_out],
            },
            report={**rep, "taxonomy": learning_hash()},
            n_samples=len(lessons),
            activated_at=datetime.now(UTC),
        )
        s.add(mv)
        s.flush()
        version = mv.version
    return {"status": "learned", "version": version, "why": rep["why"]}


def learn_safely(sf: sessionmaker[Session]) -> dict[str, Any] | None:
    """`learn` for the jobs that call it: a failure keeps the version in use."""
    try:
        res = learn(pr.Lens(sf))
        log.info("learning from watched films: %s (%s)", res["status"], res["why"])
        return res
    except Exception:
        log.exception("learning from watched films failed")
        return None


def status(s: Session) -> dict[str, Any] | None:
    v = ln.newest(s)
    if v is None:
        return None
    at = v.created_at.isoformat() if v.created_at else None
    return {"version": v.version, "learned_at": at, **v.report}
