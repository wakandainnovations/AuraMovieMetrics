"""Read-only access to AuraSocialMediaService's tables in the shared `aura` DB (P18).

Everything runs in a `READ ONLY` transaction: these tables belong to another service and are
never written (CLAUDE.md). Table and column names come from `social.yaml` (validated as plain
identifiers) and are always schema-qualified, so a test can point `source.schema` at a fixture
schema. The column mapping is documented in docs/FEATURES.md "Social sources".

- `release_candidates`: our movie ↔ `tracked_releases` / `managed_entities` by TMDB id or a
  transliteration-folded title and the release year.
- `load_corpus`: one film's posts from every platform table (by `entity`), its AuraSentimentAnalyser
  labels and review aspects (`mentions` ↔ `mention_entities`), the Claude rescoring flags,
  its YouTube videos and its `film_audience_feedback` aspect summaries.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, text

from amm.services.social_text import fold_key, title_ratio, whole_ratio
from amm.taxonomy.social import SocialTaxonomy, ident


@contextmanager
def read_only(engine: Engine) -> Iterator[Connection]:
    """A connection in a READ ONLY transaction (writes raise), rolled back at the end."""
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        try:
            yield conn
        finally:
            conn.rollback()


def _t(tax: SocialTaxonomy, table: str) -> str:
    return f"{ident(tax.source.schema_)}.{ident(table)}"


def _exists(conn: Connection, tax: SocialTaxonomy, table: str) -> bool:
    return bool(
        conn.execute(
            text("SELECT to_regclass(:q) IS NOT NULL"),
            {"q": f"{tax.source.schema_}.{table}"},
        ).scalar()
    )


# --------------------------------------------------------------------------------------------
# Movie ↔ tracked_releases / managed_entities
# --------------------------------------------------------------------------------------------
@dataclass
class ReleaseCandidate:
    tracked_release_id: int | None
    managed_entity_id: int | None
    entity_name: str
    title: str
    original_title: str | None
    tmdb_id: int | None
    release_date: date | None
    language: str | None
    keywords: list[str]
    context_terms: list[str]
    confidence: float
    method: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "tracked_release_id": self.tracked_release_id,
            "managed_entity_id": self.managed_entity_id,
            "entity_name": self.entity_name,
            "title": self.title,
            "original_title": self.original_title,
            "tmdb_id": self.tmdb_id,
            "release_date": self.release_date.isoformat() if self.release_date else None,
            "language": self.language,
            "keywords": self.keywords,
            "context_terms": self.context_terms,
            "confidence": round(self.confidence, 3),
            "method": self.method,
            "evidence": self.evidence,
        }


def clean_title(title: str, tax: SocialTaxonomy) -> str:
    """A file-derived title without noise words ("Satyavan Savitri Movie" → "Satyavan Savitri")."""
    import re

    toks = re.split(r"[\s._\-]+", title or "")
    noise = {w.lower() for w in tax.match.title_noise}
    keep = [t for t in toks if t and t.lower() not in noise and not re.fullmatch(r"(19|20)\d\d", t)]
    return " ".join(keep) or title


def release_candidates(
    conn: Connection,
    tax: SocialTaxonomy,
    *,
    title: str,
    original_title: str | None,
    year: int | None,
    tmdb_id: int | None,
    limit: int = 5,
) -> list[ReleaseCandidate]:
    """Scored candidates, best first. TMDB id equality wins outright and two different ids are two
    films; otherwise the folded title (and original title) ratio, ± the release-year check."""
    m = tax.match
    f = tax.fold
    rel_t = _t(tax, tax.source.releases.table)
    ent_t = _t(tax, tax.source.entities.table)
    rows = (
        conn.execute(
            text(
                "SELECT r.id, r.tmdb_id, r.entity_name, r.title, r.original_title, "
                "r.release_date, r.language, r.keywords, r.context_terms, r.excluded, "
                "e.id AS entity_id "
                f"FROM {rel_t} r LEFT JOIN {ent_t} e "
                f"ON lower(e.name) = lower(r.entity_name) AND e.type = 'MOVIE'"
            )
        )
        .mappings()
        .all()
    )
    ents = (
        conn.execute(
            text(f"SELECT id, name, release_date, language FROM {ent_t} WHERE type = 'MOVIE'")
        )
        .mappings()
        .all()
    )
    ours = fold_key(clean_title(title, tax), f)
    ours_orig = fold_key(original_title, f) if original_title else ""
    out: list[ReleaseCandidate] = []
    seen_entities: set[int] = set()

    def _score(
        cand_title: str, cand_orig: str | None, rd: date | None
    ) -> tuple[float, dict[str, Any]]:
        pairs = [(ours, fold_key(cand_title, f))]
        if cand_orig:
            pairs.append((ours_orig or ours, fold_key(cand_orig, f)))
        r1 = title_ratio(*pairs[0])
        r2 = title_ratio(*pairs[1]) if cand_orig else 0.0
        r = max(r1, r2)
        ev: dict[str, Any] = {"title_ratio": round(r1, 1), "original_ratio": round(r2, 1)}
        if r < m.title_min:
            return 0.0, ev
        conf = 0.5 + 0.5 * (r - m.title_min) / max(1e-9, 100 - m.title_min)
        if year and rd:
            dy = abs(rd.year - year)
            ev["year_diff"] = dy
            conf += m.year_bonus if dy <= m.year_tolerance else -m.year_penalty
        if max(whole_ratio(a, b) for a, b in pairs) < m.title_min:
            ev["part_of_title"] = True
            conf = min(conf, m.part_confidence)
        return max(0.0, min(1.0, conf)), ev

    for r in rows:
        kw = [k.strip() for k in (r["keywords"] or "").split(",") if k.strip()]
        ctx = [k.strip() for k in (r["context_terms"] or "").split(",") if k.strip()]
        if tmdb_id and r["tmdb_id"] == tmdb_id:
            ev: dict[str, Any] = {"tmdb_id": tmdb_id}
            conf, method = m.tmdb_confidence, "tmdb_id"
        elif tmdb_id and r["tmdb_id"]:
            if r["entity_id"] is not None:  # nor by the name of its entity below
                seen_entities.add(int(r["entity_id"]))
            continue
        else:
            conf, ev = _score(r["title"], r["original_title"], r["release_date"])
            for k in kw:  # "SathyavanSavithiri": the tracked keyword is a title spelling too
                kc, kev = _score(k, None, r["release_date"])
                if kc > conf:
                    conf, ev = kc, {**kev, "keyword": k}
            method = "title"
        if conf <= 0:
            continue
        if r["excluded"]:
            ev["excluded"] = True
        if r["entity_id"] is not None:
            seen_entities.add(int(r["entity_id"]))
        out.append(
            ReleaseCandidate(
                tracked_release_id=int(r["id"]),
                managed_entity_id=int(r["entity_id"]) if r["entity_id"] is not None else None,
                entity_name=str(r["entity_name"]),
                title=str(r["title"]),
                original_title=r["original_title"],
                tmdb_id=r["tmdb_id"],
                release_date=r["release_date"],
                language=r["language"],
                keywords=kw,
                context_terms=ctx,
                confidence=conf,
                method=method,
                evidence=ev,
            )
        )
    # managed entities with no tracked release (older films set up by hand)
    for e in ents:
        if int(e["id"]) in seen_entities:
            continue
        conf, ev = _score(e["name"], None, e["release_date"])
        if conf <= 0:
            continue
        out.append(
            ReleaseCandidate(
                tracked_release_id=None,
                managed_entity_id=int(e["id"]),
                entity_name=str(e["name"]),
                title=str(e["name"]),
                original_title=None,
                tmdb_id=None,
                release_date=e["release_date"],
                language=e["language"],
                keywords=[],
                context_terms=[],
                confidence=conf * 0.95,  # no TMDB id to confirm it
                method="entity_title",
                evidence=ev,
            )
        )
    out.sort(key=lambda c: (-c.confidence, c.tracked_release_id is None))
    return out[:limit]


# --------------------------------------------------------------------------------------------
# A film's corpus
# --------------------------------------------------------------------------------------------
@dataclass
class RawPost:
    source_table: str
    post_id: str
    platform: str
    kind: str  # post | comment
    posted_at: datetime | None
    text: str | None
    author: str | None = None
    permalink: str | None = None
    language: str | None = None
    intent: str | None = None
    author_type: str | None = None
    promo: bool | None = None
    repost: bool | None = None
    engagement: dict[str, int] = field(default_factory=dict)
    video_id: str | None = None
    video_title: str | None = None
    # AuraSentimentAnalyser (mentions)
    mention_id: int | None = None
    label: str | None = None
    label_score: int | None = None
    aspect: str | None = None
    # Claude rescoring pass
    rescore: dict[str, Any] | None = None


@dataclass
class RawVideo:
    id: str
    video_id: str
    title: str
    channel: str | None
    published_at: datetime | None
    permalink: str | None
    engagement: dict[str, int]


@dataclass
class RawFeedback:
    id: int
    polarity: str  # liked | disliked
    aspect: str
    subject: str | None
    detail: str
    post_count: int
    people_count: int
    share_pct: float
    sample_mention_ids: list[int]
    analysed_at: datetime | None


@dataclass
class Corpus:
    posts: list[RawPost]
    videos: list[RawVideo]
    feedback: list[RawFeedback]
    stats: dict[str, Any]


def _window(tax: SocialTaxonomy, release: date | None) -> tuple[datetime | None, datetime | None]:
    if release is None:
        return None, None
    d0 = datetime.combine(release, datetime.min.time())
    return (
        d0 - timedelta(days=tax.source.window_days_before),
        d0 + timedelta(days=tax.source.window_days_after + 1),
    )


def load_corpus(
    conn: Connection,
    tax: SocialTaxonomy,
    *,
    entity_name: str,
    managed_entity_id: int | None,
    release_date: date | None,
) -> Corpus:
    src = tax.source
    lo, hi = _window(tax, release_date)
    posts: dict[tuple[str, str], RawPost] = {}
    by_platform_id: dict[tuple[str, str], RawPost] = {}
    stats: dict[str, Any] = {"tables": {}, "missing_tables": []}
    excluded = [a.lower() for a in src.exclude_author_types]

    for platform, p in src.platforms.items():
        if not _exists(conn, tax, p.table):
            stats["missing_tables"].append(p.table)
            continue
        cols = {
            "id": p.id,
            "time": p.time,
            **{f"text_{i}": c for i, c in enumerate(p.text)},
            **{
                k: v
                for k, v in (
                    ("author", p.author),
                    ("permalink", p.permalink),
                    ("language", p.language),
                    ("intent", p.intent),
                    ("author_type", p.author_type),
                    ("promo", p.promo),
                    ("repost", p.repost),
                    ("video_id", p.video_id),
                    ("video_title", p.video_title),
                )
                if v
            },
            **{f"eng_{k}": v for k, v in p.engagement.items()},
        }
        sel = ", ".join(f"{ident(c)} AS {ident(alias)}" for alias, c in cols.items())
        where = [f"{ident('entity')} = :entity"]
        params: dict[str, Any] = {"entity": entity_name, "lim": src.max_posts}
        if lo is not None:
            where.append(f"({ident(p.time)} IS NULL OR {ident(p.time)} BETWEEN :lo AND :hi)")
            params |= {"lo": lo, "hi": hi}
        if p.author_type and excluded:
            where.append(
                f"({ident(p.author_type)} IS NULL OR lower({ident(p.author_type)}) <> ALL(:exc))"
            )
            params["exc"] = excluded
        rows = (
            conn.execute(
                text(
                    f"SELECT {sel} FROM {_t(tax, p.table)} WHERE {' AND '.join(where)} "
                    f"ORDER BY {ident(p.time)} DESC NULLS LAST LIMIT :lim"
                ),
                params,
            )
            .mappings()
            .all()
        )
        n_text = 0
        for r in rows:
            txt = " ".join(str(r[f"text_{i}"]) for i in range(len(p.text)) if r[f"text_{i}"])
            n_text += bool(txt)
            rp = RawPost(
                source_table=p.table,
                post_id=str(r["id"]),
                platform=platform,
                kind=p.kind,
                posted_at=r["time"],
                text=txt or None,
                author=r.get("author"),
                permalink=r.get("permalink"),
                language=r.get("language"),
                intent=r.get("intent"),
                author_type=r.get("author_type"),
                promo=r.get("promo"),
                repost=r.get("repost"),
                engagement={k: int(r[f"eng_{k}"] or 0) for k in p.engagement},
                video_id=r.get("video_id"),
                video_title=r.get("video_title"),
            )
            posts[(p.table, rp.post_id)] = rp
            by_platform_id[(platform, rp.post_id)] = rp
        stats["tables"][p.table] = {"rows": len(rows), "with_text": n_text}

    # AuraSentimentAnalyser labels + aspects (mentions ↔ mention_entities), and mention-only posts
    n_mentions = 0
    if managed_entity_id is not None and _exists(conn, tax, src.mentions.table):
        ent_join = ""
        if src.mentions.entities and _exists(conn, tax, src.mentions.entities):
            ent_join = (
                f" OR m.id IN (SELECT me.mention_id FROM {_t(tax, src.mentions.entities)} me "
                f"WHERE me.managed_entity_id = :eid)"
            )
        mrows = (
            conn.execute(
                text(
                    f"SELECT DISTINCT ON (m.id) m.id, m.platform, m.post_id, m.content, m.author, "
                    f"m.post_date, m.sentiment, m.sentiment_score, m.permalink, "
                    f"m.review_aspect_category FROM {_t(tax, src.mentions.table)} m "
                    f"WHERE (m.managed_entity_id = :eid{ent_join}) ORDER BY m.id"
                ),
                {"eid": managed_entity_id},
            )
            .mappings()
            .all()
        )
        for r in mrows:
            mplat = src.mention_platforms.get(str(r["platform"]).upper())
            if mplat is None:
                continue
            platform = mplat
            key = (platform, str(r["post_id"]))
            found_rp = by_platform_id.get(key)
            if found_rp is not None:
                rp = found_rp
            else:
                if lo is not None and r["post_date"] is not None and not lo <= r["post_date"] <= hi:
                    continue
                pt = src.platforms[platform]
                rp = RawPost(
                    source_table=pt.table,
                    post_id=str(r["post_id"]),
                    platform=platform,
                    kind=pt.kind,
                    posted_at=r["post_date"],
                    text=r["content"],
                    author=r["author"],
                    permalink=r["permalink"],
                )
                posts[(pt.table, rp.post_id)] = rp
                by_platform_id[key] = rp
            rp.mention_id = int(r["id"])
            rp.label = str(r["sentiment"]).upper() if r["sentiment"] else None
            rp.label_score = r["sentiment_score"]
            rp.aspect = r["review_aspect_category"]
            if not rp.text and r["content"]:
                rp.text = r["content"]
            n_mentions += 1
    stats["mentions"] = n_mentions

    # Claude rescoring pass (relevance / promo flags)
    n_rescored = 0
    if managed_entity_id is not None and _exists(conn, tax, src.rescores.table):
        by_mention = {p.mention_id: p for p in posts.values() if p.mention_id is not None}
        for r in conn.execute(
            text(
                f"SELECT mention_id, aura_sentiment, aura_score, claude_final_score, "
                f"claude_irrelevant, claude_is_promotional FROM {_t(tax, src.rescores.table)} "
                f"WHERE entity_id = :eid"
            ),
            {"eid": managed_entity_id},
        ).mappings():
            hit = by_mention.get(r["mention_id"])
            if hit is not None:
                hit.rescore = {
                    "irrelevant": r["claude_irrelevant"],
                    "promotional": r["claude_is_promotional"],
                    "final_score": r["claude_final_score"],
                }
                n_rescored += 1
    stats["rescored"] = n_rescored

    videos: list[RawVideo] = []
    v = src.videos
    if _exists(conn, tax, v.table):
        eng = ", ".join(f"{ident(c)} AS {ident('eng_' + k)}" for k, c in v.engagement.items())
        for r in conn.execute(
            text(
                f"SELECT {ident(v.id)} AS id, {ident(v.video_id)} AS video_id, "
                f"{ident(v.title)} AS title, {ident(v.channel)} AS channel, "
                f"{ident(v.time)} AS t, {ident(v.permalink)} AS permalink, {eng} "
                f"FROM {_t(tax, v.table)} WHERE {ident('entity')} = :entity"
            ),
            {"entity": entity_name},
        ).mappings():
            videos.append(
                RawVideo(
                    id=str(r["id"]),
                    video_id=str(r["video_id"]),
                    title=str(r["title"] or ""),
                    channel=r["channel"],
                    published_at=r["t"],
                    permalink=r["permalink"],
                    engagement={k: int(r["eng_" + k] or 0) for k in v.engagement},
                )
            )

    feedback: list[RawFeedback] = []
    if managed_entity_id is not None and _exists(conn, tax, src.feedback.table):
        for r in conn.execute(
            text(
                f"SELECT id, polarity, aspect, subject, detail, post_count, people_count, "
                f"share_pct, sample_mention_ids, analysed_at FROM {_t(tax, src.feedback.table)} "
                f"WHERE managed_entity_id = :eid ORDER BY post_count DESC"
            ),
            {"eid": managed_entity_id},
        ).mappings():
            feedback.append(
                RawFeedback(
                    id=int(r["id"]),
                    polarity=str(r["polarity"]),
                    aspect=str(r["aspect"]),
                    subject=r["subject"] or None,
                    detail=str(r["detail"]),
                    post_count=int(r["post_count"] or 0),
                    people_count=int(r["people_count"] or 0),
                    share_pct=float(r["share_pct"] or 0),
                    sample_mention_ids=[int(x) for x in (r["sample_mention_ids"] or [])],
                    analysed_at=r["analysed_at"],
                )
            )
    stats |= {"posts": len(posts), "videos": len(videos), "feedback": len(feedback)}
    stats["with_text"] = sum(1 for p in posts.values() if p.text)
    stats["labelled"] = sum(1 for p in posts.values() if p.label)
    return Corpus(list(posts.values()), videos, feedback, stats)
