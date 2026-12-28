"""Audience persona builds (P23): versions, diffs, the monthly scheduler and its job.

`rebuild` loads the window's data once (read-only), runs the signal pass shared by every persona
(genuine filter, polarity, people / film linking, fan wars, coordinated bursts, LLM tags,
sub-audiences, clashes), then for each persona: rating-side bombing, the traits, the profile, the
diff from the previous ready version, and a new immutable `persona_versions` row.

- **Idempotent**: a persona that already has a ready version for the as-of month is skipped
  unless `force`; a forced build in the same month gets the next stamp (`2026-12.2`).
- **Leakage guard**: `traits_before(…, before=date)` computes traits in memory from only what was
  released or posted before that date (the data layer never reads past it).
- **Scheduler**: `schedule()` queues one `persona_rebuild` job (no movie) when an enabled persona's
  newest version is from an earlier month; the API runs it at start-up and then daily, and any
  `amm worker` runs the job, so it shows in the Analysis Monitor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from amm.db.models import Job, Movie, PersonaPostSignal, PersonaVersion
from amm.services import persona_capture as cap
from amm.services import persona_freshness as pf
from amm.services import persona_signals as sig
from amm.services import training_data, whistle
from amm.services.freshness import History
from amm.services.persona_llm import Tagger, resolve_provider, write_profile
from amm.services.persona_source import SourceData, imdb_truths, load_all
from amm.services.persona_traits import archetype_traits, build_ctx, compute, compute_films
from amm.services.social_source import read_only
from amm.taxonomy.archetypes import archetypes_hash, load_archetypes
from amm.taxonomy.personas import Persona, PersonaTaxonomy, load_personas, personas_hash
from amm.taxonomy.reception import reception_hash
from amm.taxonomy.social import SocialTaxonomy, load_social, social_hash

log = logging.getLogger(__name__)
JOB_KIND = "persona_rebuild"
Progress = Callable[[float, str], None]


def today() -> date:
    return datetime.now(UTC).date()


def period(d: date) -> str:
    return f"{d:%Y-%m}"


# --------------------------------------------------------------------------------------------
# Versions
# --------------------------------------------------------------------------------------------
def versions(s: Session, persona_id: str, status: str | None = "ready") -> list[PersonaVersion]:
    q = select(PersonaVersion).where(PersonaVersion.persona_id == persona_id)
    if status:
        q = q.where(PersonaVersion.status == status)
    return list(s.scalars(q.order_by(PersonaVersion.as_of.desc(), PersonaVersion.id.desc())))


def latest(s: Session, persona_id: str) -> PersonaVersion | None:
    vs = versions(s, persona_id)
    return vs[0] if vs else None


def needs_rebuild(s: Session, persona_id: str, on: date) -> tuple[bool, str]:
    """Monthly cadence: rebuild when there is no ready version or the newest is from an earlier
    month than `on`."""
    v = latest(s, persona_id)
    if v is None:
        return True, "no version yet"
    if period(v.as_of) < period(on):
        return True, f"newest version {v.version} is from {period(v.as_of)}"
    return False, f"version {v.version} is current for {period(on)}"


def _stamp(s: Session, persona_id: str, as_of: date) -> str:
    base = period(as_of)
    taken = {
        v
        for (v,) in s.execute(
            select(PersonaVersion.version).where(PersonaVersion.persona_id == persona_id)
        )
    }
    if base not in taken:
        return base
    i = 2
    while f"{base}.{i}" in taken:
        i += 1
    return f"{base}.{i}"


# --------------------------------------------------------------------------------------------
# Diff from the previous version
# --------------------------------------------------------------------------------------------
def _index(traits: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for g in traits.get("genres", []):
        out[g["key"]] = {
            "label": g["genre"],
            "rating": g["rating"],
            "hit": g["hit"],
            "posts": g.get("posts", {}),
        }
    for p in traits.get("genre_pairs", []):
        out[p["key"]] = {"label": p["label"], "rating": p["rating"], "hit": p["hit"]}
    for f in traits.get("format", {}).values():
        for lv in f["levels"]:
            out[lv["key"]] = {
                "label": f"{f['label']}: {lv['level']}",
                "rating": lv["rating"],
                "hit": lv["hit"],
            }
    for table in ("heroes", "directors", "music_directors", "supporting"):
        for r in traits.get("people", {}).get(table, {}).get("rows", []):
            out[r["key"]] = {
                "label": r["name"],
                "support": r["support"],
                "net": r["net_sentiment"],
                "table": table,
            }
    for t in traits.get("themes", []):
        out[t["key"]] = {"label": t["label"], "net": t.get("net"), "verdict": t["verdict"]}
    for a in traits.get("freshness", {}).get("board", []):
        out[a["key"]] = {"label": a["label"], "verdict": a["status"], "target": "freshness"}
    return out


def diff(prev: dict[str, Any] | None, new: dict[str, Any], tax: PersonaTaxonomy) -> dict[str, Any]:
    """What changed since the previous version: effects that moved by the YAML thresholds,
    support changes, theme verdicts, new / dropped top likes and heroes, the base rates."""
    if not prev:
        return {"from_version": None, "items": [], "summary": "First version."}
    t = tax.traits
    a, b = _index(prev), _index(new)
    items: list[dict[str, Any]] = []

    def eff(x: dict[str, Any] | None) -> float | None:
        return x.get("delta") if x and x.get("status") == "ok" else None

    for k, nb in b.items():
        na = a.get(k)
        if na is None:
            continue
        for tgt, th, unit in (("rating", t.diff_rating, ""), ("hit", t.diff_hit, " hit rate")):
            x0, x1 = eff(na.get(tgt)), eff(nb.get(tgt))
            if x0 is not None and x1 is not None and abs(x1 - x0) >= th:
                ch = x1 - x0
                txt = (
                    f"{nb['label']} {ch:+.2f}"
                    if tgt == "rating"
                    else f"{nb['label']}{unit} {ch * 100:+.0f} pts"
                )
                items.append(
                    {
                        "key": k,
                        "label": nb["label"],
                        "target": tgt,
                        "from": x0,
                        "to": x1,
                        "change": round(ch, 3),
                        "text": txt,
                    }
                )
        if "support" in nb and na.get("support") is not None and nb.get("support") is not None:
            ch = nb["support"] - na["support"]
            if abs(ch) * 100 >= t.diff_support_pct:
                kind = {
                    "heroes": "hero",
                    "directors": "director",
                    "music_directors": "music director",
                    "supporting": "supporting actor",
                }[nb["table"]]
                items.append(
                    {
                        "key": k,
                        "label": nb["label"],
                        "target": "support",
                        "from": na["support"],
                        "to": nb["support"],
                        "change": round(ch, 3),
                        "text": f"{kind} {nb['label']} support "
                        f"{'up' if ch > 0 else 'down'} {abs(ch) * 100:.0f}%",
                    }
                )
        if "verdict" in nb and na.get("verdict") != nb["verdict"]:
            items.append(
                {
                    "key": k,
                    "label": nb["label"],
                    "target": nb.get("target", "theme"),
                    "from": na.get("verdict"),
                    "to": nb["verdict"],
                    "change": None,
                    "text": f"{nb['label']}: {na.get('verdict')} → {nb['verdict']}",
                }
            )
    for tgt in ("rating", "hit"):
        old = [x["key"] for x in prev.get("likes", {}).get(tgt, [])]
        for x in new.get("likes", {}).get(tgt, []):
            if x["key"] not in old:
                items.append(
                    {
                        "key": x["key"],
                        "label": x["label"],
                        "target": f"new_like_{tgt}",
                        "from": None,
                        "to": x["delta"],
                        "change": None,
                        "text": f"new top {tgt} like: {x['label']}",
                    }
                )
    pb, nb_ = prev.get("base", {}), new.get("base", {})
    for tgt, th in (("rating", t.diff_rating / 2), ("hit", t.diff_hit / 2)):
        x0, x1 = pb.get(tgt, {}).get("weighted"), nb_.get(tgt, {}).get("weighted")
        if x0 is not None and x1 is not None and abs(x1 - x0) >= th:
            items.append(
                {
                    "key": f"base:{tgt}",
                    "label": f"base {tgt}",
                    "target": tgt,
                    "from": x0,
                    "to": x1,
                    "change": round(x1 - x0, 3),
                    "text": f"base {tgt} {x0:.2f} → {x1:.2f}",
                }
            )
    items.sort(key=lambda i: -abs(i["change"] or 0.5))
    return {
        "from_version": prev.get("_version"),
        "items": items[:60],
        "summary": f"{len(items)} changes"
        + (": " + "; ".join(i["text"] for i in items[:3]) if items else ""),
    }


# --------------------------------------------------------------------------------------------
# The shared signal pass
# --------------------------------------------------------------------------------------------
@dataclass
class Prepared:
    data: SourceData
    gaz: sig.Gazetteer
    fanwar: sig.FanWarResult
    bursts: list[sig.Burst]
    clash: dict[str, list[str]]
    seg_counts: dict[str, int]
    link_stats: dict[str, int]
    tag_stats: dict[str, Any]
    timings: dict[str, float] = field(default_factory=dict)
    capture_stats: dict[str, Any] = field(default_factory=dict)


def prepare(
    data: SourceData,
    tax: PersonaTaxonomy,
    soc: SocialTaxonomy,
    personas: list[Persona],
    tagger: Tagger | None,
    progress: Progress | None = None,
    stored: dict[str, PersonaPostSignal] | None = None,
) -> Prepared:
    t0 = time.monotonic()
    timings: dict[str, float] = {}
    for p in data.posts:
        p.kind = sig.classify(p, tax)
        p.polarity, p.polarity_source = sig.polarity(p, soc)
    # text is deleted at the source after 28 days: read back what was captured while it existed
    capture_stats = cap.apply_stored(data.posts, stored or {})
    for p in data.posts:
        if p.kind in ("opinion", "fan"):
            sig.keyword_evidence(p, tax, soc)
    gaz = sig.Gazetteer(data.films, tax, soc)
    link_stats = sig.link_posts(data, gaz, tax)
    timings["link_s"] = round(time.monotonic() - t0, 1)
    heroes = {n for n, pp in gaz.people.items() if "lead" in pp.roles}
    fanwar = sig.fan_wars(data.posts, heroes, tax)
    live_bursts = sig.bursts(data.posts, data.author_posts, tax, soc)
    bursts = cap.restore_bursts(data.posts, stored or {}, live_bursts)
    timings["filters_s"] = round(time.monotonic() - t0, 1)
    if progress:
        progress(
            0.25,
            f"signals: {len(data.posts)} posts, "
            f"{sum(1 for p in data.posts if p.kind == 'opinion')} opinion",
        )
    relevant = [
        p
        for p in data.posts
        if p.kind == "opinion" and any(sig.membership(p, pe) is not None for pe in personas)
    ]
    tag_stats: dict[str, Any] = {"pool": 0, "provider": None}
    if tagger is not None:
        tag_stats = tagger.tag(relevant)
    timings["tags_s"] = round(time.monotonic() - t0, 1)
    fan_share = sig.author_fan_share(data.posts)
    seg_counts = sig.assign_segments(
        [p for p in data.posts if p.kind in ("opinion", "fan")], tax.segments, fan_share
    )
    clash = sig.clashes(data.films, tax)
    if progress:
        progress(
            0.5, f"tags: {tag_stats.get('tagged_now', 0)} new, {tag_stats.get('cached', 0)} cached"
        )
    return Prepared(
        data,
        gaz,
        fanwar,
        bursts,
        clash,
        dict(seg_counts),
        link_stats,
        tag_stats,
        timings,
        capture_stats,
    )


def film_sentiment(data: SourceData) -> dict[str, tuple[float, int]]:
    by: dict[str, list[int]] = {}
    for p in data.posts:
        if p.kind == "opinion" and p.film_key and p.polarity is not None:
            by.setdefault(p.film_key, []).append(sig.sign(p.polarity))
    return {k: (sum(v) / len(v), len(v)) for k, v in by.items()}


def bombed(data: SourceData, tax: PersonaTaxonomy, persona: Persona) -> dict[str, dict[str, Any]]:
    """The persona's review-bombed films in the window, with the evidence."""
    films = [
        f
        for f in data.films
        if sig.film_in(f, persona) and data.window_start <= f.release < data.as_of
    ]
    return sig.rating_bombing(films, tax, film_sentiment(data))


def persona_traits(
    prep: Prepared,
    tax: PersonaTaxonomy,
    persona: Persona,
    history: History,
    *,
    films_only: bool = False,
) -> dict[str, Any]:
    """One persona's traits. `films_only` leaves out what only posts can tell (themes, emotions,
    sub-audiences…): P25's backtest computes hundreds of these."""
    data = prep.data
    bombing = bombed(data, tax, persona)
    ctx = build_ctx(tax, persona, data, prep.gaz, prep.fanwar, bombing, prep.clash)
    if films_only:
        traits = compute_films(ctx)
    else:
        traits = compute(
            ctx, prep.bursts, prep.seg_counts, prep.link_stats, int(prep.tag_stats.get("pool", 0))
        )
        traits["coverage"]["llm_tagger"] = prep.tag_stats
        traits["coverage"]["text_signals"] = prep.capture_stats
    traits["archetypes"] = archetype_traits(ctx, history.tags.get)
    pf.add_traits(traits, history, tax, persona, data.as_of, [r.post for r in ctx.home])
    return traits


def input_hashes(tax: PersonaTaxonomy, data: SourceData) -> dict[str, Any]:
    from amm.llm.prompts import prompt_fingerprint

    films = sorted((f.key, f.rating_10, f.rating_range, f.hit_label) for f in data.films)
    posts = len(data.posts)
    digest = hashlib.sha256(json.dumps([films, posts], default=str).encode()).hexdigest()[:16]
    return {
        "personas_yaml": personas_hash(),
        "reception_yaml": reception_hash(),
        "taxonomy_version": tax.version,
        "social_yaml": social_hash(),
        "archetypes_yaml": archetypes_hash(),
        "archetypes_version": load_archetypes().version,
        "prompts": prompt_fingerprint("persona_tags", "persona_profile", "film_archetypes"),
        "data": {
            "films": len(data.films),
            "posts": posts,
            "entities": len(data.entities),
            "feedback": len(data.feedback),
            "digest": digest,
        },
    }


# --------------------------------------------------------------------------------------------
# Rebuild
# --------------------------------------------------------------------------------------------
@dataclass
class BuildResult:
    persona_id: str
    status: str  # built | skipped | failed
    version: str | None = None
    version_id: int | None = None
    reason: str = ""
    diff_summary: str | None = None

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _data_dir() -> Path:
    from amm.core.config import get_settings

    return get_settings().amm_data_dir / "personas"


def targets(tax: PersonaTaxonomy, persona: str | list[str] | None) -> list[Persona]:
    if persona is None:
        return tax.enabled
    out = []
    for pid in [persona] if isinstance(persona, str) else persona:
        try:
            p = tax.persona(pid)
        except KeyError:
            raise ValueError(f"unknown persona {pid!r}") from None
        if not p.enabled:
            raise ValueError(f"persona {pid!r} is defined but disabled in personas.yaml")
        out.append(p)
    return out


def rebuild(
    sf: sessionmaker[Session],
    *,
    persona: str | list[str] | None = None,
    as_of: date | None = None,
    force: bool = False,
    job_id: int | None = None,
    progress: Progress | None = None,
    tax: PersonaTaxonomy | None = None,
    tag_provider: Any = "auto",
    profile_provider: Any = "auto",
    archetype_provider: Any = "auto",
    source_engine: Engine | None = None,
    data_dir: Path | None = None,
    predict: bool = True,
) -> list[BuildResult]:
    """Build the named (or every enabled) persona as of `as_of` (default today). Skips a persona
    already built for that month unless `force`. Providers: "auto" = personas.yaml `llm`, None =
    no LLM, or a provider object (tests). A build as of today then rates the films about to be
    released (P26, `predict`); a failure there is logged and leaves the build as it is."""
    tax = tax or load_personas()
    soc = load_social()
    on = as_of or today()
    todo: list[Persona] = []
    out: list[BuildResult] = []
    with sf() as s:
        for p in targets(tax, persona):
            done = [v for v in versions(s, p.id) if period(v.as_of) == period(on)]
            if done and not force:
                out.append(
                    BuildResult(
                        p.id,
                        "skipped",
                        done[0].version,
                        done[0].id,
                        f"already built for {period(on)} (version {done[0].version}); use --force",
                    )
                )
            else:
                todo.append(p)
        imdb = imdb_truths(s)
    if not todo:
        return out
    if progress:
        progress(0.05, f"loading data as of {on}")
    engine = source_engine or sf.kw["bind"]
    with read_only(engine) as conn:
        data = load_all(conn, tax, soc, on, imdb)
    ddir = data_dir or _data_dir()
    tp = resolve_provider(tax, "persona_tags") if tag_provider == "auto" else tag_provider
    pp = (
        resolve_provider(tax, "persona_profile") if profile_provider == "auto" else profile_provider
    )
    tagger = Tagger(tp, ddir / "post_tags.jsonl", tax, sf) if tp is not None else None
    prep = prepare(data, tax, soc, todo, tagger, progress, cap.load_stored(sf))
    if on == today():  # a past as_of sees fewer films / names: never overwrite captures with it
        prep.capture_stats["saved"] = cap.save(
            sf, data.posts, prep.bursts, cap.extractor_hash(tax, soc)
        )
    history = pf.load(
        sf,
        tax,
        on,
        source_engine=source_engine,
        tag=True,
        provider=archetype_provider,
        limit=load_archetypes().tagging.max_films_per_build,
    )
    hashes = input_hashes(tax, data)
    for i, p in enumerate(todo):
        with sf.begin() as s:
            row = PersonaVersion(
                persona_id=p.id,
                version=_stamp(s, p.id, on),
                taxonomy_version=tax.version,
                as_of=on,
                window_start=data.window_start,
                window_end=on,
                status="building",
                input_hashes=hashes,
                job_id=job_id,
            )
            s.add(row)
            s.flush()
            vid, stamp = row.id, row.version
            prev_v = next((v for v in versions(s, p.id) if v.as_of <= on and v.id != vid), None)
            prev = dict(prev_v.traits, _version=prev_v.version) if prev_v else None
        try:
            traits = persona_traits(prep, tax, p, history)
            traits["profile"] = (
                write_profile(pp, traits, p.label, ddir / "llm" / "profile", sf)
                if tax.llm.profile
                else {"method": "off"}
            )
            traits["version"] = stamp
            d = diff(prev, traits, tax)
            with sf.begin() as s:
                v = s.get(PersonaVersion, vid)
                assert v is not None
                v.traits, v.coverage, v.diff = traits, traits["coverage"], d
                v.status, v.built_at = "ready", datetime.now(UTC)
            out.append(BuildResult(p.id, "built", stamp, vid, "built", d["summary"]))
        except Exception as exc:
            log.exception("persona %s failed", p.id)
            with sf.begin() as s:
                v = s.get(PersonaVersion, vid)
                assert v is not None
                v.status, v.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
            out.append(BuildResult(p.id, "failed", stamp, vid, str(exc)[:300]))
        if progress:
            progress(0.5 + 0.4 * (i + 1) / len(todo), f"{p.label}: {out[-1].status}")
    built = [r.persona_id for r in out if r.status == "built"]
    if predict and built and on == today():
        from amm.services import persona_forward as fw

        try:
            res = fw.predict(sf, built, tax=tax, provider=archetype_provider,
                             source_engine=source_engine)  # fmt: skip
            msg = f"forward predictions: {res['new']} new for films out by {res['until']}"
        except Exception as exc:  # the daily run tries again
            log.exception("forward predictions failed")
            msg = f"forward predictions failed: {type(exc).__name__}: {exc}"[:300]
        if progress:
            progress(0.95, msg)
    return out


def capture(
    sf: sessionmaker[Session],
    *,
    tax: PersonaTaxonomy | None = None,
    tag_provider: Any = "auto",
    source_engine: Engine | None = None,
    data_dir: Path | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Capture text signals (and LLM tags) of every post that still has its text, without
    building traits. Runs daily between monthly builds: the source deletes text after 28 days."""
    tax = tax or load_personas()
    soc = load_social()
    on = today()
    with sf() as s:
        imdb = imdb_truths(s)
    if progress:
        progress(0.05, f"loading data as of {on}")
    with read_only(source_engine or sf.kw["bind"]) as conn:
        data = load_all(conn, tax, soc, on, imdb)
    tp = resolve_provider(tax, "persona_tags") if tag_provider == "auto" else tag_provider
    ddir = data_dir or _data_dir()
    tagger = Tagger(tp, ddir / "post_tags.jsonl", tax, sf) if tp is not None else None
    prep = prepare(data, tax, soc, list(tax.enabled), tagger, progress, cap.load_stored(sf))
    saved = cap.save(sf, data.posts, prep.bursts, cap.extractor_hash(tax, soc))
    if progress:
        progress(1.0, f"captured {saved} posts")
    return {"saved": saved, **prep.capture_stats, "llm_tagger": prep.tag_stats}


def last_capture(s: Session) -> datetime | None:
    return s.scalar(select(func.max(PersonaPostSignal.captured_at)))


def traits_before(
    sf: sessionmaker[Session],
    persona_id: str,
    before: date,
    *,
    tax: PersonaTaxonomy | None = None,
    source_engine: Engine | None = None,
) -> dict[str, Any]:
    """The persona's traits from only what was released / posted before `before` (P25 fits on
    past films with this). Nothing is stored; no LLM is called (keyword tags stand in)."""
    tax = tax or load_personas()
    soc = load_social()
    persona = tax.persona(persona_id)
    with sf() as s:
        imdb = imdb_truths(s)
    with read_only(source_engine or sf.kw["bind"]) as conn:
        data = load_all(conn, tax, soc, before, imdb)
    prep = prepare(data, tax, soc, [persona], None, stored=cap.load_stored(sf))
    history = pf.load(sf, tax, before, source_engine=source_engine)
    return persona_traits(prep, tax, persona, history)


# --------------------------------------------------------------------------------------------
# Scheduler + job
# --------------------------------------------------------------------------------------------
def active_job(s: Session) -> Job | None:
    return s.scalars(
        select(Job).where(Job.kind == JOB_KIND, Job.status.in_(("queued", "running"))).limit(1)
    ).first()


def queue_job(
    s: Session,
    personas: list[str],
    *,
    as_of: date | None,
    force: bool,
    reason: str,
    capture_only: bool = False,
) -> Job:
    from amm.pipeline.queue import emit

    label = (
        "Persona text-signal capture and track record"
        if capture_only
        else "Persona rebuild: " + ", ".join(personas)
    )
    job = Job(
        movie_id=None,
        kind=JOB_KIND,
        status="queued",
        priority=-1,
        params={
            "personas": personas,
            "as_of": as_of.isoformat() if as_of else None,
            "force": force,
            "label": label,
            "capture_only": capture_only,
            "stages": [],
        },
    )
    s.add(job)
    s.flush()
    emit(s, job.id, f"Queued {label} ({reason})", kind="job", data={"status": "queued"})
    return job


def schedule(sf: sessionmaker[Session], on: date | None = None) -> dict[str, Any]:
    """Queue one rebuild job for the enabled personas that are stale; nothing when all are
    current or a rebuild job is already queued / running."""
    tax = load_personas()
    on = on or today()
    stale: list[dict[str, str]] = []
    fresh: list[dict[str, str]] = []
    with sf.begin() as s:
        for p in tax.enabled:
            need, why = needs_rebuild(s, p.id, on)
            (stale if need else fresh).append({"persona": p.id, "reason": why})
        last = last_capture(s)
        capture_due = last is None or datetime.now(UTC) - last >= timedelta(
            hours=tax.capture.every_hours
        )
        base = {"stale": stale, "fresh": fresh, "last_capture": last.isoformat() if last else None}
        if not stale and not capture_due:
            return {"queued": None, **base}
        existing = active_job(s)
        if existing is not None:
            return {"queued": None, "active_job": existing.id, **base}
        if stale:  # a rebuild captures too
            job = queue_job(
                s, [x["persona"] for x in stale], as_of=None, force=False, reason="monthly schedule"
            )
            return {"queued": job.id, "capture": False, **base}
        job = queue_job(
            s,
            [],
            as_of=None,
            force=False,
            reason="post text is deleted at the source after 28 days",
            capture_only=True,
        )
        return {"queued": job.id, "capture": True, **base}


def run_job(
    sf: sessionmaker[Session], job_id: int, worker_id: str, heartbeat_s: float = 2.0
) -> str:
    """Run a claimed persona_rebuild job: progress, events and a heartbeat like a stage job."""
    from amm.pipeline.queue import emit, now

    with sf() as s:
        job = s.get(Job, job_id)
        assert job is not None
        params = dict(job.params)
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(heartbeat_s):
            with sf.begin() as s:
                j = s.get(Job, job_id)
                if j is None or j.worker_id != worker_id:
                    return
                j.heartbeat_at = now()

    hb = threading.Thread(target=beat, daemon=True, name=f"persona-hb-{job_id}")
    hb.start()

    def progress(frac: float, msg: str) -> None:
        with sf.begin() as s:
            j = s.get(Job, job_id)
            if j is not None:
                j.progress, j.heartbeat_at = frac, now()
                emit(s, job_id, msg, data={"progress": round(frac, 3)})

    as_of = date.fromisoformat(params["as_of"]) if params.get("as_of") else None
    results: list[BuildResult] = []
    error = None
    captured: dict[str, Any] | None = None
    tracked: dict[str, Any] | None = None
    learned: dict[str, Any] | None = None
    try:  # first, so that this build's predictions already use what was learned
        from amm.services import whistle_fit as wf
        from amm.services.persona_rating import Lens

        learned = wf.learn(Lens(sf))
        with sf.begin() as s:
            emit(s, job_id, f"Learning from Whistle: {learned['why']}")
    except Exception as exc:  # the version in use stays; the build does not depend on it
        log.exception("learning in job %s failed", job_id)
        with sf.begin() as s:
            msg = f"Learning from Whistle failed: {type(exc).__name__}: {exc}"[:300]
            emit(s, job_id, msg, level="warning")
    try:
        if params.get("capture_only"):
            captured = capture(sf, progress=progress)
        else:
            results = rebuild(
                sf,
                persona=params.get("personas") or None,
                as_of=as_of,
                force=bool(params.get("force")),
                job_id=job_id,
                progress=progress,
            )
    except Exception as exc:
        log.exception("persona job %s failed", job_id)
        error = f"{type(exc).__name__}: {exc}"
    try:  # also after a failed build: films come out whether or not it worked
        from amm.services import persona_forward as fw

        tracked = fw.track(sf, tax=load_personas(), progress=progress)
        with sf.begin() as s:
            for a in tracked["alerts"]:
                emit(s, job_id, f"Track record: {a}", level="warning")
    except Exception as exc:
        log.exception("track record in job %s failed", job_id)
        error = "; ".join(x for x in (error, f"track record: {type(exc).__name__}: {exc}") if x)
    try:  # last, on the ratings of the personas just built
        from amm.services.watched_learning import learn_safely

        lessons = learn_safely(sf)
        with sf.begin() as s:
            why = lessons["why"] if lessons else "failed, see the worker log"
            emit(s, job_id, f"Learning from watched films: {why}")
    finally:
        stop.set()
    failed = [r for r in results if r.status == "failed"]
    with sf.begin() as s:
        j = s.get(Job, job_id)
        assert j is not None
        if j.worker_id != worker_id or j.status != "running":
            return "lost"
        summary = (
            f"captured text signals of {captured['saved']} posts "
            f"({captured['llm_tagger'].get('tagged_now', 0)} newly LLM-tagged)"
            if captured is not None
            else "; ".join(f"{r.persona_id} {r.status} {r.version or ''}".strip() for r in results)
        )
        if tracked is not None:
            summary += f"; {tracked['summary']}"
        if learned is not None and learned["status"] in ("adopted", "kept"):
            summary += f"; calibration {learned['status']}"
        if error or failed:
            j.status, j.error = (
                "failed",
                error or "; ".join(f"{r.persona_id}: {r.reason}" for r in failed),
            )
            emit(
                s,
                job_id,
                f"Job failed ({j.error})",
                kind="job",
                level="error",
                data={"status": "failed", "results": [r.to_json() for r in results]},
            )
        else:
            j.status, j.progress, j.error = "done", 1.0, None
            emit(
                s,
                job_id,
                f"Job complete: {summary}",
                kind="job",
                data={"status": "done", "results": [r.to_json() for r in results]},
            )
        j.finished_at = now()
        return j.status


def wait_reason(sf: sessionmaker[Session]) -> str | None:
    """Why scheduled persona work should wait: a rebuild takes minutes and the worker runs one
    job at a time, so it must not hold up a film, least of all the first one."""
    with sf() as s:
        if s.scalar(select(Movie.id).limit(1)) is None:
            return "no film yet"
        busy = select(Job.id).where(
            Job.movie_id.is_not(None), Job.status.in_(("queued", "running"))
        )
        return "a film is being analysed" if s.scalar(busy.limit(1)) is not None else None


class DailyScheduler:
    """Runs `schedule()` shortly after start-up and then every `interval_s` (a daemon thread).
    It waits for films (`wait_reason`), looking again every `retry_s`, for a day at most: the source
    deletes post text after 28 days."""

    def __init__(
        self,
        sf_factory: Callable[[], sessionmaker[Session]],
        interval_s: float = 86400,
        delay_s: float = 5.0,
        retry_s: float = 300,
    ):
        self.sf_factory = sf_factory
        self.retry_s = retry_s
        self.interval_s = interval_s
        self.delay_s = delay_s
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True, name="persona-scheduler")
        self.thread.start()

    def _loop(self) -> None:
        if self.stop.wait(self.delay_s):
            return
        while True:
            try:  # the site's scores change daily; without it the stored ones stay in use
                whistle.sync(self.sf_factory())
            except whistle.FeedError as exc:
                log.info("%s", exc)
            except Exception:
                log.exception("Whistle sync failed")
            try:
                training_data.observe_feedback(self.sf_factory())
            except Exception:
                log.exception("keeping the audience feedback failed")
            from amm.services.watched_learning import learn_safely

            learn_safely(self.sf_factory())
            if not self._wait_for_films():
                return
            try:
                res = schedule(self.sf_factory())
                if res.get("queued"):
                    log.info(
                        "persona scheduler queued job %s for %s",
                        res["queued"],
                        [x["persona"] for x in res["stale"]],
                    )
            except Exception:
                log.exception("persona scheduler check failed")
            if self.stop.wait(self.interval_s):
                return

    def _wait_for_films(self) -> bool:
        """False when the app is shutting down."""
        waited = 0.0
        while not self.stop.is_set():
            try:
                why = wait_reason(self.sf_factory())
            except Exception:
                log.exception("persona scheduler could not read the queue")
                return True
            if why is None or (why != "no film yet" and waited >= 86400):
                return True
            if waited == 0:
                log.info("persona work waits: %s", why)
            waited += self.retry_s
            self.stop.wait(self.retry_s)
        return False

    def shutdown(self) -> None:
        self.stop.set()


# --------------------------------------------------------------------------------------------
# Views (API / CLI)
# --------------------------------------------------------------------------------------------
def version_summary(v: PersonaVersion) -> dict[str, Any]:
    t = v.traits or {}
    return {
        "id": v.id,
        "persona_id": v.persona_id,
        "version": v.version,
        "status": v.status,
        "as_of": v.as_of.isoformat(),
        "window_start": v.window_start.isoformat(),
        "window_end": v.window_end.isoformat(),
        "built_at": v.built_at.isoformat() if v.built_at else None,
        "taxonomy_version": v.taxonomy_version,
        "input_hashes": v.input_hashes,
        "diff": v.diff,
        "error": v.error,
        "job_id": v.job_id,
        "headline": {
            "rated_films": (v.coverage or {}).get("rated_films"),
            "genuine_opinion_posts": (v.coverage or {}).get("genuine_opinion_posts"),
            "rating_base": t.get("base", {}).get("rating", {}).get("weighted"),
            "hit_rate": t.get("base", {}).get("hit", {}).get("weighted"),
            "top_like": next(iter(t.get("likes", {}).get("rating", [])), None),
            "top_hero": next(
                (h["name"] for h in t.get("people", {}).get("heroes", {}).get("top", [])), None
            ),
            "summary": t.get("profile", {}).get("summary"),
        },
    }


def segment_view(traits: dict[str, Any], segment: str) -> dict[str, Any]:
    seg = traits.get("segments", {}).get(segment)
    if seg is None:
        raise KeyError(segment)
    return {k: v for k, v in seg.items() if k != "heroes_index"}


def public_traits(traits: dict[str, Any]) -> dict[str, Any]:
    """Traits for the API, without the lookup tables only the persona rating reads."""
    out = dict(traits)
    out["people"] = {
        k: {a: b for a, b in t.items() if a != "index"} for k, t in traits.get("people", {}).items()
    }
    out["segments"] = {k: segment_view(traits, k) for k in traits.get("segments", {})}
    if ib := traits.get("image_break"):
        out["image_break"] = {k: v for k, v in ib.items() if k != "index"}
    if fb := traits.get("fanbase"):
        out["fanbase"] = {k: v for k, v in fb.items() if k != "index"}
    if cl := traits.get("cross_language"):
        rows = [{k: v for k, v in r.items() if k != "by_entity"} for r in cl["languages"]]
        out["cross_language"] = {**cl, "languages": rows}
    return out
