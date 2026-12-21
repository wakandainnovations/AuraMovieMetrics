"""Social validation stages (P18, PLAN.md §7).

* `social_link` (io): matches the movie to AuraSocialMediaService's `tracked_releases` /
  `managed_entities`, reads that film's posts, sentiment labels, videos and aspect summaries
  (read-only), links each post to the film, its segments, songs, scenes, characters and lines
  (services/social_link.py), asks the LLM about ambiguous ones (cached, cost-capped, optional),
  and stores snapshots in `social_posts` + `social_links`.
* `social_validation` (cpu): reception per target (services/social_reception.py), predicted vs
  observed per level (services/social_compare.py), `validation_results` rows and
  `social/validation.json` for the Validation page.

Social data keeps arriving after a film is analysed: `amm validate link <id>` (or the Validation
page's Refresh) re-runs both with `force`.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from amm.db.models import (
    Character,
    Credit,
    Movie,
    MovieScorecard,
    Person,
    Scene,
    Shot,
    SocialLink,
    SocialPost,
    Song,
    Utterance,
    ValidationResult,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.stages import _llm

LINKS_JSON = "social/links.json"
VALIDATION_JSON = "social/validation.json"
PURPOSE = "social_link"
SOCIAL_VERSION = "1"


class SocialLinkConfig(_llm.LLMStageConfig):
    source_schema: str | None = None  # override social.yaml source.schema (tests: a fixture schema)
    disambiguate: bool = True  # ask the LLM about ambiguous posts (when a provider is available)


class SocialValidationConfig(StageConfig):
    pass


class _Answer(BaseModel):
    post: int
    choice: str | None = None
    confidence: float = Field(ge=0, le=1)
    reason: str = ""


class _Answers(BaseModel):
    answers: list[_Answer]


ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "post": {"type": "integer"},
                    "choice": {"type": ["string", "null"]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["post", "choice", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}


def taxonomy(schema: str | None = None) -> Any:
    from amm.taxonomy.social import load_social

    tax = load_social()
    if schema:
        tax = tax.model_copy(update={"source": tax.source.model_copy(update={"schema_": schema})})
    return tax


def _types(raw: list[Any] | None) -> list[str]:
    out = []
    for t in raw or []:
        if isinstance(t, dict) and t.get("type"):
            out.append(str(t["type"]))
    return out


def _json(path: Path) -> dict[str, Any]:
    try:
        doc: dict[str, Any] = json.loads(path.read_text())
        return doc
    except (OSError, json.JSONDecodeError):
        return {}


def _date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------------------------
# The film's targets (shared by both stages)
# --------------------------------------------------------------------------------------------
def load_film(ctx: StageContext, tax: Any, release: date | None) -> Any:
    from amm.services import social_link as sl

    mid = ctx.movie.id
    summary = _json(ctx.path("audience/summary.json"))
    vc = tax.link.visual_cues
    with ctx.db() as s:
        movie = s.get(Movie, mid)
        story = dict((movie.story if movie else None) or {})
        scenes_rows = list(
            s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
        )
        sat: dict[int, tuple[float, float]] = {}
        for sh in s.scalars(select(Shot).where(Shot.movie_id == mid)):
            c = (sh.cinematography or {}).get("color") or {}
            if isinstance(c.get("saturation"), (int, float)):
                d = max(0.1, float(sh.end_s) - float(sh.start_s))
                sat[int(sh.id)] = (float(c["saturation"]), d)
        lines_by_scene: dict[int, list[str]] = {}
        utts = list(
            s.scalars(
                select(Utterance).where(Utterance.movie_id == mid).order_by(Utterance.start_s)
            )
        )
        scene_spans = [(r.id, float(r.start_s), float(r.end_s)) for r in scenes_rows]

        def scene_at(t: float) -> int | None:
            for sid, a, b in scene_spans:
                if a <= t < b:
                    return sid
            return None

        dl_lines: list[sl.LineT] = []
        for u in utts:
            if u.kind != "dialogue":
                continue
            sid = scene_at(float(u.start_s))
            if sid is not None and u.text_en:
                lines_by_scene.setdefault(sid, []).append(u.text_en)
            kinds = (u.impact or {}).get("kinds") or {}
            imp = max(
                [float(v) for v in kinds.values() if isinstance(v, (int, float))], default=0.0
            )
            if imp >= tax.link.dialogue.min_impact:
                texts = [x for x in (u.text_original, u.text_roman, u.text_en) if x]
                dl_lines.append(sl.LineT(u.id, float(u.start_s), sid, texts, imp))
        dl_lines.sort(key=lambda x: -x.impact)
        dl_lines = dl_lines[: tax.link.dialogue.max_lines]

        scenes: list[sl.SceneT] = []
        for r in scenes_rows:
            vis: list[str] = []
            sv = [sat[x] for x in (r.shot_ids or []) if x in sat]
            if sv:
                m = sum(a * d for a, d in sv) / sum(d for _, d in sv)
                if m <= vc.bw_saturation_max:
                    vis.append(vc.bw_words)
            if r.time_of_day:
                vis.append(str(r.time_of_day))
            summary_txt = r.summary or (r.llm_analysis or {}).get("summary")
            scenes.append(
                sl.SceneT(
                    id=r.id,
                    idx=int(r.idx),
                    start=float(r.start_s),
                    end=float(r.end_s),
                    summary=summary_txt,
                    types=_types(r.scene_types),
                    location=r.location,
                    visual=vis,
                    lines=lines_by_scene.get(r.id, [])[:8],
                    region=r.region,
                )
            )
        songs: list[sl.SongT] = []
        for g in s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s)):
            ly = g.lyrics or {}
            lines = [
                sl.LyricLine(
                    t=max(0.0, float(ln.get("start_s", g.start_s)) - float(g.start_s)),
                    text=str(ln.get("text") or ""),
                    roman=ln.get("roman"),
                    en=ln.get("en"),
                )
                for ln in (ly.get("lines") or [])
                if ln.get("text")
            ]
            hook = (ly.get("lyric_hook") or {}) if isinstance(ly.get("lyric_hook"), dict) else {}
            alt = [x for x in ((ly.get("analysis") or {}).get("title"),) if x and x != g.title]
            songs.append(
                sl.SongT(
                    id=g.id,
                    idx=int(g.idx if g.idx is not None else len(songs)),
                    start=float(g.start_s),
                    end=float(g.end_s),
                    title=g.title,
                    alt_titles=alt,
                    hook=hook.get("roman") or hook.get("text"),
                    lines=lines,
                )
            )
        people = {p.id: p for p in s.scalars(select(Person))}
        credit_char: dict[int, str] = {}
        for c in s.scalars(
            select(Credit).where(Credit.movie_id == mid, Credit.person_id.is_not(None))
        ):
            if c.character and c.person_id is not None:
                credit_char.setdefault(int(c.person_id), c.character)
        chars: list[sl.CharT] = []
        for c in s.scalars(select(Character).where(Character.movie_id == mid)):
            person = people.get(c.person_id) if c.person_id else None
            aliases = []
            if person is not None:
                aliases += [
                    a for a in ((person.data or {}).get("aliases") or []) if isinstance(a, str)
                ]
                if person.original_name:
                    aliases.append(person.original_name)
            name = c.character_name or (credit_char.get(int(c.person_id)) if c.person_id else None)
            chars.append(
                sl.CharT(
                    id=c.id,
                    name=name,
                    actor=person.name if person else None,
                    role=c.story_role,
                    lead_rank=c.lead_rank,
                    aliases=aliases[:6],
                )
            )
        title_terms = [
            x
            for x in (movie.title if movie else None, movie.original_title if movie else None)
            if x
        ]
    # segments
    from amm.services.social_segments import build_segments

    interval = (summary.get("film") or {}).get("interval_reset_s")
    segments = build_segments(scenes, songs, story, interval, float(ctx.movie.duration_s or 0), tax)
    return sl.Film(
        title=ctx.movie.title,
        release_date=release,
        songs=songs,
        scenes=scenes,
        characters=chars,
        lines=dl_lines,
        segments=segments,
        title_terms=title_terms,
    )


# --------------------------------------------------------------------------------------------
# social_link
# --------------------------------------------------------------------------------------------
@register
class SocialLinkStage(Stage):
    name = "social_link"
    version = SOCIAL_VERSION
    depends_on = ("movie_scorecard",)
    resource = "io"
    config_model = SocialLinkConfig
    label = "Social links"
    description = (
        "Match the film in AuraSocialMediaService and link its posts to songs, scenes, characters"
    )

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.social import social_hash

        return {**_llm.fingerprint("social_link", taxonomies=False), "social": social_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services import social_link as sl
        from amm.services import social_source as ss

        cfg: SocialLinkConfig = ctx.config
        tax = taxonomy(cfg.source_schema)
        mid = ctx.movie.id
        ctx.progress(0.02, "matching the film")
        with ctx.db() as s:
            movie = s.get(Movie, mid)
            assert movie is not None
            prev = dict(movie.social or {})
            title, orig, year, tmdb_id = (
                movie.title,
                movie.original_title,
                movie.year,
                movie.tmdb_id,
            )
            tmdb_title = (movie.tmdb or {}).get("title")
        with ctx.db() as s:
            s.execute(text("SET TRANSACTION READ ONLY"))
            conn = s.connection()
            if prev.get("manual"):  # picked (or cleared) by hand: keep it
                match = prev.get("match")
                cands = prev.get("candidates") or ([match] if match else [])
            else:
                matches = ss.release_candidates(
                    conn,
                    tax,
                    title=tmdb_title or title,
                    original_title=orig,
                    year=year,
                    tmdb_id=tmdb_id,
                )
                cands = [c.to_json() for c in matches]
                top = matches[0] if matches else None
                best = top if top and top.confidence >= tax.match.auto_accept else None
                match = best.to_json() if best else None
            if match is None:
                status = "unmatched" if prev.get("manual") else "candidates" if cands else "none"
                social = {
                    "status": status,
                    "match": None,
                    "candidates": cands,
                    "manual": bool(prev.get("manual")),
                    "checked_at": datetime.now().isoformat(timespec="seconds"),
                }
            else:
                ctx.progress(0.1, f"reading posts for “{match['entity_name']}”")
                corpus = ss.load_corpus(
                    conn,
                    tax,
                    entity_name=match["entity_name"],
                    managed_entity_id=match.get("managed_entity_id"),
                    release_date=_date(match.get("release_date")),
                )
        if match is None:
            with ctx.db() as s:
                m = s.get(Movie, mid)
                if m is not None:
                    m.social = social
                s.execute(delete(SocialLink).where(SocialLink.movie_id == mid))
                s.execute(delete(SocialPost).where(SocialPost.movie_id == mid))
            ctx.log(
                f"no tracked release matches “{title}” ({len(cands)} weak candidate(s))", "warning"
            )
            with ctx.atomic(LINKS_JSON) as tmp:
                Path(tmp).write_text(json.dumps({"available": False, "social": social}))
            return {"files": [LINKS_JSON], "available": False, "metrics": {"posts": 0, "links": 0}}

        release = _date(match.get("release_date"))
        ctx.progress(0.25, "preparing posts and targets")
        film = load_film(ctx, tax, release)
        posts = sl.prepare_posts(corpus.posts, tax)
        polarity = self._feedback_polarity(posts)
        by_mention = {p.mention_id: p for p in posts if p.mention_id is not None}
        found: dict[int, int] = {}
        mention_feedback: dict[int, list[str]] = {}
        for fb in corpus.feedback:
            n = 0
            for m_id in fb.sample_mention_ids:
                if m_id in by_mention:
                    n += 1
                    mention_feedback.setdefault(m_id, []).append(
                        f"{tax.source.feedback.table}:{fb.id}"
                    )
            found[fb.id] = n
        posts += sl.video_posts(corpus.videos, tax)
        posts += sl.feedback_posts(corpus.feedback, tax, polarity, found)
        vmap = sl.match_videos(corpus.videos, film, tax)
        ctx.progress(0.4, f"linking {len(posts)} posts")
        embedder = sl.make_embedder(tax) if any(p.text for p in posts) else None
        links, amb, lstats = sl.link_posts(
            posts, film, tax, video_map=vmap, embedder=embedder, mention_feedback=mention_feedback
        )
        ctx.check_cancelled()
        post_by_key = {p.key: p for p in posts}
        llm_stats: dict[str, Any] = {"asked": 0, "decided": 0, "skipped": len(amb)}
        if amb and cfg.disambiguate and _llm.resolve(cfg.provider) != "none":
            ctx.progress(0.6, f"asking the LLM about {len(amb)} ambiguous post(s)")
            add, drop, llm_stats = sl.resolve_ambiguous(
                amb, post_by_key, film, tax, self._asker(ctx, cfg, tax)
            )
            if drop:
                gone = {(x.post_key, x.target_type, x.target_key) for x in drop}
                keep_keys = {(x.post_key, x.target_type, x.target_key) for x in add}
                links = [
                    x
                    for x in links
                    if (x.post_key, x.target_type, x.target_key) not in gone - keep_keys
                ]
                links = sl.dedupe(links + add, tax)
        ctx.progress(0.8, "storing links")
        self._store(ctx, posts, links, tax)
        social = {
            "status": "linked",
            "match": match,
            "candidates": cands,
            "manual": bool(prev.get("manual")),
            "linked_at": datetime.now().isoformat(timespec="seconds"),
            "corpus": corpus.stats,
        }
        with ctx.db() as s:
            m = s.get(Movie, mid)
            if m is not None:
                m.social = social
        by_type = Counter(x.target_type for x in links)
        doc = {
            "available": True,
            "version": SOCIAL_VERSION,
            "taxonomy": tax.version,
            "social": social,
            "videos": vmap,
            "segments": {
                k: {"label": v.label, "start": v.start, "end": v.end, "scenes": v.scene_ids}
                for k, v in film.segments.items()
            },
            "stats": {
                **lstats,
                "llm": {**llm_stats, "cost_usd": round(getattr(self, "_cost", 0.0), 4)},
                "posts": len(posts),
                "links": len(links),
                "by_type": dict(by_type),
                "embedder": getattr(embedder, "name", None),
            },
        }
        with ctx.atomic(LINKS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":"), default=str))
        songs_linked = len({x.target_key for x in links if x.target_type == "song"})
        scenes_linked = len({x.target_key for x in links if x.target_type == "scene"})
        ctx.log(
            f"“{match['entity_name']}”: {len(posts)} posts "
            f"({corpus.stats.get('labelled')} labelled, "
            f"{corpus.stats.get('with_text')} with text), {len(links)} links: "
            + ", ".join(f"{k} {v}" for k, v in by_type.most_common())
            + f"; {songs_linked} songs and {scenes_linked} scenes linked; "
            f"LLM decided {llm_stats.get('decided', 0)}/{llm_stats.get('asked', 0)}"
        )
        return {
            "files": [LINKS_JSON],
            "available": True,
            "links_json": LINKS_JSON,
            "metrics": {
                "posts": len(posts),
                "links": len(links),
                "songs_linked": songs_linked,
                "scenes_linked": scenes_linked,
                "by_type": dict(by_type),
                "ambiguous": len(amb),
                "llm_decided": llm_stats.get("decided", 0),
            },
        }

    @staticmethod
    def _feedback_polarity(posts: list[Any]) -> dict[str, float]:
        """A feedback row counts at the film's mean positive / negative analyser polarity."""
        pos = [p.polarity for p in posts if p.polarity is not None and p.polarity > 0.15]
        neg = [p.polarity for p in posts if p.polarity is not None and p.polarity < -0.15]
        return {
            "liked": round(sum(pos) / len(pos), 3) if pos else 0.85,
            "disliked": round(sum(neg) / len(neg), 3) if neg else -0.65,
        }

    def _asker(self, ctx: StageContext, cfg: SocialLinkConfig, tax: Any) -> Any:
        from amm.llm.provider import LLMError, call_json, purpose_config

        prompt = _llm.prompt("social_link")
        try:
            provider = _llm.make_provider(cfg, PURPOSE)
        except Exception as exc:
            ctx.log(f"no LLM for disambiguation: {exc}", "warning")
            return None
        pc = purpose_config(PURPOSE)
        budget = _llm.budget(ctx)
        system = prompt.render_system()
        self._cost = 0.0

        def ask(film_title: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            if self._cost >= tax.link.llm.max_usd:
                return []
            blocks = []
            for it in items:
                cands = "\n".join(f"  - {c['id']}: {c['what']}" for c in it["candidates"])
                blocks.append(f"POST {it['post']}: {it['text']}\nCANDIDATES:\n{cands}")
            user = prompt.render_user(film=film_title, posts="\n\n".join(blocks))
            try:
                res = call_json(
                    provider,
                    system,
                    user,
                    ANSWER_SCHEMA,
                    max_tokens=int(pc.get("max_tokens", 4000)),
                    effort=pc.get("effort"),
                    cache_dir=_llm.cache_dir(ctx, PURPOSE),
                    purpose=prompt.tag,
                    movie_id=ctx.movie.id,
                    sessions=ctx._sessions,
                    model_cls=_Answers,
                    budget=budget,
                    stage=self.name,
                )
            except LLMError as exc:
                ctx.log(f"LLM disambiguation stopped: {exc}", "warning")
                self._cost = tax.link.llm.max_usd  # no further calls this run
                return []
            self._cost += res.cost_usd
            return [a.model_dump() for a in _Answers.model_validate(res.data).answers]

        return ask

    def _store(self, ctx: StageContext, posts: list[Any], links: list[Any], tax: Any) -> None:
        mid = ctx.movie.id
        used = {lk.post_key for lk in links}
        with ctx.db() as s:
            s.execute(delete(SocialLink).where(SocialLink.movie_id == mid))
            s.execute(delete(SocialPost).where(SocialPost.movie_id == mid))
            ids: dict[str, int] = {}
            rows = []
            for p in posts:
                if p.key not in used:
                    continue
                rows.append(
                    SocialPost(
                        movie_id=mid,
                        source_table=p.source_table,
                        source_post_id=p.post_id[:160],
                        platform=p.platform,
                        kind=p.kind,
                        posted_at=p.posted_at,
                        text=(p.text or None) and p.text[:2000],
                        author=p.author,
                        permalink=p.permalink,
                        language=p.language,
                        intent=p.intent,
                        aspect=p.aspect,
                        weight=p.weight,
                        eng_weight=p.eng_weight,
                        engagement=p.engagement,
                        sentiment=p.sentiment,
                        emotions=p.emotions,
                        data={
                            **p.data,
                            **(
                                {"video_id": p.video_id, "video_title": p.video_title}
                                if p.video_id
                                else {}
                            ),
                            **({"mention_id": p.mention_id} if p.mention_id else {}),
                        },
                    )
                )
            s.add_all(rows)
            s.flush()
            for r in rows:
                ids[f"{r.source_table}:{r.source_post_id}"] = r.id
            s.add_all(
                SocialLink(
                    movie_id=mid,
                    post_id=ids.get(lk.post_key),
                    source_table=lk.post_key.split(":", 1)[0],
                    source_post_id=lk.post_key.split(":", 1)[1][:160],
                    target_type=lk.target_type,
                    target_id=lk.target_id,
                    target_key=lk.target_key,
                    link_method=lk.method,
                    confidence=lk.confidence,
                    sentiment=lk.sentiment or {},
                    evidence=lk.evidence,
                )
                for lk in links
            )


# --------------------------------------------------------------------------------------------
# social_validation
# --------------------------------------------------------------------------------------------
@register
class SocialValidationStage(Stage):
    name = "social_validation"
    version = SOCIAL_VERSION
    depends_on = ("social_link",)
    resource = "cpu"
    config_model = SocialValidationConfig
    label = "Social validation"
    description = "Reception per song, scene and character; predicted vs observed rank correlation"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.social import social_hash

        return {"social": social_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services import social_compare as sc
        from amm.services import social_reception as sr
        from amm.services.tuning import active_version

        tax = taxonomy()  # reads only our own tables
        mid = ctx.movie.id
        links_doc = _json(ctx.path(LINKS_JSON))
        if not links_doc.get("available"):
            with ctx.db() as s:
                s.execute(delete(ValidationResult).where(ValidationResult.movie_id == mid))
            with ctx.atomic(VALIDATION_JSON) as tmp:
                Path(tmp).write_text(json.dumps({"available": False}))
            ctx.log("no social data for this film: nothing to validate", "warning")
            return {"files": [VALIDATION_JSON], "available": False, "metrics": {}}
        release = _date((links_doc.get("social") or {}).get("match", {}).get("release_date"))
        ctx.progress(0.1, "loading links")
        posts, links = load_links(ctx, mid)
        film = load_film(ctx, tax, release)
        targets, labels = target_index(film)
        ctx.progress(0.3, "reception per target")
        rec = sr.aggregate(links, posts, tax, release, labels)
        for r in rec.values():
            r["samples"] = sr.samples(links, posts, (r["type"], r["key"]), tax.compare.sample_posts)
            info = targets.get((r["type"], r["key"]))
            if info is not None:
                r["start_s"], r["end_s"], r["id"] = info.start_s, info.end_s, info.id
        ctx.progress(0.6, "predicted vs observed")
        preds = self._predictions(ctx, film, tax, targets)
        model_version = (
            "+".join(
                f"{k}:{v}"
                for k in ("scene_emotion", "audience_stimulus")
                if (v := active_version(k))
            )
            or "baseline"
        )
        levels: list[dict[str, Any]] = []
        for level, metrics in tax.compare.levels.items():
            for m in metrics:
                fn = sc.PREDICTORS.get(m.predicted)
                if fn is None:
                    continue
                pv = fn(preds)
                if not pv:
                    levels.append(
                        {
                            "level": level,
                            "metric": m.metric,
                            "observed": m.observed,
                            "predictor": m.predicted,
                            "points": [],
                            "stats": {"n": 0, "note": "no predictions at this level"},
                            "misses": [],
                        }
                    )
                    continue
                res = sc.compare_level(level, m.metric, m.observed, pv, rec, targets, tax)
                res["predictor"] = m.predicted
                for ms in res.get("misses") or []:
                    ms["samples"] = rec.get(f"{ms['type']}:{ms['key']}", {}).get("samples", [])
                levels.append(res)
        with ctx.db() as s:
            s.execute(delete(ValidationResult).where(ValidationResult.movie_id == mid))
            for lv in levels:
                for pt in lv["points"]:
                    s.add(
                        ValidationResult(
                            movie_id=mid,
                            target_type=pt["type"],
                            target_id=pt.get("id"),
                            target_key=pt["key"],
                            label=pt.get("label"),
                            metric=lv["metric"],
                            predicted=pt["predicted"],
                            observed=pt["observed"],
                            n_posts=pt["n_posts"],
                            details={
                                "predictor": lv["predictor"],
                                "observed": lv["observed"],
                                **{k: pt.get(k) for k in ("rank_pred", "rank_obs", "miss")},
                            },
                            model_version=model_version,
                        )
                    )
        film_rec = rec.get("movie:film", {})
        doc = {
            "available": True,
            "version": SOCIAL_VERSION,
            "model_version": model_version,
            "release_date": release.isoformat() if release else None,
            "match": (links_doc.get("social") or {}).get("match"),
            "film": film_rec,
            "reception": rec,
            "levels": levels,
            "segments": links_doc.get("segments"),
            "videos": links_doc.get("videos"),
            "link_stats": links_doc.get("stats"),
        }
        with ctx.atomic(VALIDATION_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":"), default=str))
        summ = {
            f"{lv['level']}.{lv['metric']}": (lv.get("stats") or {}).get("spearman")
            for lv in levels
        }
        ctx.log(
            f"film approval {film_rec.get('sentiment', {}).get('approval_raw')}, README score "
            f"{film_rec.get('sentiment', {}).get('readme_score')}; Spearman "
            + ", ".join(f"{k} {v}" for k, v in summ.items() if v is not None)
        )
        return {
            "files": [VALIDATION_JSON],
            "available": True,
            "validation_json": VALIDATION_JSON,
            "metrics": {
                "readme_score": film_rec.get("sentiment", {}).get("readme_score"),
                "approval": film_rec.get("sentiment", {}).get("approval_raw"),
                "spearman": summ,
                "targets": len(rec),
            },
        }

    def _predictions(self, ctx: StageContext, film: Any, tax: Any, targets: dict[Any, Any]) -> Any:
        from amm.services import social_compare as sc

        mid = ctx.movie.id
        with ctx.db() as s:
            scenes = [
                {
                    "id": r.id,
                    "idx": r.idx,
                    "start": r.start_s,
                    "end": r.end_s,
                    "scores": r.scores or {},
                    "engagement": r.engagement or {},
                    "region": r.region,
                }
                for r in s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
            ]
            songs = [
                {
                    "id": r.id,
                    "idx": r.idx,
                    "start": r.start_s,
                    "end": r.end_s,
                    "title": r.title,
                    "scores": r.scores or {},
                }
                for r in s.scalars(select(Song).where(Song.movie_id == mid))
            ]
            card = s.scalars(
                select(MovieScorecard)
                .where(MovieScorecard.movie_id == mid)
                .order_by(MovieScorecard.id.desc())
            ).first()
            scorecard = dict(card.metrics or {}) if card else {}
            profiles = {
                int(c["id"]): c
                for c in (scorecard.get("characters") or [])
                if c.get("id") is not None
            }
            chars = [
                {
                    "id": c.id,
                    "screen_s": float(c.screen_time_s or 0),
                    "intensity": ((profiles.get(c.id) or {}).get("emotional_range") or {}).get(
                        "intensity"
                    ),
                }
                for c in s.scalars(select(Character).where(Character.movie_id == mid))
            ]
        segs = {
            k: {"label": v.label, "start": v.start, "end": v.end, "scene_ids": v.scene_ids}
            for k, v in film.segments.items()
        }
        return sc.FilmPredictions(scenes, songs, chars, scorecard, segs, targets)


def load_links(ctx: StageContext, mid: int) -> tuple[dict[str, Any], list[Any]]:
    with ctx.db() as s:
        return read_links(s, mid)


def read_links(
    s: Session, mid: int, target: tuple[str, str] | None = None
) -> tuple[dict[str, Any], list[Any]]:
    """The stored posts and links of a film (or of one target) as linker objects."""
    from amm.services import social_link as sl

    posts: dict[str, Any] = {}
    links: list[Any] = []
    lq = select(SocialLink).where(SocialLink.movie_id == mid)
    pq = select(SocialPost).where(SocialPost.movie_id == mid)
    if target is not None:
        lq = lq.where(SocialLink.target_type == target[0], SocialLink.target_key == target[1])
        pq = pq.where(SocialPost.id.in_(lq.with_only_columns(SocialLink.post_id)))
    for p in s.scalars(pq):
        key = f"{p.source_table}:{p.source_post_id}"
        posts[key] = sl.Post(
            key=key,
            source_table=p.source_table,
            post_id=p.source_post_id,
            platform=p.platform,
            kind=p.kind,
            posted_at=p.posted_at,
            text=p.text or "",
            weight=float(p.weight),
            eng_weight=float(p.eng_weight),
            sentiment=p.sentiment or {},
            emotions=p.emotions or {},
            engagement=p.engagement or {},
            intent=p.intent,
            author=p.author,
            permalink=p.permalink,
            language=p.language,
            aspect=p.aspect,
            mention_id=(p.data or {}).get("mention_id"),
            video_id=(p.data or {}).get("video_id"),
            video_title=(p.data or {}).get("video_title"),
            data=p.data or {},
        )
    for r in s.scalars(lq):
        links.append(
            sl.Link(
                f"{r.source_table}:{r.source_post_id}",
                r.target_type,
                r.target_key or "",
                r.target_id,
                r.link_method or "",
                float(r.confidence),
                r.evidence or {},
                r.sentiment or None,
            )
        )
    return posts, links


def aspect_keys(tax: Any) -> list[str]:
    """Every aspect a post can link to (analyser aspect categories and feedback aspects)."""
    vals = [*tax.link.aspect_categories.values(), *tax.link.feedback.values()]
    return sorted({v.split(":", 1)[1] for v in vals if v.startswith("aspect:")})


def target_index(film: Any) -> tuple[dict[tuple[str, str], Any], dict[tuple[str, str], str]]:
    from amm.services.social_compare import TargetInfo

    t: dict[tuple[str, str], TargetInfo] = {
        ("movie", "film"): TargetInfo("movie", "film", None, film.title)
    }
    for s in film.scenes:
        top = s.types[0].replace("_", " ") if s.types else None
        t[("scene", str(s.id))] = TargetInfo(
            "scene",
            str(s.id),
            s.id,
            f"{s.label}{' · ' + top if top else ''}",
            s.start,
            s.end,
            s.idx,
        )
    for g in film.songs:
        t[("song", str(g.id))] = TargetInfo("song", str(g.id), g.id, g.label, g.start, g.end)
    for c in film.characters:
        t[("character", str(c.id))] = TargetInfo(
            "character", str(c.id), c.id, c.label + (f" ({c.actor})" if c.actor and c.name else "")
        )
    for k, seg in film.segments.items():
        sc_idx = next(
            (s.idx for s in film.scenes if seg.scene_ids and s.id == seg.scene_ids[0]), None
        )
        t[("segment", k)] = TargetInfo("segment", k, None, seg.label, seg.start, seg.end, sc_idx)
    for ln in film.lines:
        t[("utterance", str(ln.id))] = TargetInfo(
            "utterance", str(ln.id), ln.id, (ln.texts[-1] if ln.texts else "")[:80], ln.t, ln.t
        )
    for a in aspect_keys(taxonomy()):
        t[("aspect", a)] = TargetInfo("aspect", a, None, a.replace("_", " ").capitalize())
    return t, {k: v.label for k, v in t.items()}
