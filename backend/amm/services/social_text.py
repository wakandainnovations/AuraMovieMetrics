"""Text tools for social posts (P18): transliteration-aware folding, quote matching, YouTube
timestamps, clause splitting, and the lexicon sentiment / emotion fallback.

Indian film talk is written in many spellings of the same words: "Sathyavan Savithiri",
"Satyavan Savitri", "சத்தியவான் சாவித்திரி". `fold_key` maps all of them to one key: native scripts are
romanised (ISO 15919, P07's romanizer), diacritics stripped, then the `fold` rules of social.yaml
(th → t, ee → i, w → v…) applied, repeats collapsed, word-final vowels and a lone inner i
dropped. Matching is rapidfuzz on these keys. Nothing here calls a model or the network.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from amm.taxonomy.social import Fold, Sentiment, SocialTaxonomy

_VOWELS = "aeiou"
_WORD = re.compile(r"[\w']+", re.UNICODE)
_CLAUSE = re.compile(
    r"(?:[.!?;\n|]+|,\s*|\s+(?:but|though|however|whereas|aana|anaa|ana|lekin|magar)\s+)",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://\S+|www\.\S+")
_HANDLE = re.compile(r"[@#](\w+)")


def is_native(text: str) -> bool:
    return any(0x0900 <= ord(ch) <= 0x0DFF for ch in text)


def strip_diacritics(text: str) -> str:
    d = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in d if not unicodedata.combining(ch))


def clean(text: str) -> str:
    """Drop URLs, keep hashtag / mention words (#SathyavanSavithiri → SathyavanSavithiri, split
    at case changes so the title inside a hashtag still matches)."""
    t = _URL.sub(" ", text or "")

    def _tag(m: re.Match[str]) -> str:
        w = m.group(1)
        return " " + re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)", " ", w) + " "

    t = _HANDLE.sub(_tag, t)
    return re.sub(r"\s+", " ", t).strip()


def _romanise(text: str) -> str:
    if not is_native(text):
        return text
    from amm.services.names import romanize_name

    return " ".join(romanize_name(w) if is_native(w) else w for w in text.split())


def _fold_word(w: str, f: Fold) -> str:
    for a, b in f.rules:
        w = w.replace(a, b)
    if f.collapse_repeats:
        w = re.sub(r"(.)\1+", r"\1", w)
    if f.drop_inner_i and len(w) > 4:
        w = re.sub(r"(?<=[b-df-hj-np-tv-z])[iy](?=[b-df-hj-np-tv-z])", "", w)
    if f.drop_final_vowels and len(w) > 3:
        w = w.rstrip(_VOWELS + "y") or w
    return w


@lru_cache(maxsize=65536)
def _fold_cached(text: str, rules: tuple[tuple[str, str], ...], flags: tuple[bool, ...]) -> str:
    from amm.taxonomy.social import Fold

    f = Fold(
        strip_diacritics=flags[0],
        collapse_repeats=flags[1],
        rules=list(rules),
        drop_final_vowels=flags[2],
        drop_inner_i=flags[3],
    )
    t = _romanise(clean(text))
    if f.strip_diacritics:
        t = strip_diacritics(t)
    t = t.lower()
    words = [w for w in re.findall(r"[a-z0-9]+", t)]
    return " ".join(_fold_word(w, f) for w in words)


def fold_key(text: str, f: Fold) -> str:
    """The transliteration-folded key of `text`: lower-case ASCII words, spelling variants
    merged. "Sathyavan Savithiri" and "Satyavan Savitri" give the same key."""
    if not text:
        return ""
    return _fold_cached(
        text,
        tuple((a, b) for a, b in f.rules),
        (f.strip_diacritics, f.collapse_repeats, f.drop_final_vowels, f.drop_inner_i),
    )


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "")]


# --------------------------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class QuoteHit:
    score: float  # 0-100
    needle: str  # the folded needle that matched
    span: str  # the folded window of the text it matched


def phrase_in(needle_key: str, hay_key: str, min_score: float) -> QuoteHit | None:
    """Best fuzzy occurrence of a folded phrase inside folded text, on word windows of the
    needle's length (±1 word), so "sakarai pen" inside a long post scores like an exact quote but
    a shared single word does not."""
    from rapidfuzz import fuzz

    if not needle_key or not hay_key:
        return None
    nw = needle_key.split()
    hw = hay_key.split()
    if not nw or not hw:
        return None
    if f" {needle_key} " in f" {hay_key} ":
        return QuoteHit(100.0, needle_key, needle_key)
    best: QuoteHit | None = None
    n = len(nw)
    for size in {max(1, n - 1), n, n + 1}:
        if size > len(hw):
            continue
        for i in range(len(hw) - size + 1):
            win = " ".join(hw[i : i + size])
            s = float(fuzz.ratio(needle_key, win))
            if n == 1 and size == 1:
                s = s if len(needle_key) >= 5 else (100.0 if needle_key == win else 0.0)
            if s >= min_score and (best is None or s > best.score):
                best = QuoteHit(s, needle_key, win)
    return best


def title_ratio(a_key: str, b_key: str) -> float:
    """0-100 similarity of two folded titles (spaces ignored, so a hashtag-joined title still
    matches): the better of the whole-string ratio and the token-set ratio."""
    from rapidfuzz import fuzz

    if not a_key or not b_key:
        return 0.0
    return float(
        max(
            fuzz.ratio(a_key.replace(" ", ""), b_key.replace(" ", "")),
            fuzz.token_set_ratio(a_key, b_key),
        )
    )


def whole_ratio(a_key: str, b_key: str) -> float:
    """Like `title_ratio`, but a title that is only a part of the other does not pass for it."""
    from rapidfuzz import fuzz

    return float(fuzz.ratio(a_key.replace(" ", ""), b_key.replace(" ", "")))


def timestamps(text: str, pattern: str, max_s: float) -> list[float]:
    """YouTube-style timestamps ("2:35", "1:02:10") in a comment, in seconds."""
    out: list[float] = []
    for m in re.finditer(pattern, text or ""):
        h, mm, ss = m.group(1), m.group(2), m.group(3)
        s = (int(h) if h else 0) * 3600 + int(mm) * 60 + int(ss)
        if 0 < s <= max_s:
            out.append(float(s))
    return out


def clauses(text: str) -> list[str]:
    """Split a post into clauses (sentence ends, commas, "but"…), so "first half slow but
    second half semma" gives each half its own sentiment."""
    parts = [p.strip() for p in _CLAUSE.split(text or "")]
    return [p for p in parts if p]


def contains_term(text_lower: str, term: str) -> bool:
    """A lexicon / keyword term in lower-cased text: whole words for Latin terms, substring for
    other scripts and emoji."""
    if not term:
        return False
    if re.fullmatch(r"[a-z0-9' -]+", term):
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text_lower) is not None
    return term in text_lower


# --------------------------------------------------------------------------------------------
# Lexicon sentiment and emotion (the fallback when AuraSentimentAnalyser has no label)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LexiconSentiment:
    polarity: float  # -1..1
    label: str  # POSITIVE | NEUTRAL | NEGATIVE
    hits: int
    positive: list[str]
    negative: list[str]


def lexicon_sentiment(text: str, s: Sentiment) -> LexiconSentiment | None:
    """Count positive / negative terms, flipping a term that a negator precedes within two words
    ("not boring"), doubling one an intensifier precedes. None when nothing is found."""
    low = (text or "").lower()
    if not low.strip():
        return None
    toks = words(low)
    pos: list[str] = []
    neg: list[str] = []
    score = 0.0

    def _near(term: str, vocab: list[str]) -> bool:
        first = term.split()[0] if term.split() else term
        for i, w in enumerate(toks):
            if w == first and any(t in vocab for t in toks[max(0, i - 2) : i]):
                return True
        return False

    for term in s.positive:
        if contains_term(low, term):
            flip = _near(term, s.negators)
            boost = 1.5 if _near(term, s.intensifiers) else 1.0
            score += -boost if flip else boost
            (neg if flip else pos).append(term)
    for term in s.negative:
        if contains_term(low, term):
            flip = _near(term, s.negators)
            boost = 1.5 if _near(term, s.intensifiers) else 1.0
            score += boost if flip else -boost
            (pos if flip else neg).append(term)
    hits = len(pos) + len(neg)
    if hits < s.lexicon_min_hits:
        return None
    pol = math.tanh(score / 2.0)
    label = "POSITIVE" if pol > 0.15 else "NEGATIVE" if pol < -0.15 else "NEUTRAL"
    return LexiconSentiment(round(pol, 3), label, hits, pos, neg)


def emotion_mix(text: str, tax: SocialTaxonomy) -> dict[str, float]:
    """Shares of the emotion families whose words appear in the text (empty when none)."""
    low = (text or "").lower()
    if not low.strip():
        return {}
    counts: dict[str, int] = {}
    for fam, terms in tax.emotions.items():
        n = sum(1 for t in terms if contains_term(low, t))
        if n:
            counts[fam] = n
    tot = sum(counts.values())
    return (
        {k: round(v / tot, 3) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])}
        if tot
        else {}
    )
