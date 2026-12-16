"""English translation of utterances, batched by scene (P07).

- **whisper**: Whisper's `translate` task on the audio. A scene's consecutive non-English
  utterances are joined into ≤ `window_max_s` windows with `gap_s` of silence between them (so
  Whisper hears the conversation, not isolated fragments); English words are mapped back to
  utterances by their time in the joined audio. An utterance left without words is retried
  alone.
- **llm**: a scene's lines (speaker, language, original text, romanization) plus the previous
  lines with their English as context → `{"lines": [{"id", "en"}]}` (structured output),
  cached by content hash, logged in `llm_calls`.

Each result carries its provenance (`source`, model, window), stored in `utterances.data`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from amm.services import speech_text as stx

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from amm.llm.provider import LLMProvider
    from amm.ml.asr import AsrModel

PROMPT_VERSION = "translate-v1"


@dataclass
class Utt:
    id: int
    start: float
    end: float
    kind: str
    language: str | None
    speaker: str | None
    text: str
    roman: str | None = None


@dataclass
class Result:
    en: str | None
    info: dict[str, Any] = field(default_factory=dict)


def group_by_scene(utts: Sequence[Utt], scenes: Sequence[tuple[float, float]]) -> list[list[Utt]]:
    """Utterances grouped by the scene holding their midpoint (one group if no scenes)."""
    if not scenes:
        return [list(utts)] if utts else []
    import bisect

    starts = [a for a, _ in scenes]
    groups: dict[int, list[Utt]] = {}
    for u in utts:
        k = max(0, bisect.bisect_right(starts, (u.start + u.end) / 2) - 1)
        groups.setdefault(k, []).append(u)
    return [groups[k] for k in sorted(groups)]


def needs_translation(u: Utt) -> bool:
    return bool(u.text.strip()) and u.language not in (None, "en")


# --------------------------------------------------------------------------------------------
# whisper
# --------------------------------------------------------------------------------------------
@dataclass
class Window:
    utts: list[Utt]
    offsets: list[tuple[float, float]]  # each utterance's span in the joined audio
    language: str


def plan_windows(group: Sequence[Utt], max_s: float, gap_s: float, pad_s: float) -> list[Window]:
    out: list[Window] = []
    cur: list[Utt] = []
    t = 0.0

    def flush() -> None:
        nonlocal cur, t
        if cur:
            offs, x = [], 0.0
            for u in cur:
                d = u.end - u.start + 2 * pad_s
                offs.append((x, x + d))
                x += d + gap_s
            lang: dict[str, float] = {}
            for u in cur:
                lang[u.language or ""] = lang.get(u.language or "", 0.0) + u.end - u.start
            out.append(Window(list(cur), offs, max(lang, key=lambda k: lang[k])))
        cur, t = [], 0.0

    for u in group:
        if not needs_translation(u):
            continue
        d = u.end - u.start + 2 * pad_s
        if cur and (t + gap_s + d > max_s or u.kind != cur[-1].kind):
            flush()
        cur.append(u)
        t += d + (gap_s if len(cur) > 1 else 0.0)
    flush()
    return out


def window_audio(
    w: Window, read: Callable[[Utt, float, float], np.ndarray], gap_s: float, pad_s: float, sr: int
) -> np.ndarray:
    parts: list[np.ndarray] = []
    for i, u in enumerate(w.utts):
        if i:
            parts.append(np.zeros(round(gap_s * sr), np.float32))
        x = read(u, max(0.0, u.start - pad_s), u.end + pad_s)
        want = round((w.offsets[i][1] - w.offsets[i][0]) * sr)
        parts.append(np.pad(x[:want], (0, max(0, want - len(x)))).astype(np.float32))
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def drop_repeated_segments(segments: Sequence[Any], lookback: int = 2) -> list[Any]:
    """Whisper's translate task often says a sentence twice (consecutive segments with the same
    text, Maamannan 722 s). Keep the first; drop a segment whose words equal, or are
    contained in, one of the last `lookback` kept segments."""
    kept: list[Any] = []
    recent: list[str] = []
    for sg in segments:
        norm = " ".join(stx.norm_words(sg.text))
        if norm and any(norm == r or f" {norm} " in f" {r} " for r in recent):
            continue
        kept.append(sg)
        if norm:
            recent = [*recent, norm][-lookback:]
    return kept


def _dedupe_sentences(text: str) -> str:
    """Drop a sentence that repeats the one before it ("I think he is scared. I think…")."""
    import re

    parts = [p for p in re.split(r"(?<=[.!?])\s+", text) if p]
    out: list[str] = []
    for p in parts:
        if out and stx.norm_words(p) == stx.norm_words(out[-1]):
            continue
        out.append(p)
    return " ".join(out)


def map_words(w: Window, segments: Sequence[Any], gap_s: float) -> dict[int, list[str]]:
    """English words → utterance index in the window, by the word's midpoint."""
    bounds = [(a - gap_s / 2, b + gap_s / 2) for a, b in w.offsets]
    out: dict[int, list[str]] = {}

    def which(t: float) -> int:
        for k, (a, b) in enumerate(bounds):
            if a <= t < b:
                return k
        return min(
            range(len(bounds)), key=lambda k: min(abs(t - bounds[k][0]), abs(t - bounds[k][1]))
        )

    for s in segments:
        if s.words:
            for wd in s.words:
                if wd.text.strip():
                    out.setdefault(which((wd.start + wd.end) / 2), []).append(wd.text.strip())
        elif s.text.strip():
            out.setdefault(which((s.start + s.end) / 2), []).append(s.text.strip())
    return out


_EN_HALLUCINATIONS = {
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "subtitles by the amara org community",
}


def _clean_en(words: Sequence[str]) -> str | None:
    import re

    text = re.sub(r"\s+([,.!?;:])", r"\1", " ".join(words)).strip()
    keep = stx.collapse_repeats(text.split(), 4)
    text = _dedupe_sentences(" ".join(text.split()[i] for i in keep))
    if not text or " ".join(stx.norm_words(text)) in _EN_HALLUCINATIONS:
        return None
    return text


def whisper_translate(
    model: AsrModel,
    windows: Sequence[Window],
    read: Callable[[Utt, float, float], np.ndarray],
    *,
    gap_s: float,
    pad_s: float,
    temperatures: tuple[float, ...],
    should_stop: Callable[[], bool] = lambda: False,
    on_window: Callable[[int], None] = lambda i: None,
) -> dict[int, Result]:
    from amm.ml.asr import SAMPLE_RATE, DecodeOptions

    opts = DecodeOptions(
        temperatures=temperatures,
        compression_ratio_threshold=2.4,  # English output
        word_timestamps=True,
    )
    out: dict[int, Result] = {}
    retry: list[Utt] = []
    for i, w in enumerate(windows):
        if should_stop():
            raise InterruptedError
        audio = window_audio(w, read, gap_s, pad_s, SAMPLE_RATE)
        segs = model.transcribe(audio, language=w.language, task="translate", opts=opts)
        got = map_words(w, drop_repeated_segments(segs), gap_s)
        for k, u in enumerate(w.utts):
            en = _clean_en(got.get(k, []))
            if en:
                info = {"source": "whisper", "model": model.name, "window": i, "with": len(w.utts)}
                out[u.id] = Result(en, info)
            else:
                retry.append(u)
        on_window(i)
    for u in retry:  # alone, so Whisper cannot fold it into a neighbour
        if should_stop():
            raise InterruptedError
        if u.end - u.start < 0.4:
            out[u.id] = Result(None, {"source": "whisper", "missing": "too_short"})
            continue
        solo = Window([u], [(0.0, u.end - u.start + 2 * pad_s)], u.language or "en")
        segs = model.transcribe(
            window_audio(solo, read, gap_s, pad_s, SAMPLE_RATE),
            language=solo.language,
            task="translate",
            opts=opts,
        )
        en = _clean_en([s.text for s in drop_repeated_segments(segs)])
        info = {"source": "whisper", "model": model.name, "window": "solo"}
        out[u.id] = Result(en, info if en else {**info, "missing": "no_output"})
    return out


# --------------------------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------------------------
SYSTEM = """You translate dialogue and song lyrics from Indian films into English subtitles.

Rules:
- Translate each line on its own; never merge, split, drop or reorder lines. Return every id.
- Natural, spoken English a subtitle viewer reads at a glance. Keep it about as long as the
  original; no explanations, notes or brackets.
- Keep names, places, titles of address that carry meaning (e.g. "Anna", "Sir", "Amma") and
  English words the speaker already used.
- Keep the tone: anger, sarcasm, tenderness, mass dialogue punch. Mild profanity stays mild.
- Lines marked kind=lyrics are song lyrics: translate the meaning in plain English, not rhyme.
- The romanization is a reading aid for the same text; it may be imperfect.
- The previous lines are context only: do not translate them again.
- If a line is not intelligible, translate what you can; never invent content."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "en": {"type": "string"}},
                "required": ["id", "en"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["lines"],
    "additionalProperties": False,
}


def llm_user_prompt(
    batch: Sequence[Utt], context: Sequence[tuple[Utt, str]], language_names: dict[str, str]
) -> str:
    def lang(code: str | None) -> str:
        return language_names.get(code or "", code or "unknown")

    payload = {
        "context": [{"speaker": u.speaker, "text": u.text, "en": en} for u, en in context],
        "lines": [
            {
                "id": u.id,
                "speaker": u.speaker,
                "language": lang(u.language),
                "kind": u.kind,
                "text": u.text,
                **({"romanization": u.roman} if u.roman else {}),
            }
            for u in batch
        ],
    }
    return (
        "Translate these lines from one scene into English. Reply as JSON "
        '{"lines": [{"id": <id>, "en": "<English>"}]}.\n\n'
        + json.dumps(payload, ensure_ascii=False, indent=1)
    )


def llm_translate(
    provider: LLMProvider,
    groups: Sequence[Sequence[Utt]],
    *,
    language_names: dict[str, str],
    context_lines: int,
    max_lines: int,
    cache_dir: Path | None,
    movie_id: int | None,
    sessions: sessionmaker[Session] | None,
    should_stop: Callable[[], bool] = lambda: False,
    on_group: Callable[[int], None] = lambda i: None,
) -> dict[int, Result]:
    from amm.llm.provider import call_json

    out: dict[int, Result] = {}
    history: list[tuple[Utt, str]] = []
    for gi, group in enumerate(groups):
        todo = [u for u in group if needs_translation(u)]
        for b in range(0, len(todo), max_lines):
            if should_stop():
                raise InterruptedError
            batch = todo[b : b + max_lines]
            user = llm_user_prompt(
                batch, history[-context_lines:] if context_lines else [], language_names
            )
            res = call_json(
                provider,
                SYSTEM,
                user,
                SCHEMA,
                max_tokens=min(16000, 400 + 120 * len(batch)),
                cache_dir=cache_dir,
                purpose=PROMPT_VERSION,
                movie_id=movie_id,
                sessions=sessions,
            )
            got = {int(x["id"]): str(x["en"]).strip() for x in res.data.get("lines", [])}
            for u in batch:
                en = got.get(u.id) or None
                info = {
                    "source": "llm",
                    "provider": res.provider,
                    "model": res.model,
                    "cached": res.cached,
                    "scene_group": gi,
                }
                out[u.id] = Result(en, info if en else {**info, "missing": "not_returned"})
        for u in group:
            en_text = out[u.id].en if u.id in out else (u.text if u.language == "en" else None)
            if en_text:
                history.append((u, en_text))
        on_group(gi)
    return out
