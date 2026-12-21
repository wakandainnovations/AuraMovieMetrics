"""Linking social posts to a film's targets (P18, PLAN.md §7.2). Pure: no DB, no network.

Inputs are one film's posts (`social_source.load_corpus`, prepared by `prepare_posts`) and its
targets: songs (titles, lyric lines), scenes (summaries, types, visual cues), characters (names,
actors), quotable dialogue lines and segments (first half, interval, climax, songs, BGM). Each link
carries a method, a 0-1 confidence and its evidence (what matched, the score, the rationale).

Methods, cheapest first:

- `entity`: every kept post is about the film (AuraSocialMediaService collected it for it).
- `aspect`: AuraSentimentAnalyser's review aspect (FIRST_HALF, CLIMAX, MUSIC_SONGS…).
- `segment_words`: a clause names a part of the film ("2nd half semma"); the link takes the
  clause's own sentiment, so "first half slow but second half mass" splits correctly.
- `song_title` / `lyric_quote`: a song title or a lyric line in the text, fuzzy on
  transliteration-folded keys (`social_text.fold_key`).
- `song_video` / `song_video_comment`: a YouTube video whose title names the song (or quotes its
  hook), and the comments on that video.
- `yt_timestamp`: "2:35" in a comment on a song video → that song (and the lyric line there); on a
  trailer → the film, with the trailer time kept as evidence.
- `dialogue_quote`: a quotable line (P07 impact) quoted in the text → the line and its scene.
- `name`: a character's or actor's name.
- `description`: embedding similarity of the text to scene descriptions (summary, types,
  location, visual cues, lines), kept only when it stands out from the post's similarity to every
  scene.
- `feedback`: an aspect summary of `film_audience_feedback` (and its sample posts).
- `llm`: the LLM's pick among ambiguous candidates (stage `social_link`; cached, cost-capped).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Protocol

import numpy as np

from amm.services import social_text as st
from amm.services.social_source import RawFeedback, RawPost, RawVideo
from amm.taxonomy.social import SocialTaxonomy

# --------------------------------------------------------------------------------------------
# Posts
# --------------------------------------------------------------------------------------------


@dataclass
class Post:
    key: str  # "<source_table>:<post id>"
    source_table: str
    post_id: str
    platform: str
    kind: str  # post | comment | video | feedback
    posted_at: datetime | None
    text: str
    weight: float  # reception weight (intent, promo, repost, relevance)
    eng_weight: float  # engagement weight
    sentiment: dict[str, Any]  # {label, polarity, score, source, confidence} or {}
    emotions: dict[str, float]
    engagement: dict[str, int]
    intent: str | None = None
    author: str | None = None
    permalink: str | None = None
    language: str | None = None
    aspect: str | None = None
    mention_id: int | None = None
    video_id: str | None = None
    video_title: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def polarity(self) -> float | None:
        p = self.sentiment.get("polarity")
        return float(p) if isinstance(p, (int, float)) else None


def label_polarity(label: str | None, score: int | float | None) -> float | None:
    """AuraSentimentAnalyser's label + 0-100 positivity → -1..1."""
    if not label:
        return None
    lab = label.upper()
    sc = None if score is None else max(0.0, min(100.0, float(score)))
    if lab == "POSITIVE":
        return round((sc if sc is not None else 85.0) / 100.0, 3)
    if lab == "NEGATIVE":
        return round(-(1.0 - (sc if sc is not None else 30.0) / 100.0), 3)
    if lab == "NEUTRAL":
        return 0.0
    return None


def engagement_weight(eng: dict[str, int], tax: SocialTaxonomy, cap: float | None = None) -> float:
    e = tax.weights.engagement
    x = (
        e.likes * eng.get("likes", 0)
        + e.comments * eng.get("comments", 0)
        + e.shares * eng.get("shares", 0)
        + e.views * eng.get("views", 0)
    )
    return round(min(cap if cap is not None else e.cap, 1.0 + math.log1p(max(0.0, x))), 3)


def post_weight(raw: RawPost, tax: SocialTaxonomy) -> tuple[float, list[str]]:
    w = tax.weights
    why: list[str] = []
    wt = w.intent.get(raw.intent or "", w.default) if raw.intent else w.default
    why.append(f"intent {raw.intent or 'unknown'} x{wt:g}")
    if raw.promo or (raw.rescore or {}).get("promotional"):
        wt *= w.promo
        why.append(f"promotional x{w.promo:g}")
    if raw.repost:
        wt *= w.repost
        why.append(f"repost x{w.repost:g}")
    if (raw.rescore or {}).get("irrelevant"):
        wt *= w.rescored_irrelevant
        why.append(f"rescored irrelevant x{w.rescored_irrelevant:g}")
    return round(wt, 3), why


def post_sentiment(
    text: str, label: str | None, score: int | None, tax: SocialTaxonomy
) -> dict[str, Any]:
    pol = label_polarity(label, score)
    if pol is not None:
        return {
            "label": label.upper() if label else None,
            "score": score,
            "polarity": pol,
            "source": "analyser",
            "confidence": tax.sentiment.analyser_confidence,
        }
    lex = st.lexicon_sentiment(text, tax.sentiment) if text else None
    if lex is not None:
        return {
            "label": lex.label,
            "score": round(50 + 50 * lex.polarity),
            "polarity": lex.polarity,
            "source": "lexicon",
            "confidence": tax.sentiment.lexicon_confidence,
            "terms": {"positive": lex.positive, "negative": lex.negative},
        }
    return {}


def prepare_posts(raws: Sequence[RawPost], tax: SocialTaxonomy) -> list[Post]:
    out: list[Post] = []
    for r in raws:
        text = r.text or ""
        wt, why = post_weight(r, tax)
        out.append(
            Post(
                key=f"{r.source_table}:{r.post_id}",
                source_table=r.source_table,
                post_id=r.post_id,
                platform=r.platform,
                kind=r.kind,
                posted_at=r.posted_at,
                text=text,
                weight=wt,
                eng_weight=engagement_weight(r.engagement, tax),
                sentiment=post_sentiment(text, r.label, r.label_score, tax),
                emotions=st.emotion_mix(text, tax),
                engagement=dict(r.engagement),
                intent=r.intent,
                author=r.author,
                permalink=r.permalink,
                language=r.language,
                aspect=r.aspect,
                mention_id=r.mention_id,
                video_id=r.video_id,
                video_title=r.video_title,
                data={"weight_why": why, **({"rescore": r.rescore} if r.rescore else {})},
            )
        )
    return out


def video_posts(videos: Sequence[RawVideo], tax: SocialTaxonomy) -> list[Post]:
    """YouTube videos as posts: their views / likes / comments are buzz (no sentiment)."""
    return [
        Post(
            key=f"{tax.source.videos.table}:{v.id}",
            source_table=tax.source.videos.table,
            post_id=v.id,
            platform="youtube",
            kind="video",
            posted_at=v.published_at,
            text=v.title,
            weight=1.0,
            eng_weight=engagement_weight(v.engagement, tax, cap=40.0),
            sentiment={},
            emotions=st.emotion_mix(v.title, tax),
            engagement=dict(v.engagement),
            author=v.channel,
            permalink=v.permalink,
            video_id=v.video_id,
            video_title=v.title,
        )
        for v in videos
    ]


def feedback_posts(
    rows: Sequence[RawFeedback],
    tax: SocialTaxonomy,
    polarity: dict[str, float],
    found: dict[int, int],
) -> list[Post]:
    """`film_audience_feedback` summaries as weighted posts: a "liked" row of 42 posts counts as
    42 posts at the film's mean positive polarity (less the sample posts we already hold, which
    are linked on their own). `found[row id]` = sample posts present in the corpus."""
    out: list[Post] = []
    for f in rows:
        liked = f.polarity == "liked"
        pol = polarity["liked" if liked else "disliked"]
        n = max(0, f.post_count - found.get(f.id, 0))
        out.append(
            Post(
                key=f"{tax.source.feedback.table}:{f.id}",
                source_table=tax.source.feedback.table,
                post_id=str(f.id),
                platform="summary",
                kind="feedback",
                posted_at=f.analysed_at,
                text=" ".join(x for x in (f.subject, f.detail) if x),
                weight=float(n),
                eng_weight=1.0,
                sentiment={
                    "label": "POSITIVE" if liked else "NEGATIVE",
                    "polarity": pol,
                    "source": "feedback",
                    "confidence": tax.sentiment.analyser_confidence,
                },
                emotions=st.emotion_mix(f.detail, tax),
                engagement={"posts": f.post_count, "people": f.people_count},
                aspect=f.aspect,
                data={
                    "polarity": f.polarity,
                    "aspect": f.aspect,
                    "subject": f.subject,
                    "detail": f.detail,
                    "post_count": f.post_count,
                    "people_count": f.people_count,
                    "share_pct": f.share_pct,
                    "sample_mention_ids": f.sample_mention_ids,
                    "samples_linked": found.get(f.id, 0),
                },
            )
        )
    return out


# --------------------------------------------------------------------------------------------
# Targets
# --------------------------------------------------------------------------------------------


@dataclass
class LyricLine:
    t: float  # seconds from the song's start
    text: str  # original
    roman: str | None = None
    en: str | None = None


@dataclass
class SongT:
    id: int
    idx: int
    start: float
    end: float
    title: str | None
    alt_titles: list[str] = field(default_factory=list)
    hook: str | None = None
    lines: list[LyricLine] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.title or f"Song {self.idx + 1}"


@dataclass
class SceneT:
    id: int
    idx: int
    start: float
    end: float
    summary: str | None
    types: list[str]
    location: str | None = None
    visual: list[str] = field(default_factory=list)  # cue words ("black and white", "night")
    lines: list[str] = field(default_factory=list)  # a few English lines
    region: str | None = None  # opening_credits / end_credits / None

    @property
    def label(self) -> str:
        return f"S{self.idx + 1}"

    def doc(self) -> str:
        bits = [self.summary or "", " ".join(t.replace("_", " ") for t in self.types)]
        if self.location:
            bits.append(self.location)
        bits += self.visual
        bits += self.lines[:6]
        return ". ".join(b for b in bits if b)


@dataclass
class CharT:
    id: int
    name: str | None
    actor: str | None
    role: str | None = None
    lead_rank: int | None = None
    aliases: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.name or self.actor or f"Character {self.id}"

    def names(self) -> list[str]:
        return [n for n in (self.name, self.actor, *self.aliases) if n]


@dataclass
class LineT:
    id: int
    t: float
    scene_id: int | None
    texts: list[str]  # original, romanised, English
    impact: float


@dataclass
class Segment:
    key: str
    label: str
    start: float | None
    end: float | None
    scene_ids: list[int] = field(default_factory=list)


@dataclass
class Film:
    title: str
    release_date: date | None
    songs: list[SongT]
    scenes: list[SceneT]
    characters: list[CharT]
    lines: list[LineT]
    segments: dict[str, Segment]
    title_terms: list[str] = field(default_factory=list)  # the film's own title spellings


@dataclass
class Link:
    post_key: str
    target_type: str  # movie | segment | aspect | scene | song | character | utterance
    target_key: str
    target_id: int | None
    method: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)
    sentiment: dict[str, Any] | None = None  # link-level (clause) sentiment, when it differs

    @property
    def target(self) -> tuple[str, str]:
        return self.target_type, self.target_key


@dataclass
class Ambiguity:
    """A post with close candidates of one kind, for the LLM to decide."""

    post_key: str
    kind: str  # song | scene | character
    candidates: list[Link]


# --------------------------------------------------------------------------------------------
# Embeddings (scene descriptions)
# --------------------------------------------------------------------------------------------


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class TfidfEmbedder:
    """Character n-gram TF-IDF over folded text: weight-free, handles spelling variants. Fitted on
    the scene documents and the posts together (one film's vocabulary)."""

    name = "tfidf"

    def __init__(self, tax: SocialTaxonomy) -> None:
        self.tax = tax
        self._vec: Any = None

    def fit(self, texts: Sequence[str]) -> TfidfEmbedder:
        from sklearn.feature_extraction.text import TfidfVectorizer

        docs = [st.fold_key(t, self.tax.fold) for t in texts]
        self._vec = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(3, 5), min_df=1, sublinear_tf=True
        )
        self._vec.fit([d for d in docs if d] or ["empty"])
        return self

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if self._vec is None:
            self.fit(texts)
        m = self._vec.transform([st.fold_key(t, self.tax.fold) for t in texts])
        arr = np.asarray(m.todense(), dtype=np.float32)
        n = np.linalg.norm(arr, axis=1, keepdims=True)
        out: np.ndarray = arr / np.maximum(n, 1e-9)
        return out


class MiniLMEmbedder:
    """A multilingual sentence encoder (mean pooling), on CPU. Loaded only from the local HF
    cache in `auto` mode; `minilm` may download it."""

    name = "minilm"

    def __init__(self, model: str, local_only: bool) -> None:
        from transformers import AutoModel, AutoTokenizer

        self.tok = AutoTokenizer.from_pretrained(model, local_files_only=local_only)
        self.model = AutoModel.from_pretrained(model, local_files_only=local_only).eval()

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        import torch

        out = []
        with torch.no_grad():
            for i in range(0, len(texts), 32):
                b = self.tok(
                    list(texts[i : i + 32]),
                    padding=True,
                    truncation=True,
                    max_length=256,
                    return_tensors="pt",
                )
                h = self.model(**b).last_hidden_state
                m = b["attention_mask"].unsqueeze(-1).float()
                v = (h * m).sum(1) / m.sum(1).clamp(min=1e-9)
                out.append(torch.nn.functional.normalize(v, dim=1).numpy())
        return np.concatenate(out) if out else np.zeros((0, 384), np.float32)


def make_embedder(tax: SocialTaxonomy) -> Embedder:
    e = tax.link.embedding
    if e.backend in ("auto", "minilm"):
        try:
            return MiniLMEmbedder(e.model, local_only=e.backend == "auto")
        except Exception:
            if e.backend == "minilm":
                raise
    return TfidfEmbedder(tax)


# --------------------------------------------------------------------------------------------
# Videos ↔ songs
# --------------------------------------------------------------------------------------------

_VIDEO_NOISE = (
    "lyrical",
    "lyric",
    "lyrics",
    "video",
    "song",
    "songs",
    "audio",
    "full",
    "official",
    "music",
    "single",
    "first",
    "second",
    "promo",
    "hd",
    "4k",
    "teaser",
    "glimpse",
)


def video_song_title(title: str) -> str:
    """The song part of a YouTube title: "Sakkarai Penne Lyrical Video | Film | Cast" →
    "Sakkarai Penne"."""

    head = re.split(r"\s[|\-\u2013—:]\s|\s*\|\s*", title or "")[0]
    head = re.sub(r"[#\"“”'‘’()\[\]]", " ", head)  # noqa: RUF001
    toks = [t for t in head.split() if t.lower() not in _VIDEO_NOISE]
    return " ".join(toks).strip()


def classify_video(title: str, tax: SocialTaxonomy, film_title_keys: list[str]) -> str:
    low = (title or "").lower()
    if any(w in low for w in ("trailer", "teaser", "glimpse", "sneak peek", "first look")):
        return "trailer"
    if "review" in low:
        return "review"
    if any(
        w in low
        for w in ("lyric", "lyrical", "audio", "song", "video song", "full album", "jukebox")
    ):
        return "album" if any(w in low for w in ("full album", "jukebox")) else "song"
    return "other"


def match_videos(
    videos: Sequence[RawVideo], film: Film, tax: SocialTaxonomy
) -> dict[str, dict[str, Any]]:
    """video_id → {kind, song_id, score, basis, song_title}. A song video matches the song whose
    title (or alternative title) it names, else the song whose lyrics contain its title phrase
    (the hook), so untitled songs (no credits, no LLM) still get their videos."""
    f = tax.fold
    s = tax.link.song
    film_keys = [st.fold_key(t, f) for t in film.title_terms]
    out: dict[str, dict[str, Any]] = {}
    for v in videos:
        kind = classify_video(v.title, tax, film_keys)
        entry: dict[str, Any] = {"kind": kind, "title": v.title}
        if kind == "song":
            head = video_song_title(v.title)
            hk = st.fold_key(head, f)
            entry["song_title_guess"] = head
            best: tuple[float, SongT, str] | None = None
            for song in film.songs:
                for t in [song.title, *song.alt_titles]:
                    if t and len(t) >= s.min_title_chars:
                        r = st.title_ratio(hk, st.fold_key(t, f))
                        if r >= s.video_title_min and (best is None or r > best[0]):
                            best = (r, song, f"title “{t}”")
                if hk and len(hk.replace(" ", "")) >= s.min_title_chars:
                    lyr = " ".join(
                        st.fold_key(x, f)
                        for ln in song.lines
                        for x in (ln.roman or ln.text, ln.text)
                        if x
                    )
                    hit = st.phrase_in(hk, lyr, s.video_lyric_min)
                    if hit and (best is None or hit.score - 4 > best[0]):
                        best = (hit.score - 4, song, f"lyrics contain “{head}”")
            if best:
                entry |= {
                    "song_id": best[1].id,
                    "song_label": best[1].label,
                    "score": round(best[0], 1),
                    "basis": best[2],
                }
        out[v.video_id] = entry
    return out


# --------------------------------------------------------------------------------------------
# The linker
# --------------------------------------------------------------------------------------------


def _conf(score: float, lo: float, c_lo: float, c_hi: float) -> float:
    """Map a 0-100 match score at/above `lo` onto [c_lo, c_hi]."""
    x = (score - lo) / max(1e-9, 100.0 - lo)
    return round(c_lo + (c_hi - c_lo) * max(0.0, min(1.0, x)), 3)


def _segment_links(post: Post, tax: SocialTaxonomy) -> list[Link]:
    out: list[Link] = []
    if not post.text:
        return out
    low_full = post.text.lower()
    for clause in st.clauses(post.text):
        low = clause.lower()
        for seg, terms in tax.link.segments.items():
            hit = next((t for t in terms if st.contains_term(low, t)), None)
            if hit is None:
                continue
            lex = st.lexicon_sentiment(clause, tax.sentiment)
            sent = None
            if lex is not None and (
                post.sentiment.get("source") != "analyser" or len(st.clauses(post.text)) > 1
            ):
                sent = {
                    "label": lex.label,
                    "polarity": lex.polarity,
                    "source": "clause_lexicon",
                    "confidence": tax.sentiment.lexicon_confidence,
                    "clause": clause[:200],
                }
            out.append(
                Link(
                    post.key,
                    "segment",
                    seg,
                    None,
                    "segment_words",
                    0.75 if len(hit) > 3 else 0.6,
                    {
                        "term": hit,
                        "clause": clause[:200],
                        "whole_post": len(clause) == len(low_full),
                    },
                    sent,
                )
            )
    # one link per segment: keep the most confident
    best: dict[str, Link] = {}
    for lk in out:
        if lk.target_key not in best or lk.confidence > best[lk.target_key].confidence:
            best[lk.target_key] = lk
    return list(best.values())


def _aspect_link(post: Post, tax: SocialTaxonomy) -> Link | None:
    if not post.aspect:
        return None
    tgt = tax.link.aspect_categories.get(post.aspect)
    if not tgt:
        return None
    ttype, key = ("aspect", tgt.split(":", 1)[1]) if tgt.startswith("aspect:") else ("segment", tgt)
    return Link(
        post.key,
        ttype,
        key,
        None,
        "aspect",
        tax.link.aspect_confidence,
        {"review_aspect": post.aspect, "source": "AuraSentimentAnalyser"},
    )


def _song_links(
    post: Post, film: Film, tax: SocialTaxonomy, vmap: dict[str, dict[str, Any]]
) -> list[Link]:
    f, s = tax.fold, tax.link.song
    out: list[Link] = []
    key = st.fold_key(post.text, f) if post.text else ""
    by_id = {x.id: x for x in film.songs}
    # comments on (and the) song videos
    vm = vmap.get(post.video_id or "") if post.video_id else None
    if vm and vm.get("song_id") is not None and vm["song_id"] in by_id:
        song = by_id[vm["song_id"]]
        conf = _conf(vm["score"], s.video_title_min, 0.7, 0.95)
        method = "song_video" if post.kind == "video" else "song_video_comment"
        ev = {"video": vm["title"], "basis": vm["basis"], "score": vm["score"]}
        if post.kind != "video":
            conf = round(conf * 0.92, 3)
        out.append(Link(post.key, "song", str(song.id), song.id, method, conf, ev))
        # timestamps in a comment on a song video → the lyric line there
        for ts in st.timestamps(post.text, tax.link.timestamp.pattern, tax.link.timestamp.max_s):
            line = None
            for ln in song.lines:
                if ln.t <= ts + 2:
                    line = ln
            out.append(
                Link(
                    post.key,
                    "song",
                    str(song.id),
                    song.id,
                    "yt_timestamp",
                    tax.link.timestamp.song_confidence,
                    {
                        "video_t": ts,
                        "video": vm["title"],
                        "line": (line.roman or line.text) if line else None,
                    },
                )
            )
    if not key:
        return out
    for song in film.songs:
        for t in [song.title, *song.alt_titles]:
            if not t or len(t) < s.min_title_chars:
                continue
            tk = st.fold_key(t, f)
            if film.title_terms and any(
                st.title_ratio(tk, st.fold_key(x, f)) >= 90 for x in film.title_terms
            ):
                continue  # a song named after the film: its title is not evidence
            hit = st.phrase_in(tk, key, s.title_min)
            if hit:
                out.append(
                    Link(
                        post.key,
                        "song",
                        str(song.id),
                        song.id,
                        "song_title",
                        _conf(hit.score, s.title_min, 0.7, 0.95),
                        {"title": t, "matched": hit.span, "score": round(hit.score, 1)},
                    )
                )
        for ln in song.lines:
            for cand in {ln.roman or "", ln.text or "", ln.en or ""}:
                ck = st.fold_key(cand, f)
                if len(ck.split()) < s.min_quote_words:
                    continue
                hit = st.phrase_in(ck, key, s.lyric_min)
                if hit:
                    out.append(
                        Link(
                            post.key,
                            "song",
                            str(song.id),
                            song.id,
                            "lyric_quote",
                            _conf(hit.score, s.lyric_min, 0.65, 0.9),
                            {
                                "line": cand,
                                "matched": hit.span,
                                "score": round(hit.score, 1),
                                "song_t": ln.t,
                            },
                        )
                    )
                    break
    return out


def _trailer_links(post: Post, tax: SocialTaxonomy, vmap: dict[str, dict[str, Any]]) -> list[Link]:
    vm = vmap.get(post.video_id or "") if post.video_id else None
    if not vm or vm.get("kind") != "trailer" or not post.text:
        return []
    ts = st.timestamps(post.text, tax.link.timestamp.pattern, tax.link.timestamp.max_s)
    if not ts:
        return []
    return [
        Link(
            post.key,
            "movie",
            "film",
            None,
            "yt_timestamp",
            tax.link.timestamp.trailer_confidence,
            {"trailer_t": ts, "video": vm["title"]},
        )
    ]


def _dialogue_links(post: Post, film: Film, tax: SocialTaxonomy) -> list[Link]:
    d, f = tax.link.dialogue, tax.fold
    if not post.text or not film.lines:
        return []
    key = st.fold_key(post.text, f)
    out: list[Link] = []
    for ln in film.lines:
        for cand in ln.texts:
            ck = st.fold_key(cand, f)
            if len(ck.split()) < d.min_words or len(ck.replace(" ", "")) < d.min_chars:
                continue
            hit = st.phrase_in(ck, key, d.min)
            if hit:
                c = _conf(hit.score, d.min, 0.65, 0.92)
                ev = {"line": cand, "matched": hit.span, "score": round(hit.score, 1), "t": ln.t}
                out.append(Link(post.key, "utterance", str(ln.id), ln.id, "dialogue_quote", c, ev))
                if ln.scene_id is not None:
                    out.append(
                        Link(
                            post.key,
                            "scene",
                            str(ln.scene_id),
                            ln.scene_id,
                            "dialogue_quote",
                            round(c * 0.9, 3),
                            ev,
                        )
                    )
                break
    return out


def _name_links(
    text: str, post_key: str, film: Film, tax: SocialTaxonomy, method: str = "name"
) -> list[Link]:
    c, f = tax.link.character, tax.fold
    if not text:
        return []
    key = st.fold_key(text, f)
    # "Sathyavan Savithiri" names the film, not its heroine Savithri: drop the title first
    for tt in {film.title, *film.title_terms}:
        tk = st.fold_key(tt, f) if tt else ""
        if tk and len(tk) >= c.min_chars:
            key = re.sub(rf"(?<!\S){re.escape(tk)}(?!\S)", " ", key)
    key = " ".join(key.split())
    out: list[Link] = []
    for ch in film.characters:
        best: tuple[float, str] | None = None
        for n in ch.names():
            nk = st.fold_key(n, f)
            if len(nk.replace(" ", "")) < c.min_chars:
                continue
            hit = st.phrase_in(nk, key, c.name_min)
            if hit is None and " " in nk:  # the surname alone is too weak, the first name is fine
                first = nk.split()[0]
                if len(first) >= c.min_chars:
                    h1 = st.phrase_in(first, key, 100.0)
                    hit = st.QuoteHit(h1.score - 6, first, h1.span) if h1 else None
            if hit and (best is None or hit.score > best[0]):
                best = (hit.score, n)
        if best:
            out.append(
                Link(
                    post_key,
                    "character",
                    str(ch.id),
                    ch.id,
                    method,
                    _conf(best[0], c.name_min - 6, 0.6, 0.9),
                    {"name": best[1], "score": round(best[0], 1)},
                )
            )
    return out


def _description_links(
    posts: Sequence[Post], film: Film, tax: SocialTaxonomy, embedder: Embedder | None
) -> dict[str, list[Link]]:
    e = tax.link.embedding
    cands = [
        p
        for p in posts
        if p.text
        and p.kind != "video"
        and (p.kind == "feedback" or len(st.words(p.text)) >= e.min_words)
    ]
    scenes = [
        s
        for s in film.scenes
        if s.end - s.start >= e.min_scene_s and s.region not in e.exclude_regions
    ]
    if not cands or len(scenes) < 3 or embedder is None:
        return {}
    docs = [s.doc() for s in scenes]
    if isinstance(embedder, TfidfEmbedder):
        embedder.fit(docs + [p.text for p in cands])
    D = embedder.embed(docs)
    P = embedder.embed([p.text for p in cands])
    sims = P @ D.T
    min_cos = e.min_cos.get("tfidf" if isinstance(embedder, TfidfEmbedder) else "minilm", 0.38)
    vc = tax.link.visual_cues
    bw_scenes = np.array([vc.bw_words in s.visual for s in scenes])
    out: dict[str, list[Link]] = {}
    for i, p in enumerate(cands):
        row = sims[i]
        mu, sd = float(row.mean()), float(row.std()) or 1e-6
        ranked = np.argsort(-row)
        low = p.text.lower()
        names_bw = any(st.contains_term(low, t) for t in vc.bw_terms)
        cue = names_bw and vc.require_match and bool(bw_scenes.any())
        if cue:  # the post names the black-and-white look: only scenes measured to have it
            ranked = ranked[bw_scenes[ranked]]
        order = ranked[: e.top_k]
        for rank, j in enumerate(order):
            cos = float(row[j])
            z = (cos - mu) / sd
            nxt = float(row[order[rank + 1]]) if rank + 1 < len(order) else 0.0
            if cos < min_cos or (z < e.min_z and cos - nxt < e.min_margin):
                continue
            sc = scenes[int(j)]
            conf = (
                0.45 + 0.4 * (cos - min_cos) / max(1e-9, 1 - min_cos) + 0.03 * max(0, z - e.min_z)
            )
            out.setdefault(p.key, []).append(
                Link(
                    p.key,
                    "scene",
                    str(sc.id),
                    sc.id,
                    "description",
                    round(min(0.85, conf), 3),
                    {
                        "cos": round(cos, 3),
                        "z": round(z, 2),
                        "embedder": embedder.name,
                        "scene_doc": sc.doc()[:240],
                        **({"visual_cue": "black and white"} if cue else {}),
                    },
                )
            )
    return out


def _feedback_links(
    post: Post, film: Film, tax: SocialTaxonomy, desc: dict[str, list[Link]]
) -> list[Link]:
    d = post.data
    tgt = tax.link.feedback.get(str(d.get("aspect")))
    conf = tax.link.feedback_confidence
    ev = {
        "aspect": d.get("aspect"),
        "subject": d.get("subject"),
        "detail": d.get("detail"),
        "polarity": d.get("polarity"),
        "post_count": d.get("post_count"),
    }
    if tgt is None:
        return [Link(post.key, "movie", "film", None, "feedback", conf, ev)]
    if tgt == "movie":
        return [Link(post.key, "movie", "film", None, "feedback", conf, ev)]
    if tgt.startswith("aspect:"):
        return [Link(post.key, "aspect", tgt.split(":", 1)[1], None, "feedback", conf, ev)]
    if tgt == "character":
        links = _name_links(str(d.get("subject") or ""), post.key, film, tax, method="feedback")
        if links:
            return [max(links, key=lambda x: x.confidence)]
        return [
            Link(
                post.key,
                "aspect",
                "performance",
                None,
                "feedback",
                conf * 0.8,
                {**ev, "note": "subject not matched to a character"},
            )
        ]
    if tgt == "song":
        probe = replace(
            post, text=" ".join(str(x) for x in (d.get("subject"), d.get("detail")) if x)
        )
        hits = [lk for lk in _song_links(probe, film, tax, {}) if lk.target_type == "song"]
        if hits:
            best = max(hits, key=lambda x: x.confidence)
            return [
                Link(
                    post.key,
                    "song",
                    best.target_key,
                    best.target_id,
                    "feedback",
                    round(min(conf, best.confidence), 3),
                    {**ev, **best.evidence},
                )
            ]
        return [
            Link(
                post.key,
                "segment",
                "songs",
                None,
                "feedback",
                conf * 0.9,
                {**ev, "note": "song not matched by name"},
            )
        ]
    if tgt == "scene":
        links = desc.get(post.key, [])
        if links:
            return [
                Link(
                    lk.post_key,
                    lk.target_type,
                    lk.target_key,
                    lk.target_id,
                    "feedback",
                    round(min(conf, lk.confidence), 3),
                    {**ev, **lk.evidence},
                )
                for lk in links
            ]
        return [
            Link(
                post.key,
                "movie",
                "film",
                None,
                "feedback",
                conf * 0.6,
                {**ev, "note": "no scene matched"},
            )
        ]
    return [Link(post.key, "segment", tgt, None, "feedback", conf, ev)]


def link_posts(
    posts: Sequence[Post],
    film: Film,
    tax: SocialTaxonomy,
    *,
    video_map: dict[str, dict[str, Any]],
    embedder: Embedder | None,
    mention_feedback: dict[int, list[str]] | None = None,
) -> tuple[list[Link], list[Ambiguity], dict[str, Any]]:
    """All links for the film's posts, the ambiguous ones for the LLM, and counts by method.
    `mention_feedback[mention_id]` = feedback post keys whose samples include that mention: the
    sample post inherits the summary's targets (method `feedback_sample`)."""
    L = tax.link
    by_key = {p.key: p for p in posts}
    desc = _description_links(posts, film, tax, embedder)
    links: list[Link] = []
    amb: list[Ambiguity] = []
    feedback_targets: dict[str, list[Link]] = {}
    for p in posts:
        if p.kind == "feedback":
            fl = _feedback_links(p, film, tax, desc)
            feedback_targets[p.key] = fl
            links += fl
    for p in posts:
        if p.kind == "feedback":
            continue
        mine: list[Link] = [Link(p.key, "movie", "film", None, "entity", L.movie_confidence, {})]
        a = _aspect_link(p, tax)
        if a:
            mine.append(a)
        mine += _segment_links(p, tax)
        mine += _song_links(p, film, tax, video_map)
        mine += _trailer_links(p, tax, video_map)
        mine += _dialogue_links(p, film, tax)
        mine += _name_links(p.text, p.key, film, tax)
        mine += desc.get(p.key, [])
        for fk in (mention_feedback or {}).get(p.mention_id or -1, []):
            for ft in feedback_targets.get(fk, []):
                if ft.target_type != "movie":
                    mine.append(
                        Link(
                            p.key,
                            ft.target_type,
                            ft.target_key,
                            ft.target_id,
                            "feedback_sample",
                            ft.confidence,
                            {**ft.evidence, "feedback": fk},
                        )
                    )
        # ambiguity among candidates of one kind
        for kind in ("song", "scene", "character"):
            ks = sorted((x for x in mine if x.target_type == kind), key=lambda x: -x.confidence)
            uniq: dict[str, Link] = {}
            for x in ks:
                uniq.setdefault(x.target_key, x)
            cs = list(uniq.values())
            if not cs or any(
                x.method in ("feedback_sample", "song_video", "song_video_comment") for x in cs
            ):
                continue
            close = len(cs) > 1 and cs[0].confidence - cs[1].confidence < L.ambiguous.margin
            weak = L.ambiguous.band[0] <= cs[0].confidence < L.ambiguous.band[1]
            if close or weak:
                amb.append(Ambiguity(p.key, kind, cs[: max(2, L.embedding.top_k)]))
        links += mine
    links = dedupe(links, tax)
    counts: dict[str, int] = {}
    for lk in links:
        counts[lk.method] = counts.get(lk.method, 0) + 1
    _ = by_key
    return links, amb, {"by_method": counts, "ambiguous": len(amb)}


def dedupe(links: Sequence[Link], tax: SocialTaxonomy) -> list[Link]:
    """One link per (post, target): the most confident, its other methods kept as evidence. Drops
    links under `min_confidence` and caps each post at `max_links_per_post` non-movie targets."""
    best: dict[tuple[str, str, str], Link] = {}
    also: dict[tuple[str, str, str], list[Link]] = {}
    for lk in links:
        k = (lk.post_key, lk.target_type, lk.target_key)
        if lk.confidence < tax.link.min_confidence:
            continue
        if k not in best or lk.confidence > best[k].confidence:
            if k in best:
                also.setdefault(k, []).append(best[k])
            best[k] = lk
        else:
            also.setdefault(k, []).append(lk)
    per_post: dict[str, list[Link]] = {}
    for k, lk in best.items():
        if also.get(k):
            # the weaker methods' evidence (a timestamp's lyric line…) is kept where it adds a key
            extra: dict[str, Any] = {}
            for o in also[k]:
                extra |= {kk: v for kk, v in o.evidence.items() if kk not in lk.evidence}
            methods = sorted({o.method for o in also[k]} - {lk.method})
            lk.evidence = {**lk.evidence, **extra, "also": methods}
            if lk.evidence["also"]:
                lk.confidence = round(min(0.98, lk.confidence + 0.05 * len(lk.evidence["also"])), 3)
        per_post.setdefault(lk.post_key, []).append(lk)
    out: list[Link] = []
    cap = tax.link.max_links_per_post
    for _pk, ls in per_post.items():
        movie = [x for x in ls if x.target_type == "movie"]
        rest = sorted((x for x in ls if x.target_type != "movie"), key=lambda x: -x.confidence)
        out += movie + rest[:cap]
    return out


# --------------------------------------------------------------------------------------------
# LLM disambiguation
# --------------------------------------------------------------------------------------------

AskFn = Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]


def describe_candidate(lk: Link, film: Film) -> str:
    if lk.target_type == "song":
        s = next((x for x in film.songs if x.id == lk.target_id), None)
        if s:
            lines = " / ".join((ln.roman or ln.text) for ln in s.lines[:3])
            return f"song {s.label} ({s.start / 60:.0f} min){': ' + lines if lines else ''}"
    if lk.target_type == "scene":
        sc = next((x for x in film.scenes if x.id == lk.target_id), None)
        if sc:
            types = ", ".join(sc.types[:3])
            summ = (sc.summary or "")[:160]
            return f"scene {sc.label} at {sc.start / 60:.0f} min [{types}]: {summ}"
    if lk.target_type == "character":
        c = next((x for x in film.characters if x.id == lk.target_id), None)
        if c:
            actor = f" played by {c.actor}" if c.actor and c.actor != c.name else ""
            role = f" ({c.role})" if c.role else ""
            return f"character {c.label}{actor}{role}"
    return f"{lk.target_type} {lk.target_key}"


def resolve_ambiguous(
    amb: Sequence[Ambiguity],
    posts: dict[str, Post],
    film: Film,
    tax: SocialTaxonomy,
    ask: AskFn | None,
) -> tuple[list[Link], list[Link], dict[str, Any]]:
    """Ask the LLM about ambiguous posts in batches. Returns (links to add, links to drop, stats).
    Without `ask` (no provider / budget) the candidates stay as they are."""
    cfg = tax.link.llm
    if ask is None or not amb or cfg.max_posts <= 0:
        return [], [], {"asked": 0, "decided": 0, "skipped": len(amb)}
    todo = list(amb)[: cfg.max_posts]
    add: list[Link] = []
    drop: list[Link] = []
    decided = 0
    for i in range(0, len(todo), cfg.batch_size):
        batch = todo[i : i + cfg.batch_size]
        items = []
        for n, a in enumerate(batch, 1):
            items.append(
                {
                    "post": n,
                    "text": posts[a.post_key].text[:600],
                    "candidates": [
                        {
                            "id": f"{c.target_type}:{c.target_key}",
                            "what": describe_candidate(c, film),
                        }
                        for c in a.candidates
                    ],
                }
            )
        answers = ask(film.title, items)
        by_n = {int(x.get("post", 0)): x for x in answers if isinstance(x, dict)}
        for n, a in enumerate(batch, 1):
            ans = by_n.get(n)
            if not ans:
                continue
            choice = ans.get("choice")
            conf = float(ans.get("confidence") or 0)
            drop += a.candidates
            if choice and conf >= cfg.accept:
                c = next(
                    (x for x in a.candidates if f"{x.target_type}:{x.target_key}" == choice), None
                )
                if c is not None:
                    decided += 1
                    add.append(
                        Link(
                            c.post_key,
                            c.target_type,
                            c.target_key,
                            c.target_id,
                            "llm",
                            round(conf, 3),
                            {
                                **c.evidence,
                                "matcher": c.method,
                                "reason": str(ans.get("reason") or "")[:240],
                            },
                        )
                    )
    return add, drop, {"asked": len(todo), "decided": decided, "skipped": len(amb) - len(todo)}
