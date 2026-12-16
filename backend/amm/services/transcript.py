"""Transcript logic shared by the speech stages (P07). Pure functions over plain data; no models.

- **Chunks** (`plan_chunks`): VAD regions packed into ≤ `max_s` windows for Whisper.
- **Language** (`choose_language`): Whisper's distribution restricted to the candidate
  languages, times the movie/film priors.
- **Guards** (`build_line`): hallucination checks on each Whisper segment (no-speech, compression
  ratio per script, log-probability, characters per second, n-gram loops, VAD overlap, foreign
  script, known phrases); a rejected segment keeps its reason.
- **Speakers** (`assign_speakers`): diarization turns mapped onto words; lines split where the
  speaker changes; overlapping speech flagged.
- **Subtitle agreement** (`subtitle_agreement`): WER-ish text agreement and timing offsets.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from amm.ml.vad import Region, overlap_s
from amm.services import speech_text as st
from amm.taxonomy.speech import SpeechTaxonomy


# --------------------------------------------------------------------------------------------
# chunks
# --------------------------------------------------------------------------------------------
@dataclass
class Chunk:
    idx: int
    start: float
    end: float
    kind: str  # dialogue | lyrics
    regions: list[Region] = field(default_factory=list)  # the VAD speech inside it

    @property
    def dur(self) -> float:
        return self.end - self.start


def split_spans(c: Chunk, max_s: float) -> list[tuple[float, float]]:
    """Pieces of a chunk to decode one by one: its VAD regions (clipped to the chunk), each
    cut into equal slices ≤ `max_s`. Pieces under 0.3 s are dropped."""
    import math

    regions = [(max(a, c.start), min(b, c.end)) for a, b in c.regions] or [(c.start, c.end)]
    out: list[tuple[float, float]] = []
    for a, b in regions:
        if b - a < 0.3:
            continue
        n = max(1, math.ceil((b - a) / max_s))
        step = (b - a) / n
        out += [(a + k * step, a + (k + 1) * step) for k in range(n)]
    return out


def plan_chunks(
    regions: Sequence[Region],
    kind: str,
    *,
    max_s: float,
    join_gap_s: float,
    pad_s: float,
    min_s: float,
    first_idx: int = 0,
    duration: float | None = None,
) -> list[Chunk]:
    """Greedy packing: a region joins the current chunk if the gap is ≤ `join_gap_s` and the
    chunk stays ≤ `max_s`. A region longer than `max_s` is cut into equal pieces."""
    pieces: list[Region] = []
    for a, b in sorted(regions):
        if b - a <= max_s:
            pieces.append((a, b))
            continue
        n = math.ceil((b - a) / max_s)
        step = (b - a) / n
        pieces.extend((a + k * step, a + (k + 1) * step) for k in range(n))
    chunks: list[Chunk] = []
    cur: list[Region] = []
    for a, b in pieces:
        if cur and a - cur[-1][1] <= join_gap_s and b - cur[0][0] <= max_s:
            cur.append((a, b))
            continue
        if cur:
            chunks.append(Chunk(0, cur[0][0], cur[-1][1], kind, cur))
        cur = [(a, b)]
    if cur:
        chunks.append(Chunk(0, cur[0][0], cur[-1][1], kind, cur))
    out: list[Chunk] = []
    for c in chunks:
        if c.dur < min_s:
            continue
        lo = max(0.0, c.start - pad_s)
        hi = c.end + pad_s if duration is None else min(duration, c.end + pad_s)
        out.append(Chunk(first_idx + len(out), lo, hi, kind, c.regions))
    return out


# --------------------------------------------------------------------------------------------
# language
# --------------------------------------------------------------------------------------------
def choose_language(
    probs: dict[str, float], candidates: Sequence[str], priors: dict[str, float] | None = None
) -> tuple[str, dict[str, float]]:
    """The most likely candidate after priors; returns (code, renormalised top-3 posterior)."""
    priors = priors or {}
    post = {c: probs.get(c, 0.0) * priors.get(c, 1.0) for c in candidates}
    total = sum(post.values())
    if total <= 0:
        best = max(probs, key=lambda k: probs[k]) if probs else candidates[0]
        return best, {best: 1.0}
    post = {k: v / total for k, v in post.items()}
    top = dict(sorted(post.items(), key=lambda kv: -kv[1])[:3])
    return max(post, key=lambda k: post[k]), {k: round(v, 4) for k, v in top.items()}


def film_language(chunks: Sequence[tuple[str, float]]) -> str | None:
    """Most-spoken language by detected-chunk duration."""
    acc: dict[str, float] = {}
    for lang, dur in chunks:
        acc[lang] = acc.get(lang, 0.0) + dur
    return max(acc, key=lambda k: acc[k]) if acc else None


# --------------------------------------------------------------------------------------------
# lines and guards
# --------------------------------------------------------------------------------------------
@dataclass
class Word:
    s: float
    e: float
    w: str
    p: float


@dataclass
class Line:
    start: float
    end: float
    text: str
    words: list[Word]
    language: str | None
    kind: str = "dialogue"
    source: str = "asr"
    lang_probs: dict[str, float] = field(default_factory=dict)
    asr: dict[str, Any] = field(default_factory=dict)  # avg_logprob, no_speech_prob, cr, …
    flags: list[str] = field(default_factory=list)
    confidence: float | None = None
    speaker: str | None = None
    overlap: bool = False
    speakers_overlapping: list[str] = field(default_factory=list)
    diar: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["words"] = [[round(w.s, 3), round(w.e, 3), w.w, round(w.p, 3)] for w in self.words]
        return d

    @staticmethod
    def from_json(d: dict[str, Any]) -> Line:
        d = dict(d)
        d["words"] = [Word(float(a), float(b), str(c), float(p)) for a, b, c, p in d["words"]]
        return Line(**d)


@dataclass
class Rejected:
    start: float
    end: float
    text: str
    reason: str
    detail: dict[str, Any]


_PUNCT_ONLY = re.compile(r"^[\W_]*$", re.UNICODE)


def _phrase_key(text: str) -> str:
    return " ".join(st.norm_words(text))


def build_line(
    raw: Any,  # amm.ml.asr.RawSegment
    *,
    offset: float,
    language: str,
    lang_probs: dict[str, float],
    kind: str,
    speech: list[Region],
    tax: SpeechTaxonomy,
    chunk_idx: int,
    vad_pad_s: float = 0.3,
    onset_pad_s: float = 0.0,
) -> Line | Rejected:
    """One Whisper segment → a `Line`, or a `Rejected` with the guard that fired."""
    g = tax.guards
    script = tax.script_of_language(language)
    text = raw.text.strip()
    start, end = offset + raw.start, offset + raw.end
    detail = {
        "avg_logprob": round(raw.avg_logprob, 3),
        "no_speech_prob": round(raw.no_speech_prob, 3),
        "compression_ratio": round(raw.compression_ratio, 3),
        "temperature": raw.temperature,
        "chunk": chunk_idx,
    }

    def reject(reason: str, **more: Any) -> Rejected:
        return Rejected(start, end, text, reason, detail | more)

    if not text or _PUNCT_ONLY.match(text) or end - start <= 0.05:
        return reject("empty")
    if raw.no_speech_prob > g.no_speech_prob and raw.avg_logprob < g.no_speech_logprob:
        return reject("no_speech")
    if raw.avg_logprob < g.min_avg_logprob:
        return reject("low_logprob")

    # words (VAD-gated at the edges: Whisper likes to stretch words into silence)
    words = [
        Word(offset + w.start, offset + max(w.end, w.start + 0.02), w.text.strip(), w.prob)
        for w in raw.words
        if w.text.strip()
    ]
    flags: list[str] = []
    if words:
        keep = st.collapse_repeats([w.w for w in words], g.max_ngram_repeats)
        if len(keep) < len(words):
            flags.append("repeats_collapsed")
            words = [words[i] for i in keep]
        while words and overlap_s(words[0].s - vad_pad_s, words[0].e + vad_pad_s, speech) <= 0:
            words.pop(0)
            flags.append("edge_word_outside_vad")
        while words and overlap_s(words[-1].s - vad_pad_s, words[-1].e + vad_pad_s, speech) <= 0:
            words.pop()
            flags.append("edge_word_outside_vad")
        if not words:
            return reject("outside_vad")
        # Whisper's DTW puts a chunk's first word at the start of the audio it was given (the
        # padded VAD edge, ~0.4 s early): no word starts before its speech region's onset
        # (the region start + the VAD's own padding `onset_pad_s`)
        if onset_pad_s > 0:
            snapped = 0
            for w in words:
                onset = _onset(w.s, w.e, speech, onset_pad_s)
                if onset is None:
                    continue
                to = min(onset, w.e - 0.05)  # a short word keeps ≥ 50 ms
                if to > w.s + 1e-3:
                    w.s = to
                    snapped += 1
            if snapped:
                flags.append("start_snapped_to_speech")
        start, end = words[0].s, words[-1].e
        text = _join_words([w.w for w in words], script)
    else:
        toks = text.split()
        keep = st.collapse_repeats(toks, g.max_ngram_repeats)
        if len(keep) < len(toks):
            flags.append("repeats_collapsed")
            text = " ".join(toks[i] for i in keep)

    cr = st.compression_ratio(text)
    detail["compression_ratio_text"] = round(cr, 3)
    # a collapsed repeat keeps its line, unless the segment was mostly loop (> 2x the limit:
    # Maamannan 724 s, ratio 12.3, 8 s of one phrase hiding four real lines)
    limit = g.max_compression(script)
    if raw.compression_ratio > (2 * limit if "repeats_collapsed" in flags else limit):
        return reject("compression_ratio", limit=limit)
    dur = max(end - start, 0.05)
    # letters + digits per second over the wider of the word span and Whisper's segment span
    # (DTW can squeeze words). Combining marks are not counted: an Indic syllable is a letter
    # plus vowel signs / virama, so code points would make Tamil look twice as fast as English.
    nchars = st.letter_count(text)
    cps = nchars / max(dur, raw.end - raw.start, 0.05)
    if (cps > g.max_chars_per_s and nchars >= g.rate_min_chars) or cps > 2 * g.max_chars_per_s:
        return reject("chars_per_s", cps=round(cps, 1))
    vad_share = overlap_s(start, end, speech) / dur
    detail["vad_overlap"] = round(vad_share, 3)
    if vad_share < g.min_vad_overlap:
        return reject("outside_vad")
    if script != "latin":
        shares = st.script_shares(text, tax)
        own = shares.get(script, 0.0) + shares.get("latin", 0.0)
        if shares and own < g.min_script_share:
            return reject("foreign_script", scripts={k: round(v, 2) for k, v in shares.items()})
    key = _phrase_key(text)
    if key in {_phrase_key(p) for p in g.phrases} and (
        raw.no_speech_prob >= g.phrase_min_no_speech or vad_share < g.phrase_min_vad_overlap
    ):
        return reject("known_hallucination")

    probs = [w.p for w in words]
    conf = float(np.mean(probs)) if probs else math.exp(raw.avg_logprob)
    conf *= 1.0 - 0.5 * raw.no_speech_prob
    return Line(
        start=round(start, 3),
        end=round(end, 3),
        text=text,
        words=words,
        language=language,
        kind=kind,
        lang_probs=lang_probs,
        asr=detail,
        flags=flags,
        confidence=round(float(np.clip(conf, 0, 1)), 3),
    )


def _onset(a: float, b: float, speech: list[Region], pad: float) -> float | None:
    """Speech onset (region start + pad) of the region that overlaps [a, b] the most."""
    import bisect

    k = bisect.bisect_right([r[0] for r in speech], b)
    best: tuple[float, float] | None = None
    for lo, hi in speech[max(0, k - 3) : k]:
        ov = min(b, hi) - max(a, lo)
        if ov > 0 and (best is None or ov > best[0]):
            best = (ov, lo + pad)
    return best[1] if best else None


_NO_SPACE_SCRIPTS = {"han", "kana"}


def _join_words(words: Sequence[str], script: str) -> str:
    sep = "" if script in _NO_SPACE_SCRIPTS else " "
    text = sep.join(words)
    return re.sub(r"\s+([,.!?;:…।])", r"\1", text).strip()


def dedupe_lines(lines: list[Line], max_overlap: float = 0.5) -> list[Line]:
    """Drop a line that repeats the previous one's text and overlaps it in time (chunk edges)
    or that is the third+ consecutive identical line (a loop across segments)."""
    out: list[Line] = []
    run = 0
    for ln in sorted(lines, key=lambda x: x.start):
        if out and _phrase_key(ln.text) == _phrase_key(out[-1].text):
            prev = out[-1]
            ov = min(ln.end, prev.end) - max(ln.start, prev.start)
            run += 1
            if ov > max_overlap * min(ln.end - ln.start, prev.end - prev.start) or run >= 2:
                continue
        else:
            run = 0
        out.append(ln)
    return out


# --------------------------------------------------------------------------------------------
# speakers
# --------------------------------------------------------------------------------------------
@dataclass
class Turn:
    start: float
    end: float
    speaker: str
    margin: float | None = None  # cosine margin best - second (embedding backends)


def _speaker_at(
    turns: Sequence[Turn], starts: Sequence[float], a: float, b: float
) -> dict[str, float]:
    import bisect

    out: dict[str, float] = {}
    k = max(0, bisect.bisect_right(starts, a) - 1)
    # turns may overlap (pyannote): scan back a little for long earlier turns
    k = max(0, k - 8)
    while k < len(turns) and turns[k].start < b:
        t = turns[k]
        ov = min(b, t.end) - max(a, t.start)
        if ov > 0:
            out[t.speaker] = out.get(t.speaker, 0.0) + ov
        k += 1
    return out


def assign_speakers(
    lines: Sequence[Line],
    turns: Sequence[Turn],
    *,
    min_run_words: int,
    min_run_s: float,
    overlap_min_s: float,
    max_snap_s: float = 1.0,
) -> list[Line]:
    """Speaker per word (max overlap with turns; nearest turn within `max_snap_s` if none),
    then lines are split into runs of one speaker. Runs shorter than `min_run_words` words and
    `min_run_s` seconds are absorbed by a neighbour. Lyrics lines are left as they are."""
    turns = sorted(turns, key=lambda t: t.start)
    starts = [t.start for t in turns]
    out: list[Line] = []
    for ln in lines:
        if ln.kind != "dialogue" or not turns:
            out.append(ln)
            continue
        units = ln.words or [Word(ln.start, ln.end, ln.text, ln.confidence or 1.0)]
        labels: list[str | None] = []
        overlaps: list[list[str]] = []
        for w in units:
            cover = _speaker_at(turns, starts, w.s, w.e)
            if not cover:
                cover = _speaker_at(turns, starts, w.s - max_snap_s, w.e + max_snap_s)
            labels.append(max(cover, key=lambda k: cover[k]) if cover else None)
            overlaps.append(sorted(k for k, v in cover.items() if v >= overlap_min_s))
        labels = _fill(labels)
        runs = _runs(labels)
        runs = _absorb_short(runs, units, min_run_words, min_run_s)
        if len(runs) == 1 or not ln.words:
            spk = runs[0][2] if runs else None
            sub = _clone(ln, ln.words, spk, overlaps)
            out.append(sub)
            continue
        for a, b, spk in runs:
            ws = ln.words[a:b]
            sub = _clone(ln, ws, spk, overlaps[a:b])
            sub.flags = [*ln.flags, "split_at_speaker_change"]
            out.append(sub)
    return out


def _fill(labels: list[str | None]) -> list[str | None]:
    last: str | None = None
    out = list(labels)
    for i, x in enumerate(out):
        if x is None:
            out[i] = last
        else:
            last = x
    nxt: str | None = None
    for i in range(len(out) - 1, -1, -1):
        if out[i] is None:
            out[i] = nxt
        else:
            nxt = out[i]
    return out


def _runs(labels: Sequence[str | None]) -> list[tuple[int, int, str | None]]:
    runs: list[tuple[int, int, str | None]] = []
    for i, x in enumerate(labels):
        if runs and runs[-1][2] == x:
            runs[-1] = (runs[-1][0], i + 1, x)
        else:
            runs.append((i, i + 1, x))
    return runs


def _absorb_short(
    runs: list[tuple[int, int, str | None]], units: Sequence[Word], min_words: int, min_s: float
) -> list[tuple[int, int, str | None]]:
    def short(r: tuple[int, int, str | None]) -> bool:
        return r[1] - r[0] < min_words and units[r[1] - 1].e - units[r[0]].s < min_s

    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, r in enumerate(runs):
            if not short(r):
                continue
            # merge into the longer neighbour
            left = runs[i - 1] if i > 0 else None
            right = runs[i + 1] if i + 1 < len(runs) else None
            tgt = (
                left
                if (left and (not right or left[1] - left[0] >= right[1] - right[0]))
                else right
            )
            assert tgt is not None
            spk = tgt[2]
            runs[i] = (r[0], r[1], spk)
            merged: list[tuple[int, int, str | None]] = []
            for x in runs:
                if merged and merged[-1][2] == x[2]:
                    merged[-1] = (merged[-1][0], x[1], x[2])
                else:
                    merged.append(x)
            runs = merged
            changed = True
            break
    return runs


def _clone(ln: Line, words: list[Word], spk: str | None, overlaps: list[list[str]]) -> Line:
    others = sorted({s for o in overlaps for s in o} - {spk}) if spk else []
    script_join = " ".join(w.w for w in words)
    text = re.sub(r"\s+([,.!?;:…।])", r"\1", script_join).strip() if words else ln.text
    return Line(
        start=round(words[0].s if words else ln.start, 3),
        end=round(words[-1].e if words else ln.end, 3),
        text=text,
        words=list(words),
        language=ln.language,
        kind=ln.kind,
        source=ln.source,
        lang_probs=ln.lang_probs,
        asr=ln.asr,
        flags=list(ln.flags),
        confidence=ln.confidence,
        speaker=spk,
        overlap=bool(others),
        speakers_overlapping=others,
        diar=dict(ln.diar),
    )


def rename_speakers(
    lines: list[Line], turns: list[Turn]
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Raw cluster ids → S1..SN by talk time (turns), and a speaker summary."""
    talk: dict[str, float] = {}
    first: dict[str, float] = {}
    for t in turns:
        talk[t.speaker] = talk.get(t.speaker, 0.0) + t.end - t.start
        first[t.speaker] = min(first.get(t.speaker, math.inf), t.start)
    for ln in lines:
        if ln.speaker and ln.speaker not in talk:
            talk[ln.speaker] = ln.end - ln.start
            first[ln.speaker] = min(first.get(ln.speaker, math.inf), ln.start)
    order = [s for s, _ in sorted(talk.items(), key=lambda kv: (-kv[1], first.get(kv[0], 0)))]
    mapping = {raw: f"S{i + 1}" for i, raw in enumerate(order)}
    counts: Counter[str] = Counter(ln.speaker for ln in lines if ln.speaker)
    summary = [
        {
            "id": mapping[raw],
            "raw": raw,
            "talk_s": round(talk.get(raw, 0.0), 2),
            "lines": counts.get(raw, 0),
            "first_s": round(first.get(raw, 0.0), 2),
        }
        for raw in order
    ]
    for ln in lines:
        if ln.speaker:
            ln.speaker = mapping.get(ln.speaker, ln.speaker)
        ln.speakers_overlapping = [mapping.get(s, s) for s in ln.speakers_overlapping]
    return mapping, summary


# --------------------------------------------------------------------------------------------
# subtitle agreement
# --------------------------------------------------------------------------------------------
@dataclass
class Cue:
    start: float
    end: float
    text: str


def _line_words(ln: Any, which: str) -> list[tuple[float, str]]:
    """(time, normalised word) for an utterance-like object with start/end/text."""
    text = getattr(ln, which) or ""
    ws = st.norm_words(text)
    if not ws:
        return []
    span = max(ln.end - ln.start, 1e-3)
    return [(ln.start + span * (i + 0.5) / len(ws), w) for i, w in enumerate(ws)]


def subtitle_agreement(
    lines: Sequence[Any],
    cues: Sequence[Cue],
    *,
    which: str = "text",
    window_s: float = 60.0,
    match_within_s: float = 3.0,
    min_jaccard: float = 0.5,
) -> dict[str, Any]:
    """How well our lines agree with a subtitle track: windowed WER (cue text as reference),
    time coverage both ways, and start/end offsets of confidently matched cue ↔ line pairs."""
    if not cues:
        return {"cues": 0}
    hyp = sorted(w for ln in lines for w in _line_words(ln, which))
    ref = sorted(w for c in cues for w in _line_words(c, "text"))
    end = max([c.end for c in cues] + [ln.end for ln in lines] + [0.0])
    errors = 0
    n_ref = 0
    windows: list[dict[str, float]] = []
    hi_t = np.array([t for t, _ in hyp]) if hyp else np.zeros(0)
    ri_t = np.array([t for t, _ in ref]) if ref else np.zeros(0)
    t = 0.0
    while t < end:
        rw = [w for (_, w) in ref[np.searchsorted(ri_t, t) : np.searchsorted(ri_t, t + window_s)]]
        hw = [w for (_, w) in hyp[np.searchsorted(hi_t, t) : np.searchsorted(hi_t, t + window_s)]]
        if rw:
            e = st.edit_distance(rw, hw)
            errors += e
            n_ref += len(rw)
            windows.append({"t": t, "wer": round(e / len(rw), 3), "ref_words": len(rw)})
        t += window_s

    def covered(a: Sequence[Any], b: Sequence[Any]) -> float:
        bs = sorted((x.start, x.end) for x in b)
        from amm.ml.vad import merge

        mb = merge(bs)
        tot = sum(x.end - x.start for x in a)
        return sum(overlap_s(x.start, x.end, mb) for x in a) / tot if tot else 0.0

    # timing: cue ↔ line pairs whose words agree
    d_start: list[float] = []
    d_end: list[float] = []
    starts = [ln.start for ln in lines]
    import bisect

    for c in cues:
        cw = set(st.norm_words(c.text))
        if len(cw) < 2:
            continue
        k0 = bisect.bisect_left(starts, c.start - match_within_s)
        best: tuple[float, Any] | None = None
        for ln in lines[k0:]:
            if ln.start > c.end + match_within_s:
                break
            lw = set(st.norm_words(getattr(ln, which) or ""))
            if not lw:
                continue
            jac = len(cw & lw) / len(cw | lw)
            if jac >= min_jaccard and (best is None or jac > best[0]):
                best = (jac, ln)
        if best:
            d_start.append(best[1].start - c.start)
            d_end.append(best[1].end - c.end)

    def stats(x: list[float]) -> dict[str, float | None]:
        if not x:
            return {"median": None, "median_abs": None, "p90_abs": None}
        a = np.array(x)
        return {
            "median": round(float(np.median(a)), 3),
            "median_abs": round(float(np.median(np.abs(a))), 3),
            "p90_abs": round(float(np.percentile(np.abs(a), 90)), 3),
        }

    return {
        "cues": len(cues),
        "wer": round(errors / n_ref, 3) if n_ref else None,
        "ref_words": n_ref,
        "hyp_words": len(hyp),
        "cue_time_covered": round(covered(cues, lines), 3),
        "line_time_covered": round(covered(lines, cues), 3),
        "matched": len(d_start),
        "start_offset_s": stats(d_start),
        "end_offset_s": stats(d_end),
        "windows": windows,
    }


# --------------------------------------------------------------------------------------------
# scene features
# --------------------------------------------------------------------------------------------
def scene_features(
    lines: Sequence[Line], duration: float, top_speakers: int = 6, top_langs: int = 3
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Per-second transcript features for the scenes stage: speech density, top speakers'
    shares, top languages' shares (the transcript continuity signal compares windows)."""
    n = max(1, math.ceil(duration))
    t = np.arange(n) + 0.5
    dia = [ln for ln in lines if ln.kind == "dialogue"]
    spk = Counter(ln.speaker for ln in dia if ln.speaker)
    lang = Counter(ln.language for ln in dia if ln.language)
    cols: dict[str, np.ndarray] = {"speech": np.zeros(n, np.float32)}
    for s, _ in spk.most_common(top_speakers):
        cols[f"spk_{s}"] = np.zeros(n, np.float32)
    for lg, _ in lang.most_common(top_langs):
        cols[f"lang_{lg}"] = np.zeros(n, np.float32)
    for ln in dia:
        a, b = max(0, int(ln.start)), min(n, math.ceil(ln.end))
        for k in range(a, b):
            ov = min(ln.end, k + 1) - max(ln.start, k)
            if ov <= 0:
                continue
            cols["speech"][k] += ov
            if f"spk_{ln.speaker}" in cols:
                cols[f"spk_{ln.speaker}"][k] += ov
            if f"lang_{ln.language}" in cols:
                cols[f"lang_{ln.language}"][k] += ov
    for v in cols.values():
        np.clip(v, 0, 1, out=v)
    return t, cols
