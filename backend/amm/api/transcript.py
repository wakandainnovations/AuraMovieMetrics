"""The transcript (P07): utterances with words, translation and speakers, paginated by time.

`GET /api/movies/{id}/transcript?from=&to=&kind=&speaker=&q=&limit=&cursor=`

- `from`/`to` (s) select utterances overlapping the window, in time order.
- `limit` caps a page; `next_cursor` (an utterance index) continues the same query, and
  `next_from_s` is where the next page starts in time.
- `kind`: dialogue | lyrics | all (default all). `speaker`: a voice cluster (S1, S2…).
- `who`: who said what (P10): a character key (`person:12`, `cluster:3`, `name:…`) or a
  character id; `who=unresolved` lists the lines nobody is named for.
- `q`: case- and diacritic-insensitive search over the original, romanized and English text.

The response also carries the speaker list, the people speaking (avatar, name, character,
dialogue metrics: P10), the language shares and the subtitle check (when the stages ran), so
the UI needs one request.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.emotion import compact
from amm.api.movies import _get_movie, latest_outputs
from amm.api.speakers import character_index
from amm.api.timeline import _cached_json, _etag, _window
from amm.core.config import Settings, get_settings
from amm.core.storage import UnsafePathError, movie_dir, safe_child
from amm.db.models import Utterance
from amm.services.speaker_derive import load_speakers
from amm.services.speech_text import fold

router = APIRouter(tags=["transcript"])


class UtteranceOut(BaseModel):
    id: int
    idx: int
    start_s: float
    end_s: float
    kind: str
    speaker: str | None = Field(description="Diarization cluster (S1…)")
    person_id: int | None
    character: str | None = Field(description="The speaking character's name (or label)")
    speaker_key: str | None = Field(None, description="Character key of the named speaker")
    character_id: int | None = Field(None, description="The speaking character (P10)")
    speaker_label: str | None = None
    speaker_confidence: float | None = None
    speaker_source: str | None = Field(None, description="visual | voice | line | manual | none")
    speaker_rationale: str | None = None
    language: str | None
    text_original: str
    text_roman: str | None
    text_en: str | None
    words: list[list[Any]] = Field(description="[start_s, end_s, word, probability]")
    confidence: float | None
    overlap: bool
    source: str
    translation: dict[str, Any]
    code_mix: dict[str, Any]
    flags: list[str]
    match: list[str] | None = Field(None, description="Fields matching `q` (search only)")
    emotion: dict[str, Any] | None = Field(
        None, description="Fused expressed emotion of the line (P11): face + voice + text"
    )
    impact: dict[str, Any] | None = Field(
        None, description="Dialogue impact (P13 LLM): {kinds: {punch: 0.8, …}, top, why, scene}"
    )


class Speaker(BaseModel):
    id: str
    talk_s: float
    lines: int
    first_s: float


class SpeakingPerson(BaseModel):
    key: str
    label: str
    character_id: int | None = None
    name: str | None = None
    actor: str | None = None
    thumb_url: str | None = None
    photo_url: str | None = None
    rank: int | None = None
    is_lead: bool = False
    dialogue_s: float
    lines: int
    words: int
    wpm: float
    longest_monologue: dict[str, Any] | None = None
    clusters: list[str] = Field(default_factory=list)


class TranscriptResponse(BaseModel):
    movie_id: int
    from_s: float | None
    to_s: float | None
    count: int
    items: list[UtteranceOut]
    next_cursor: int | None
    next_from_s: float | None
    speakers: list[Speaker]
    people: list[SpeakingPerson] = Field(default_factory=list)
    resolved_share: float | None = None
    languages: dict[str, float]
    film_language: str | None
    asr_backend: str | None
    diarization_backend: str | None
    translation_provider: str | None
    subtitle_check: list[dict[str, Any]]


def _out(
    r: Utterance, match: list[str] | None = None, chars: dict[str, dict[str, Any]] | None = None
) -> UtteranceOut:
    d = r.data or {}
    sp = d.get("speaker_id") or {}
    ch = (chars or {}).get(sp.get("key") or "") or {}
    return UtteranceOut(
        id=r.id,
        idx=r.idx,
        start_s=r.start_s,
        end_s=r.end_s,
        kind=r.kind,
        speaker=r.speaker_cluster,
        person_id=r.person_id,
        character=r.character,
        speaker_key=sp.get("key"),
        character_id=ch.get("character_id"),
        speaker_label=ch.get("label") or sp.get("label"),
        speaker_confidence=sp.get("confidence"),
        speaker_source=sp.get("source"),
        speaker_rationale=sp.get("rationale"),
        language=r.language,
        text_original=r.text_original,
        text_roman=r.text_roman,
        text_en=r.text_en,
        words=list(r.words or []),
        confidence=r.confidence,
        overlap=r.overlap,
        source=r.source,
        translation=d.get("translation") or {},
        code_mix=d.get("code_mix") or {},
        flags=list(d.get("flags") or []),
        match=match,
        emotion=compact(d.get("emotion") or {}),
        impact=dict(r.impact) if r.impact else None,
    )


def _speakers(settings: Settings, movie_id: int, outs: dict[str, dict[str, Any]]) -> list[Speaker]:
    rel = (outs.get("diarization") or {}).get("diarization_json")
    if not rel:
        return []
    try:
        path = safe_child(movie_dir(settings.amm_data_dir, movie_id), rel)
        data = json.loads(path.read_text("utf-8"))
    except (UnsafePathError, OSError, json.JSONDecodeError):
        return []
    return [
        Speaker(**{k: s[k] for k in ("id", "talk_s", "lines", "first_s")})
        for s in data.get("speakers", [])
    ]


@router.get("/movies/{movie_id}/transcript", response_model=TranscriptResponse)
def transcript(
    movie_id: int,
    request: Request,
    t_from: float | None = Query(None, alias="from"),
    t_to: float | None = Query(None, alias="to"),
    kind: Literal["all", "dialogue", "lyrics"] = "all",
    speaker: str | None = Query(None, max_length=32),
    who: str | None = Query(None, max_length=96, description="character key or id"),
    q: str | None = Query(None, min_length=1, max_length=200),
    limit: int = Query(2000, ge=1, le=10_000),
    cursor: int | None = Query(None, ge=0, description="`next_cursor` of the previous page"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    _get_movie(session, movie_id)
    _window(t_from, t_to)
    stmt: Select[Any] = select(Utterance).where(Utterance.movie_id == movie_id)
    if t_from is not None:
        stmt = stmt.where(Utterance.end_s > t_from)
    if t_to is not None:
        stmt = stmt.where(Utterance.start_s < t_to)
    if kind != "all":
        stmt = stmt.where(Utterance.kind == kind)
    if speaker:
        stmt = stmt.where(Utterance.speaker_cluster == speaker)
    chars = character_index(session, movie_id)
    if who:
        key = who
        if who.isdigit():
            key = next((k for k, c in chars.items() if c["character_id"] == int(who)), "-")
        if who == "unresolved":
            nobody = Utterance.data["speaker_id"]["key"].as_string().is_(None)
            stmt = stmt.where(Utterance.kind == "dialogue", nobody)
        else:
            stmt = stmt.where(Utterance.data["speaker_id"]["key"].as_string() == key)
    if cursor is not None:
        stmt = stmt.where(Utterance.idx >= cursor)
    stmt = stmt.order_by(Utterance.idx)

    items: list[UtteranceOut] = []
    nxt: Utterance | None = None
    if q:
        needle = fold(q.strip())
        for r in session.scalars(stmt):
            fields = {
                "text_original": r.text_original,
                "text_roman": r.text_roman,
                "text_en": r.text_en,
            }
            hit = [k for k, v in fields.items() if v and needle in fold(v)]
            if not hit:
                continue
            if len(items) == limit:
                nxt = r
                break
            items.append(_out(r, hit, chars))
    else:
        rows = list(session.scalars(stmt.limit(limit + 1)))
        nxt = rows[limit] if len(rows) > limit else None
        items = [_out(r, None, chars) for r in rows[:limit]]

    outs = latest_outputs(session, movie_id)
    sdoc = load_speakers(movie_dir(settings.amm_data_dir, movie_id))
    people = [
        SpeakingPerson(**{**{k: p.get(k) for k in SpeakingPerson.model_fields if k in p},
                          **{k: v for k, v in (chars.get(key) or {}).items()
                             if k in SpeakingPerson.model_fields and v is not None},
                          "key": key, "words": int(p.get("words") or 0),
                          "wpm": float(p.get("wpm") or 0)})
        for key, p in ((sdoc or {}).get("people") or {}).items()
    ]  # fmt: skip
    asr, diar, trans, qc = (
        outs.get(k) or {} for k in ("asr", "diarization", "translate", "transcript_qc")
    )
    payload = TranscriptResponse(
        movie_id=movie_id,
        from_s=t_from,
        to_s=t_to,
        count=len(items),
        items=items,
        next_cursor=nxt.idx if nxt else None,
        next_from_s=nxt.start_s if nxt else None,
        speakers=_speakers(settings, movie_id, outs),
        people=people,
        resolved_share=(sdoc or {}).get("resolved_share"),
        languages=asr.get("language_share") or {},
        film_language=asr.get("film_language"),
        asr_backend=asr.get("backend"),
        diarization_backend=diar.get("backend"),
        translation_provider=trans.get("provider"),
        subtitle_check=qc.get("tracks") or [],
    )
    return _cached_json(request, _etag("transcript", payload.model_dump()), lambda: payload)
