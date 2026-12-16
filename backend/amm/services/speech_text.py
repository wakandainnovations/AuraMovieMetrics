"""Text utilities for the speech stages: script detection, romanization, normalisation for
matching and search, n-gram repetition, compression ratio and word error rate.

All pure functions (no models); the taxonomy (`speech.yaml`) supplies scripts and languages.
"""

from __future__ import annotations

import unicodedata
import zlib
from collections.abc import Sequence
from functools import lru_cache

import numpy as np

from amm.taxonomy.speech import SpeechTaxonomy

# script name in speech.yaml → indic_transliteration.sanscript scheme name
_SANSCRIPT = {
    "devanagari": "devanagari",
    "bengali": "bengali",
    "gurmukhi": "gurmukhi",
    "gujarati": "gujarati",
    "tamil": "tamil",
    "telugu": "telugu",
    "kannada": "kannada",
    "malayalam": "malayalam",
}


def _ranges(tax: SpeechTaxonomy) -> list[tuple[int, int, str]]:
    return sorted((a, b, name) for name, rs in tax.scripts.items() for a, b in rs)


@lru_cache(maxsize=4096)
def _char_script_cached(cp: int, key: tuple[tuple[int, int, str], ...]) -> str | None:
    for a, b, name in key:
        if a <= cp <= b:
            return name
    return None


def char_script(ch: str, tax: SpeechTaxonomy) -> str | None:
    """The script of a letter, or None for punctuation/digits/unknown scripts ('other')."""
    if not ch.isalpha() and unicodedata.category(ch) not in ("Mn", "Mc"):
        return None
    name = _char_script_cached(ord(ch), tuple(_ranges(tax)))
    return name or "other"


def script_shares(text: str, tax: SpeechTaxonomy) -> dict[str, float]:
    """Share of letters (incl. Indic vowel signs) per script; 'other' = an unlisted script."""
    counts: dict[str, int] = {}
    for ch in text:
        s = char_script(ch, tax)
        if s is not None:
            counts[s] = counts.get(s, 0) + 1
    total = sum(counts.values())
    return {k: v / total for k, v in counts.items()} if total else {}


def word_script(word: str, tax: SpeechTaxonomy) -> str | None:
    shares = script_shares(word, tax)
    return max(shares, key=lambda k: shares[k]) if shares else None


def romanize(text: str, tax: SpeechTaxonomy) -> str:
    """ISO 15919 romanization, word by word (each word in its own script, so code-mixed
    English stays as written). Scripts without a scheme are kept as they are."""
    from indic_transliteration import sanscript

    out = []
    for word in text.split(" "):
        s = word_script(word, tax)
        scheme = _SANSCRIPT.get(s or "")
        roman = sanscript.transliterate(word, scheme, sanscript.ISO) if scheme else word
        if s == "tamil":  # Tamil has no anusvara: sanscript renders ம் as ṁ
            roman = roman.replace("ṁ", "m")
        out.append(roman)
    return " ".join(out)


def fold(text: str) -> str:
    """Lowercase, diacritics removed (Latin only: Indic vowel signs are letters): for search."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(
        ch
        for ch in decomposed
        if not (unicodedata.category(ch) == "Mn" and ord(ch) < 0x0900 and ord(ch) >= 0x0300)
    )


def letter_count(text: str) -> int:
    """Letters and digits (Unicode L*/N*), without combining marks, spaces or punctuation."""
    return sum(1 for ch in text if unicodedata.category(ch)[0] in "LN")


def norm_words(text: str) -> list[str]:
    """Words for matching: NFKC, lowercase, punctuation and symbols removed."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = "".join(" " if unicodedata.category(ch)[0] in "PSZ" else ch for ch in t)
    return t.split()


def compression_ratio(text: str) -> float:
    b = text.encode("utf-8")
    return len(b) / max(1, len(zlib.compress(b))) if b else 0.0


def repeat_runs(tokens: Sequence[str], max_n: int = 4) -> list[tuple[int, int, int]]:
    """Consecutive repeats of an n-gram (n ≤ max_n): (start, n, count) for count ≥ 2, greedy
    left to right, longest count first."""
    out: list[tuple[int, int, int]] = []
    i = 0
    while i < len(tokens):
        best = (1, 1)  # (n, count)
        for n in range(1, max_n + 1):
            if i + 2 * n > len(tokens):
                break
            gram = list(tokens[i : i + n])
            count = 1
            while list(tokens[i + count * n : i + (count + 1) * n]) == gram:
                count += 1
            if count > 1 and count * n > best[0] * best[1]:
                best = (n, count)
        if best[1] > 1:
            out.append((i, best[0], best[1]))
            i += best[0] * best[1]
        else:
            i += 1
    return out


def collapse_repeats(tokens: Sequence[str], max_repeats: int, keep: int = 2) -> list[int]:
    """Indices of tokens to keep: an n-gram repeated `max_repeats`+ times in a row (a decoding
    loop) is cut to `keep` repetitions; shorter emphasis ("go, go, go") is left alone."""
    norm = [" ".join(norm_words(t)) or t for t in tokens]
    drop: set[int] = set()
    for start, n, count in repeat_runs(norm):
        if count >= max_repeats:
            drop.update(range(start + keep * n, start + count * n))
    return [i for i in range(len(tokens)) if i not in drop]


def code_mix(text: str, language: str | None, tax: SpeechTaxonomy) -> dict[str, float | str]:
    """How much of the line is in a script other than the language's own (English words in a
    Telugu line, or Indic words in an English one), by words."""
    own = tax.script_of_language(language)
    words = [w for w in text.split() if word_script(w, tax)]
    if not words:
        return {"ratio": 0.0, "own_script": own}
    other = [w for w in words if word_script(w, tax) != own]
    return {"ratio": round(len(other) / len(words), 3), "own_script": own}


# --------------------------------------------------------------------------------------------
# word error rate
# --------------------------------------------------------------------------------------------
def edit_distance(ref: Sequence[str], hyp: Sequence[str]) -> int:
    """Levenshtein distance over tokens (substitutions, deletions, insertions all cost 1)."""
    if not ref:
        return len(hyp)
    if not hyp:
        return len(ref)
    vocab: dict[str, int] = {}
    r = np.array([vocab.setdefault(w, len(vocab)) for w in ref], dtype=np.int64)
    h = np.array([vocab.setdefault(w, len(vocab)) for w in hyp], dtype=np.int64)
    prev = np.arange(len(h) + 1, dtype=np.int64)
    for i in range(1, len(r) + 1):
        sub = prev[:-1] + (h != r[i - 1])
        cur = np.empty_like(prev)
        cur[0] = i
        # deletions/substitutions vectorised; insertions need a running minimum
        cur[1:] = np.minimum(sub, prev[1:] + 1)
        cur = np.minimum.accumulate(cur - np.arange(len(cur))) + np.arange(len(cur))
        prev = cur
    return int(prev[-1])


def wer(ref: str | Sequence[str], hyp: str | Sequence[str]) -> float:
    rw = norm_words(ref) if isinstance(ref, str) else list(ref)
    hw = norm_words(hyp) if isinstance(hyp, str) else list(hyp)
    return edit_distance(rw, hw) / max(1, len(rw))
