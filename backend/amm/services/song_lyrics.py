"""Song lyrics (P15 `song_lyrics`): lines, measures and the LLM analysis.

* **Lines** come from P07's lyric utterances (vocals stem, `kind = lyrics`) inside the song; when a
  song has too few (P07 only transcribed P06's song regions), the vocals stem of the song is
  transcribed here with the same Whisper model and guards. Lines are cleaned (empty, `♪`-only and
  duplicated overlaps dropped) and **line-segmented**: an ASR segment is split at a word gap
  ≥ `split_gap_s` or after `max_words` words, keeping word times for karaoke.
* **Measures** (deterministic): coverage (lyric seconds / song seconds), rhyme density (share of
  lines whose romanized ending rhymes with one of the next two lines), repetition (share of lines
  whose text recurs), and the **lyric hook** (the most repeated line, with its times).
* **LLM** (one Sonnet call per song, cached): title match against credited songs and known songs
  (null when unsure), singers / lyricist constrained to the credited names, song type,
  presentation, theme, imagery, emotional arc, singability, chant-ability, quotable lines,
  cultural resonance, explicitness, narrative fit, and English for lines that lack it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

PURPOSE = "song_lyrics"


@dataclass(frozen=True)
class LyricsConfig:
    split_gap_s: float = 0.6
    max_words: int = 10
    pad_s: float = 1.5
    repeat_ratio: float = 85.0


# --------------------------------------------------------------------------------------------
# lines
# --------------------------------------------------------------------------------------------
_JUNK = re.compile(r"^[\s♪♫\-\u2013\u2014.,!?…'\"()\[\]]*$")


def norm_text(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


def split_line(line: dict[str, Any], cfg: LyricsConfig) -> list[dict[str, Any]]:
    """Split one ASR line at long word gaps / every max_words words. Translations stay on the
    first piece only when the line was not split (a split line gets its English from the LLM)."""
    words = [w for w in line.get("words") or [] if len(w) >= 3 and str(w[2]).strip()]
    if len(words) <= 1:
        return [line]
    pieces: list[list[Any]] = [[words[0]]]
    for w in words[1:]:
        prev = pieces[-1][-1]
        if float(w[0]) - float(prev[1]) >= cfg.split_gap_s or len(pieces[-1]) >= cfg.max_words:
            pieces.append([w])
        else:
            pieces[-1].append(w)
    if len(pieces) == 1:
        return [line]
    out = []
    for p in pieces:
        text = " ".join(str(w[2]).strip() for w in p)
        out.append(
            {
                **line,
                "start_s": float(p[0][0]),
                "end_s": float(p[-1][1]),
                "text": text,
                "en": None,
                "roman": None,
                "words": p,
                "split_from": line.get("utterance_id"),
            }
        )
    return out


def clean_lines(lines: Sequence[dict[str, Any]], cfg: LyricsConfig) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for ln in sorted(lines, key=lambda x: float(x["start_s"])):
        text = (ln.get("text") or "").strip()
        if not text or _JUNK.match(text):
            continue
        if kept:
            p = kept[-1]
            overlap = min(p["end_s"], ln["end_s"]) - max(p["start_s"], ln["start_s"])
            if overlap > 0.5 * (ln["end_s"] - ln["start_s"]) and norm_text(p["text"]) == norm_text(
                text
            ):
                continue
        kept.extend(split_line({**ln, "text": text}, cfg))
    for i, ln in enumerate(kept):
        ln["n"] = i + 1
    return kept


# --------------------------------------------------------------------------------------------
# measures
# --------------------------------------------------------------------------------------------
_VOWELS = set("aeiou")


def ending(text: str) -> str | None:
    """Rhyme key of a line: the last word's final vowel group + coda, folded to ASCII."""
    words = norm_text(text).split()
    if not words:
        return None
    w = words[-1]
    i = len(w) - 1
    while i >= 0 and w[i] not in _VOWELS:
        i -= 1
    if i < 0:
        return w[-2:] if len(w) >= 2 else None
    j = i
    while j > 0 and w[j - 1] in _VOWELS:
        j -= 1
    key = w[j:]
    return key if len(key) >= 2 else (w[-2:] if len(w) >= 2 else None)


def rhyme_density(lines: Sequence[dict[str, Any]]) -> float | None:
    ends = [ending(ln.get("roman") or ln.get("text") or "") for ln in lines]
    if len(ends) < 4:
        return None
    hit = [False] * len(ends)
    for i, e in enumerate(ends):
        if e is None:
            continue
        for j in (i + 1, i + 2):
            if j < len(ends) and ends[j] == e:
                hit[i] = hit[j] = True
    return round(sum(hit) / len(ends), 3)


def _similar(a: str, b: str, thr: float) -> bool:
    from rapidfuzz import fuzz

    return bool(a and b and fuzz.ratio(a, b) >= thr)


def repetition_groups(lines: Sequence[dict[str, Any]], thr: float) -> list[list[int]]:
    keys = [norm_text(ln.get("roman") or ln.get("text") or "") for ln in lines]
    groups: list[list[int]] = []
    for i, k in enumerate(keys):
        if len(k) < 3:
            continue
        for g in groups:
            if _similar(keys[g[0]], k, thr):
                g.append(i)
                break
        else:
            groups.append([i])
    return groups


def repetition(
    lines: Sequence[dict[str, Any]], thr: float
) -> tuple[float | None, dict[str, Any] | None]:
    if len(lines) < 3:
        return None, None
    groups = repetition_groups(lines, thr)
    rep = sum(len(g) for g in groups if len(g) >= 2) / len(lines)
    best = max(groups, key=lambda g: (len(g), -g[0]), default=[])
    hook = None
    if len(best) >= 2:
        ln = lines[best[0]]
        hook = {
            "text": ln.get("text"),
            "roman": ln.get("roman"),
            "en": ln.get("en"),
            "lines": [lines[i]["n"] for i in best],
            "occurrences_s": [round(float(lines[i]["start_s"]), 2) for i in best],
            "repetitions": len(best),
        }
    return round(rep, 3), hook


def coverage(lines: Sequence[dict[str, Any]], start: float, end: float) -> float:
    spans = sorted((max(start, ln["start_s"]), min(end, ln["end_s"])) for ln in lines)
    tot, cur = 0.0, None
    for a, b in spans:
        if b <= a:
            continue
        if cur is None or a > cur[1]:
            if cur:
                tot += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur:
        tot += cur[1] - cur[0]
    return round(tot / max(end - start, 1e-6), 3)


# --------------------------------------------------------------------------------------------
# the LLM answer
# --------------------------------------------------------------------------------------------
class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _clamp01(v: Any) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


class Scored(_M):
    score: float = Field(description="0..1")
    why: str

    @field_validator("score", mode="before")
    @classmethod
    def _s(cls, v: Any) -> float:
        return _clamp01(v)


class Chant(Scored):
    phrase: str | None = Field(description="the phrase a crowd would shout, or null")


class Imagery(Scored):
    images: list[str] = Field(description="up to 5 concrete images in the words (English)")


class ArcPoint(_M):
    lines: str = Field(description="line range, e.g. '1-8'")
    family: str = Field(description="emotion family")
    valence: float = Field(description="-1..1")
    note: str

    @field_validator("valence", mode="before")
    @classmethod
    def _v(cls, v: Any) -> float:
        try:
            return max(-1.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.0


class Quote(_M):
    line: int = Field(description="line number")
    why: str


class Fit(Scored):
    situational: bool = Field(
        description="true if the song arises from the situation; false if forced"
    )


class Translation(_M):
    line: int
    en: str


class Explicit(_M):
    flag: bool
    why: str


class SongAnalysis(_M):
    title: str | None = Field(description="the song's title if you can identify it, else null")
    title_confidence: float = Field(description="0..1; low unless the lyrics or credits match")
    title_basis: str = Field(description="how the title was matched (credits, lyrics, known song)")
    singers: list[str] = Field(description="only names from CREDITED SINGERS")
    lyricist: str | None = Field(description="only a name from CREDITED LYRICISTS, or null")
    song_type: str
    presentation: str = Field(description="performance | background | mixed")
    theme: str = Field(description="one or two sentences")
    imagery: Imagery
    emotional_arc: list[ArcPoint]
    singability: Scored
    chantability: Chant
    quotable_lines: list[Quote]
    cultural_resonance: Scored
    explicit: Explicit
    narrative_fit: Fit
    translations: list[Translation] = Field(description="English for the lines marked [no en]")

    @field_validator("title_confidence", mode="before")
    @classmethod
    def _tc(cls, v: Any) -> float:
        return _clamp01(v)


def schema(song_types: Sequence[str], families: Sequence[str]) -> dict[str, Any]:
    from amm.llm.schema import strict_schema

    s = strict_schema(SongAnalysis)
    s["properties"]["song_type"] = {"type": "string", "enum": list(song_types)}
    s["properties"]["presentation"] = {
        "type": "string",
        "enum": ["performance", "background", "mixed"],
    }
    defs = s.get("$defs") or s.get("definitions") or {}
    if "ArcPoint" in defs:
        defs["ArcPoint"]["properties"]["family"] = {"type": "string", "enum": list(families)}
    return s


def validate_answer(
    a: SongAnalysis,
    n_lines: int,
    singers: Sequence[str],
    lyricists: Sequence[str],
    song_types: Sequence[str],
) -> SongAnalysis:
    """Keep only credited names, known types and real line numbers."""
    from rapidfuzz import fuzz, process, utils

    def pick(name: str, pool: Sequence[str]) -> str | None:
        if not pool or not name:
            return None
        m = process.extractOne(
            name, list(pool), scorer=fuzz.token_sort_ratio, processor=utils.default_process
        )
        return str(m[0]) if m and m[1] >= 88 else None

    a.singers = list(dict.fromkeys(x for x in (pick(s, singers) for s in a.singers) if x))
    a.lyricist = pick(a.lyricist or "", lyricists)
    if a.song_type not in song_types:
        a.song_type = "other"
    if a.presentation not in ("performance", "background", "mixed"):
        a.presentation = "mixed"
    a.quotable_lines = [q for q in a.quotable_lines if 1 <= q.line <= n_lines][:5]
    a.translations = [t for t in a.translations if 1 <= t.line <= n_lines]
    if a.title is not None and not a.title.strip():
        a.title = None
    return a


# --------------------------------------------------------------------------------------------
# evidence
# --------------------------------------------------------------------------------------------
def tc(t: float) -> str:
    t = round(t)
    return (
        f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"
    )


def lines_text(lines: Sequence[dict[str, Any]], max_lines: int) -> str:
    out = []
    for ln in lines[:max_lines]:
        parts = [f"{ln['n']:>3} {tc(ln['start_s'])}", ln["text"]]
        if ln.get("roman") and ln["roman"] != ln["text"]:
            parts.append(f"/ {ln['roman']}")
        parts.append(f"= {ln['en']}" if ln.get("en") else "[no en]")
        out.append(" ".join(parts))
    if len(lines) > max_lines:
        out.append(f"(+{len(lines) - max_lines} more lines)")
    return "\n".join(out) or "(no lyrics transcribed: judge from the context and music)"


def evidence(
    film: dict[str, Any],
    song: dict[str, Any],
    lines: Sequence[dict[str, Any]],
    context: dict[str, Any],
    credits: dict[str, Any],
    max_lines: int,
) -> str:
    af = song.get("audio_features") or {}
    audio = (
        f"{af.get('tempo_bpm') or 0:.0f} BPM, {af.get('key')} {af.get('mode')}, "
        f"energy {af.get('energy')}, danceability {af.get('danceability')}, "
        f"valence {af.get('valence')}; moods {af.get('moods') or {}}; "
        f"genres {[g[0] for g in af.get('genres') or []][:3]}; "
        f"instruments {[g[0] for g in af.get('instruments') or []][:4]}"
        if af
        else "(not analysed)"
    )
    cs = credits.get("songs") or {}
    credited = "; ".join(
        f'"{t}" (singers: {", ".join(v["singers"]) or "?"}; '
        f"lyrics: {', '.join(v['lyricists']) or '?'})"
        for t, v in cs.items()
    )
    det = song.get("data") or {}
    return (
        f"FILM: {film['title']} ({film.get('year') or '?'}), language {film.get('language') or '?'}"
        f", music by {', '.join(credits.get('composers') or []) or '?'}\n"
        f"CREDITED SONG TITLES: {credited or '(none read)'}\n"
        f"CREDITED SINGERS: {', '.join(credits.get('singers') or []) or '(none)'}\n"
        f"CREDITED LYRICISTS: {', '.join(credits.get('lyricists') or []) or '(none)'}\n\n"
        f"SONG #{song['idx'] + 1} of {film.get('n_songs')}: "
        f"{tc(song['start_s'])}-{tc(song['end_s'])}"
        f" ({song['end_s'] - song['start_s']:.0f} s, {det.get('kind', 'song')}), "
        f"{100 * song['start_s'] / max(film.get('duration_s') or 1, 1):.0f}% into the film"
        + (" (in the end credits)" if det.get("in_end_credits") else "")
        + f"\nDetection: {det.get('rationale', '')}\n"
        f"Provisional type: {song.get('song_type')}; presentation guess: {song.get('presentation')}"
        f" ({det.get('presentation_why', '')})\nAUDIO: {audio}\n\n"
        f"STORY CONTEXT:\n{context.get('text') or '(no scene analysis)'}\n\n"
        f"LYRICS (number, time, original / romanized = English):\n{lines_text(lines, max_lines)}"
    )
