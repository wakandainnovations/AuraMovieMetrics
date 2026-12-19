"""Interval data for the timeline: one generic `Segment` shape over many sources.

DB-backed kinds (filled by later stages): shot, scene, region, song, utterance, audio_class,
audio_event, bgm_cue, bgm_drop (points expanded from `bgm_cues.data.drops`), face_track.
File-backed kinds: chapter, subtitle (WebVTT cues) from the ingest outputs; reaction (virtual
audience reaction markers and attention-drop windows, `audience/reactions.json`, P14).

Paths in `data` (keyframes) are relative to the movie's data dir; the client serves them through
`/api/movies/{id}/media/<path>`.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from amm.core.storage import UnsafePathError, safe_child
from amm.db.models import (
    AudioEvent,
    AudioSegment,
    BgmCue,
    FaceTrack,
    Region,
    Scene,
    Shot,
    Song,
    Utterance,
)
from amm.services.cinematography import scene_brief, shot_brief


@dataclass
class Segment:
    id: str
    kind: str
    start_s: float
    end_s: float
    label: str | None = None
    group: str | None = None  # lane key (speaker, person, theme…) for lane tracks
    data: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------------------------
# DB kinds
# --------------------------------------------------------------------------------------------
def _shot(r: Shot) -> Segment:
    return Segment(
        f"shot:{r.idx}",
        "shot",
        r.start_s,
        r.end_s,
        f"Shot {r.idx + 1}",
        None,
        {
            "idx": r.idx,
            "shot_type": r.shot_type,
            "camera_motion": r.camera_motion,
            "motion_energy": r.motion_energy,
            "brightness": r.brightness,
            "saturation": r.saturation,
            "transition_in": r.transition_in,
            "confidence": r.boundary_confidence,
            "keyframes": [
                {"kind": k.get("kind"), "t": k.get("t"), "webp": k.get("webp"), "jpg": k.get("jpg")}
                for k in (r.keyframe_files or [])
                if isinstance(k, dict)
            ],
            "visual": shot_brief(r.clip_tags or {}, r.cinematography or {}),
        },
    )


@lru_cache(maxsize=1)
def _type_catalog() -> dict[str, tuple[str, str]]:
    """scene type id -> (label, group), from scene_types.yaml."""
    from amm.taxonomy.loader import load_scene_types

    return {t.id: (t.label, t.group) for t in load_scene_types().scene_types}


def _scene(r: Scene) -> Segment:
    cat = _type_catalog()
    types = []
    for t in r.scene_types or []:
        if isinstance(t, dict):
            label, group = cat.get(str(t.get("type")), (None, None))
            types.append({**t, "label": label, "group": group})
    types.sort(key=lambda t: -float(t.get("confidence") or 0))
    top = types[0] if types else None
    if top and top.get("type"):
        label = str(top.get("label") or top["type"]).replace("_", " ")
    elif r.region:
        label = REGION_LABELS.get(r.region, r.region.replace("_", " ").capitalize())
    else:
        label = f"Scene {r.idx + 1}"
    b = r.boundary or {}
    return Segment(
        f"scene:{r.idx}",
        "scene",
        r.start_s,
        r.end_s,
        label,
        None,
        {
            "idx": r.idx,
            "scene_types": types,
            "location": r.location,
            "time_of_day": r.time_of_day,
            "summary": r.summary,
            # induced (P14) when it exists, else the expressed emotion (P11)
            "dominant_emotion": (r.audience_emotion or {}).get("dominant")
            or (r.expressed_emotion or {}).get("dominant"),
            "expressed_emotion": _emotion_brief(r.expressed_emotion or {}),
            "confidence": r.confidence,
            "source": r.source,
            "region": r.region,
            "shot_count": len(r.shot_ids or []),
            "rationale": b.get("rationale"),
            "boundary_source": b.get("source"),
            "signals": b.get("signals") or {},
            "visual": scene_brief(r.visual or {}),
            # P13 (LLM scene understanding)
            **_llm_brief(r),
            # P14 (virtual audience + scores)
            "audience": _audience_brief(r.audience_emotion or {}),
            "engagement": _engagement_brief(r.engagement or {}),
            "scores": scores_brief(r.scores or {}),
        },
    )


def _audience_brief(a: dict[str, Any]) -> dict[str, Any] | None:
    if not a.get("family"):
        return None
    return {k: a.get(k) for k in ("family", "nuance", "intensity", "families", "rationale")}


def _engagement_brief(e: dict[str, Any]) -> dict[str, Any] | None:
    if e.get("mean") is None:
        return None
    return {k: e.get(k) for k in ("mean", "min", "max", "p90", "slope_per_min", "drop_risk_share",
                                  "peak", "dip")}  # fmt: skip


def scores_brief(sc: dict[str, Any]) -> dict[str, Any] | None:
    """The headline numbers of `scenes.scores` (P14); the full breakdown is
    `GET /movies/{id}/scenes/{idx}/scores`."""
    if not sc.get("emotion"):
        return None

    def v(x: Any) -> Any:
        return (x or {}).get("value")

    rb = sc.get("rubric") or None
    return {
        "emotion": v(sc.get("emotion")),
        "craft": v(sc.get("craft_overall")),
        "rubric": {"id": rb["id"], "label": rb["label"], "value": rb["value"]} if rb else None,
        "memorability": v(sc.get("memorability")),
        "skippable": v(sc.get("skippable")),
        "novelty": v(sc.get("novelty")),
        "drag": bool((sc.get("drag") or {}).get("flag")),
    }


def _llm_brief(r: Scene) -> dict[str, Any]:
    a = r.llm_analysis or {}
    if not a.get("summary"):
        return {"llm": None}
    nf = a.get("narrative_function") or {}
    meta = a.get("meta") or {}
    return {
        "genre_mix": dict(r.genre_mix or {}),
        "llm": {
            "summary": a.get("summary"),
            "narrative_function": nf.get("primary"),
            "narrative_secondary": nf.get("secondary") or [],
            "narrative_why": nf.get("why"),
            "expressed": a.get("expressed_emotion"),
            "induced": a.get("induced_emotion"),
            "tonality": a.get("tonality") or [],
            "key_characters": a.get("key_characters") or [],
            "links": a.get("links") or [],
            "open_threads": a.get("open_threads") or [],
            "model": meta.get("model"),
            "prompt": meta.get("prompt"),
        },
    }


def _emotion_brief(e: dict[str, Any]) -> dict[str, Any] | None:
    if not e.get("family"):
        return None
    return {k: e.get(k) for k in ("family", "nuance", "intensity", "valence", "arousal", "neutral",
                                  "rationale")} | {
        "families": e.get("families") or {},
        "nuances": e.get("nuances") or {},
        "sources": {s: {"share": v.get("share"), "family": v.get("family"),
                        "intensity": v.get("intensity")}
                    for s, v in (e.get("sources") or {}).items()},
        "peak": e.get("peak"),
    }  # fmt: skip


REGION_LABELS = {
    "opening_credits": "Opening credits",
    "title_card": "Title card",
    "end_credits": "End credits",
}


def _region(r: Region) -> Segment:
    return Segment(
        f"region:{r.id}",
        "region",
        r.start_s,
        r.end_s,
        REGION_LABELS.get(r.kind, r.kind.replace("_", " ").capitalize()),
        r.kind,
        {"kind": r.kind, "confidence": r.confidence, "source": r.source, "evidence": r.data},
    )


def _song(r: Song) -> Segment:
    return Segment(
        f"song:{r.id}",
        "song",
        r.start_s,
        r.end_s,
        r.title or f"Song {(r.idx or 0) + 1}",
        r.presentation,
        {
            "idx": r.idx,
            "singers": list(r.singers or []),
            "song_type": r.song_type,
            "composer": r.composer,
            "kind": (r.data or {}).get("kind"),
            "overall": ((r.scores or {}).get("overall") or {}).get("value"),
            "hook": ((r.scores or {}).get("hook") or {}).get("occurrences_s"),
            "structure": [
                {"label": x.get("label"), "start_s": x.get("start_s"), "end_s": x.get("end_s")}
                for x in (r.audio_features or {}).get("structure") or []
            ],
        },
    )


def _utterance(r: Utterance) -> Segment:
    """Words are left out here (the transcript endpoint has them); `group` is the speaker lane:
    the character P10 named, else the voice cluster. Lyrics have no speaker."""
    return Segment(
        f"utterance:{r.id}",
        "utterance",
        r.start_s,
        r.end_s,
        r.text_en or r.text_original,
        r.character or r.speaker_cluster,
        {
            "idx": r.idx,
            "kind": r.kind,
            "speaker_cluster": r.speaker_cluster,
            "person_id": r.person_id,
            "character": r.character,
            "language": r.language,
            "text_original": r.text_original,
            "text_roman": r.text_roman,
            "text_en": r.text_en,
            "confidence": r.confidence,
            "overlap": r.overlap,
            "source": r.source,
            # P10: who is speaking (character key, how it was decided, confidence)
            "speaker_key": ((r.data or {}).get("speaker_id") or {}).get("key"),
            "speaker_source": ((r.data or {}).get("speaker_id") or {}).get("source"),
            "speaker_confidence": ((r.data or {}).get("speaker_id") or {}).get("confidence"),
            "impact": dict(r.impact) if r.impact else None,  # P13
        },
    )


AUDIO_CLASS_LABELS = {
    "speech": "Speech",
    "speech_over_music": "Speech over music",
    "singing": "Singing",
    "music": "Music",
    "effects": "Effects",
    "silence": "Silence",
}


def _audio_class(r: AudioSegment) -> Segment:
    d = r.data or {}
    return Segment(
        f"audio_class:{r.id}",
        "audio_class",
        r.start_s,
        r.end_s,
        AUDIO_CLASS_LABELS.get(r.label, r.label),
        r.label,
        {
            "class": r.label,
            "confidence": r.confidence,
            "scores": d.get("scores") or {},
            "rationale": d.get("rationale"),
        },
    )


def _audio_event(r: AudioEvent) -> Segment:
    d = r.data or {}
    return Segment(
        f"audio_event:{r.id}",
        "audio_event",
        r.start_s,
        r.end_s,
        d.get("display") or r.label.replace("_", " ").capitalize(),
        r.label,
        {
            "category": r.label,
            "confidence": r.confidence,
            "source": r.source,
            "group": d.get("group"),
            "icon": d.get("icon"),
            "peak_s": d.get("peak_s"),
            "audioset_top": d.get("audioset_top") or [],
            "rationale": d.get("rationale"),
        },
    )


def _bgm_cue(r: BgmCue) -> Segment:
    d = r.data or {}
    label = r.theme_role or (f"Theme {r.theme_id}" if r.theme_id is not None else "BGM")
    mood = r.mood or {}
    return Segment(
        f"bgm_cue:{r.id}",
        "bgm_cue",
        r.start_s,
        r.end_s,
        label,
        None if r.theme_id is None else str(r.theme_id),
        {
            "theme_id": r.theme_id,
            "theme_role": r.theme_role,
            "energy": r.energy,
            "confidence": r.confidence,
            "recurring": bool(d.get("recurring")),
            "theme_size": d.get("theme_size"),
            "mood": mood,
            "top_mood": next(iter(mood), None),
            "drops": d.get("drops") or [],
            "rationale": d.get("rationale"),
        },
    )


def _bgm_drops(r: BgmCue) -> list[Segment]:
    out = []
    for i, dr in enumerate((r.data or {}).get("drops") or []):
        t = float(dr.get("t", r.start_s))
        out.append(
            Segment(
                f"bgm_drop:{r.id}:{i}",
                "bgm_drop",
                t,
                t,
                "BGM drop",
                None if r.theme_id is None else str(r.theme_id),
                {**dr, "theme_id": r.theme_id, "cue_id": r.id},
            )
        )
    return out


def _face_track(r: FaceTrack) -> Segment:
    """Presence lanes group by character (P09). Tracks of extras or unclustered faces keep their
    cluster (or no) group; the client shows the characters' lanes."""
    group = (
        f"character:{r.character_id}"
        if r.character_id is not None
        else (f"cluster:{r.cluster_id}" if r.cluster_id is not None else None)
    )
    return Segment(
        f"face_track:{r.track_id}",
        "face_track",
        r.start_s,
        r.end_s,
        None,
        group,
        {
            "track_id": r.track_id,
            "cluster_id": r.cluster_id,
            "person_id": r.person_id,
            "character_id": r.character_id,
            "quality": r.quality,
        },
    )


@dataclass(frozen=True)
class _DbKind:
    model: Any
    to_segment: Callable[[Any], Segment]
    order: Any
    # a row that yields several (point) segments, filtered by their own times
    expand: Callable[[Any], list[Segment]] | None = None


DB_KINDS: dict[str, _DbKind] = {
    "shot": _DbKind(Shot, _shot, Shot.idx),
    "scene": _DbKind(Scene, _scene, Scene.idx),
    "region": _DbKind(Region, _region, Region.start_s),
    "song": _DbKind(Song, _song, Song.start_s),
    "utterance": _DbKind(Utterance, _utterance, Utterance.start_s),
    "audio_class": _DbKind(AudioSegment, _audio_class, AudioSegment.start_s),
    "audio_event": _DbKind(AudioEvent, _audio_event, AudioEvent.start_s),
    "bgm_cue": _DbKind(BgmCue, _bgm_cue, BgmCue.start_s),
    "bgm_drop": _DbKind(BgmCue, _bgm_cue, BgmCue.start_s, _bgm_drops),
    "face_track": _DbKind(FaceTrack, _face_track, FaceTrack.start_s),
}
FILE_KINDS = ("chapter", "subtitle", "reaction")
KINDS: tuple[str, ...] = (*DB_KINDS, *FILE_KINDS)


def db_segments(
    session: Session,
    movie_id: int,
    kind: str,
    t_from: float | None,
    t_to: float | None,
    limit: int,
) -> tuple[list[Segment], bool]:
    """Segments of one DB kind overlapping [t_from, t_to). Returns (items, truncated)."""
    spec = DB_KINDS[kind]
    m = spec.model
    stmt: Select[Any] = select(m).where(m.movie_id == movie_id)
    if t_from is not None:
        stmt = stmt.where(m.end_s > t_from)
    if t_to is not None:
        stmt = stmt.where(m.start_s < t_to)
    if spec.expand is not None:  # few rows; expand, then window by the points' own times
        expanded = [
            x for r in session.scalars(stmt.order_by(spec.order, m.id)) for x in spec.expand(r)
        ]
        items = in_window(expanded, t_from, t_to, points=True)
        return items[:limit], len(items) > limit
    rows = list(session.scalars(stmt.order_by(spec.order, m.id).limit(limit + 1)))
    return [spec.to_segment(r) for r in rows[:limit]], len(rows) > limit


# --------------------------------------------------------------------------------------------
# File kinds
# --------------------------------------------------------------------------------------------
REACTIONS_JSON = "audience/reactions.json"
REACTION_LABELS = {"laugh": "Laugh", "whistle": "Whistle / cheer", "applause": "Applause",
                   "gasp": "Gasp", "tears": "Tears", "cringe": "Cringe", "boredom": "Boredom",
                   "drop": "Attention drop"}  # fmt: skip


def reaction_segments(base: Path) -> list[Segment]:
    """Reaction markers (points, group = kind) and attention-drop windows (group `drop`)."""
    import json

    try:
        doc = json.loads(safe_child(base, REACTIONS_JSON).read_text())
    except (OSError, ValueError, UnsafePathError):
        return []
    out = [
        Segment(f"reaction:{i}", "reaction", float(m["t"]), float(m["t"]),
                REACTION_LABELS.get(m["kind"], m["kind"]), m["kind"],
                {"p": m.get("p"), "scene": m.get("scene"), "why": m.get("why"),
                 "inputs": m.get("inputs") or {}})
        for i, m in enumerate(doc.get("markers") or [])
    ]  # fmt: skip
    out += [
        Segment(f"drop:{i}", "reaction", float(d["start_s"]), float(d["end_s"]),
                REACTION_LABELS["drop"], "drop", {"p": d.get("risk"), "peak_s": d.get("peak_s"),
                "why": f"attention-drop risk ≥ threshold for {d['end_s'] - d['start_s']:.0f} s"})
        for i, d in enumerate(doc.get("drops") or [])
    ]  # fmt: skip
    out.sort(key=lambda x: x.start_s)
    return out


def chapter_segments(chapters: Sequence[dict[str, Any]]) -> list[Segment]:
    out = []
    for i, c in enumerate(chapters):
        start, end = float(c.get("start_s") or 0), float(c.get("end_s") or 0)
        out.append(
            Segment(
                f"chapter:{i}",
                "chapter",
                start,
                max(end, start),
                c.get("title") or f"Chapter {i + 1}",
                None,
                {"idx": i},
            )
        )
    return out


def pick_subtitle_track(subtitles: Sequence[dict[str, Any]], requested: int | None) -> int | None:
    """Index into ingest's `subtitles` list: the requested one, else default text, else first."""
    text = [i for i, s in enumerate(subtitles) if s.get("kind") == "text" and s.get("vtt")]
    if requested is not None:
        return requested if requested in text else None
    for i in text:
        if subtitles[i].get("default"):
            return i
    return text[0] if text else None


def subtitle_segments(
    movie_dir: Path, subtitles: Sequence[dict[str, Any]], track: int
) -> list[Segment]:
    sub = subtitles[track]
    try:
        path = safe_child(movie_dir, str(sub["vtt"]))
    except (UnsafePathError, KeyError):
        return []
    if not path.is_file():
        return []
    cues = parse_vtt(path.read_text(encoding="utf-8", errors="replace"))
    lang = sub.get("language")
    return [
        Segment(
            f"subtitle:{track}:{i}",
            "subtitle",
            start,
            end,
            text,
            None,
            {"track": track, "language": lang},
        )
        for i, (start, end, text) in enumerate(cues)
    ]


def in_window(
    items: list[Segment], t_from: float | None, t_to: float | None, points: bool = False
) -> list[Segment]:
    """Items overlapping [t_from, t_to). With `points`, zero-length items count when inside."""
    return [
        s
        for s in items
        if (t_from is None or s.end_s > t_from or (points and s.start_s >= t_from))
        and (t_to is None or s.start_s < t_to)
    ]


# --------------------------------------------------------------------------------------------
# WebVTT
# --------------------------------------------------------------------------------------------
_TS = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE_RE = re.compile(rf"^\s*{_TS}\s*-->\s*{_TS}")
_TAG_RE = re.compile(r"<[^>]*>")


def _secs(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def parse_vtt(text: str) -> list[tuple[float, float, str]]:
    """(start, end, plain text) for each cue. Tags are stripped and entities unescaped; NOTE,
    STYLE and REGION blocks and empty cues are skipped."""
    cues: list[tuple[float, float, str]] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("﻿", "")):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        for i, line in enumerate(lines):
            m = _CUE_RE.match(line)
            if not m:
                continue
            g = m.groups()
            start, end = _secs(*g[0:4]), _secs(*g[4:8])
            body = "\n".join(html.unescape(_TAG_RE.sub("", ln)).strip() for ln in lines[i + 1 :])
            body = body.strip()
            if body and end > start:
                cues.append((start, end, body))
            break
    cues.sort(key=lambda c: c[0])
    return cues
