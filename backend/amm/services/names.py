"""Person-name normalisation and matching for credits (OCR ↔ OCR variants, OCR ↔ TMDB).

* `display_name`: an upper-case OCR name in readable case, initials kept ("K.E. GNANAVEL RAJA"
  → "K.E. Gnanavel Raja", "AR RAHMAN" → "AR Rahman"); stray punctuation trimmed.
* `name_key`: lower case, diacritics folded, punctuation gone, runs of single letters joined
  ("A. R. Rahman" and "AR RAHMAN" → "ar rahman"). An Indic-script name is romanised first
  (ISO 15919, then folded), so "மாரி செல்வராஜ்" can meet "Mari Selvaraj".
* `phonetic_key`: the key with spelling variants of transliterated Indian names folded (aa→a,
  ee→i, th→t, dh→d, zh→l, w→v, doubled letters…), so "Udhayanidhi"/"Udayanidhi" and
  "Maamannan"/"Mamannan" agree.
* `similarity`: 0-100, the best of token-sort ratio on keys and on phonetic keys, with a guard
  that initials-only differences ("KR Harihara" vs "R Harihara") cost more.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_INITIAL = re.compile(r"^(?:[A-Za-z]\.){1,4}[A-Za-z]?\.?$")
_PHONETIC = [
    ("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"), ("ou", "u"),
    ("th", "t"), ("dh", "d"), ("zh", "l"), ("sh", "s"), ("kh", "k"), ("gh", "g"),
    ("bh", "b"), ("ph", "f"), ("ch", "c"), ("jh", "j"), ("w", "v"), ("y", "i"), ("z", "s"),
    ("q", "k"), ("x", "ks"),
]  # fmt: skip


def fold(text: str) -> str:
    d = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in d if not unicodedata.combining(ch))


def is_indic(text: str) -> bool:
    return any(0x0900 <= ord(ch) <= 0x0DFF for ch in text)


@lru_cache(maxsize=4096)
def romanize_name(text: str) -> str:
    """Indic script → ISO 15919 → ASCII (Latin passes through)."""
    if not is_indic(text):
        return text
    from amm.services.speech_text import romanize
    from amm.taxonomy.speech import load_speech

    return fold(romanize(text, load_speech()))


def clean_raw(text: str) -> str:
    """Trim decoration OCR picks up around a name: quotes, dashes, brackets, trailing dots."""
    t = unicodedata.normalize("NFKC", text).strip()
    t = re.sub(r"[\"“”'‘’`´]", "", t)  # noqa: RUF001
    t = re.sub(r"^[\s\-–—:;,.•·|()\[\]{}]+|[\s\-–—:;,•·|()\[\]{}]+$", "", t)  # noqa: RUF001
    t = re.sub(r"\s*-\s*(?=[A-Za-z]{1,2}\b)", " ", t)  # "SAM -CS" → "SAM CS"
    t = re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]{2,})", r"\1. ", t)
    t = re.sub(
        r"\s\.(?=[A-Za-z])", " ", t
    )  # "RAVI KUMAR .M" → "RAVI KUMAR M"  # "K.E.GNANAVEL" → "K.E. GNANAVEL"
    t = re.sub(r"\s+", " ", t)
    return t.strip(" .") if t.count(".") <= 1 and not _INITIAL.match(t.split(" ")[-1]) else t


def display_name(raw: str) -> str:
    t = clean_raw(raw)
    letters = [ch for ch in t if ch.isalpha()]
    if not letters or is_indic(t):
        return t
    upper_share = sum(ch.isupper() for ch in letters) / len(letters)
    if upper_share < 0.8:
        return t
    out = []
    for tok in t.split(" "):
        core = tok.strip(".,")
        if not core:
            continue
        if _INITIAL.match(tok) or (len(core) <= 2 and core.isalpha()):
            out.append(tok.upper())  # initials: K.E., AR, CS
        else:
            out.append("-".join(p[:1].upper() + p[1:].lower() for p in tok.split("-")))
    return " ".join(out)


@lru_cache(maxsize=16384)
def name_key(text: str) -> str:
    t = fold(romanize_name(text)).lower()
    t = re.sub(r"[^a-z\s.]", " ", t)
    toks = [x for x in re.split(r"[\s.]+", t) if x]
    out: list[str] = []
    run = ""
    for tok in toks:
        if len(tok) == 1:
            run += tok
            continue
        if run:
            out.append(run)
            run = ""
        out.append(tok)
    if run:
        out.append(run)
    return " ".join(out)


@lru_cache(maxsize=16384)
def phonetic_key(text: str) -> str:
    k = name_key(text)
    for a, b in _PHONETIC:
        k = k.replace(a, b)
    k = re.sub(r"(.)\1+", r"\1", k)
    k = re.sub(r"([a-z]{3,})a\b", r"\1", k)  # trailing schwa: "Selvaraja" ~ "Selvaraj"
    return k


def _initials(key: str) -> str:
    return "".join(t for t in key.split() if len(t) <= 2)


def similarity(a: str, b: str) -> float:
    """0-100 for two person names (any script)."""
    from rapidfuzz import fuzz

    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 100.0
    s = max(fuzz.token_sort_ratio(ka, kb), fuzz.ratio(ka.replace(" ", ""), kb.replace(" ", "")))
    pa, pb = phonetic_key(a), phonetic_key(b)
    s = max(s, fuzz.token_sort_ratio(pa, pb) - 2)
    # one name has initials the other lacks entirely ("Selvaraj" vs "Mari Selvaraj" is fine,
    # but "K Raja" vs "C Raja" are different people)
    ia, ib = _initials(ka), _initials(kb)
    if ia and ib and ia != ib:
        s -= 15
    return float(max(0.0, min(100.0, s)))


def phonetic_similarity(a: str, b: str) -> float:
    from rapidfuzz import fuzz

    return float(fuzz.token_sort_ratio(phonetic_key(a), phonetic_key(b)))
