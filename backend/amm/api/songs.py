"""Songs (P15).

* `GET /api/movies/{id}/songs`: every song (in film order) with its headline numbers: span,
  title / singers / lyricist / composer (+ where each came from), type, presentation, the four
  sub-scores + overall + virality, music features for the radar, structure + hook, and video
  briefs. Lyrics lines are left out (see below).
* `GET /api/movies/{id}/songs/{idx}`: one song in full: every feature with inputs and
  rationale, detection evidence, placement, scores (criteria, why it works / what to fix) and
  the lyrics lines with word times (original, romanized, English).
* `GET /api/movies/{id}/songs/lyrics`: the lyric lines of every song (with word times), for the
  Screening Room's karaoke panel.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from amm.api.deps import get_session
from amm.api.movies import _get_movie
from amm.db.models import Song

router = APIRouter(tags=["songs"])


def _v(scores: dict[str, Any], key: str) -> float | None:
    x = scores.get(key) or {}
    return x.get("value") if isinstance(x, dict) else None


def radar(af: dict[str, Any], scores: dict[str, Any]) -> list[dict[str, Any]]:
    """Music-feature radar axes, each 0..1 (None when not measured)."""

    def ramp(x: Any, lo: float, hi: float) -> float | None:
        if x is None:
            return None
        return round(max(0.0, min(1.0, (float(x) - lo) / (hi - lo))), 3)

    hook = scores.get("hook") or af.get("hook") or {}
    mem = (af.get("melodic_memorability") or {}).get("value")
    return [
        {"axis": "energy", "label": "Energy", "value": af.get("energy")},
        {"axis": "danceability", "label": "Danceability", "value": af.get("danceability")},
        {"axis": "valence", "label": "Positivity", "value": af.get("valence")},
        {
            "axis": "tempo",
            "label": "Tempo",
            "value": ramp(af.get("tempo_bpm"), 60, 180),
            "raw": af.get("tempo_bpm"),
        },
        {"axis": "hook", "label": "Hook", "value": hook.get("strength")},
        {"axis": "memorability", "label": "Memorability", "value": mem},
        {
            "axis": "clarity",
            "label": "Vocal clarity",
            "value": ramp(af.get("vocal_clarity_db"), -10, 10),
            "raw": af.get("vocal_clarity_db"),
        },
    ]


def brief(r: Song) -> dict[str, Any]:
    af, sc, vf, ly = r.audio_features or {}, r.scores or {}, r.video_features or {}, r.lyrics or {}
    an = ly.get("analysis") or {}
    return {
        "id": r.id,
        "idx": r.idx,
        "start_s": r.start_s,
        "end_s": r.end_s,
        "title": r.title,
        "singers": list(r.singers or []),
        "lyricist": r.lyricist,
        "composer": r.composer,
        "song_type": r.song_type,
        "presentation": r.presentation,
        "kind": (r.data or {}).get("kind"),
        "confidence": r.confidence,
        "sources": r.sources or {},
        "scores": {
            "overall": _v(sc, "overall"),
            "audio": _v(sc, "audio"),
            "lyrics": _v(sc, "lyrics"),
            "video": _v(sc, "video"),
            "placement": _v(sc, "placement"),
            "virality": _v(sc, "virality"),
        },
        "rationale": (sc.get("overall") or {}).get("rationale"),
        "why_it_works": sc.get("why_it_works") or [],
        "what_to_fix": sc.get("what_to_fix") or [],
        "radar": radar(af, sc),
        "music": {
            k: af.get(k)
            for k in (
                "backend",
                "tempo_bpm",
                "key",
                "mode",
                "energy",
                "danceability",
                "valence",
                "moods",
                "genres",
                "instruments",
                "mood_tags",
                "loudness_lufs",
                "vocal_clarity_db",
                "vocal",
            )
        },
        "structure": af.get("structure") or [],
        "hook": sc.get("hook") or af.get("hook"),
        "theme": an.get("theme"),
        "lyrics_language": ly.get("language"),
        "lyric_lines": len(ly.get("lines") or []),
        "video": {
            k: vf.get(k)
            for k in (
                "aesthetic",
                "palette",
                "location_diversity",
                "locations",
                "choreo_energy",
                "dancer_sync",
                "lead_presence",
                "scale",
                "cut_rate_per_min",
                "beat_cut",
            )
        },
        "placement": r.placement or {},
    }


def lines(r: Song) -> list[dict[str, Any]]:
    out = []
    for ln in (r.lyrics or {}).get("lines") or []:
        out.append(
            {
                "n": ln.get("n"),
                "start_s": ln.get("start_s"),
                "end_s": ln.get("end_s"),
                "text": ln.get("text"),
                "roman": ln.get("roman"),
                "en": ln.get("en"),
                "words": [[w[0], w[1], w[2]] for w in ln.get("words") or [] if len(w) >= 3],
            }
        )
    return out


def _songs(session: Session, movie_id: int) -> list[Song]:
    return list(
        session.scalars(select(Song).where(Song.movie_id == movie_id).order_by(Song.start_s))
    )


@router.get("/movies/{movie_id}/songs")
def list_songs(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_movie(session, movie_id)
    items = [brief(r) for r in _songs(session, movie_id)]
    return {"movie_id": movie_id, "count": len(items), "items": items}


@router.get("/movies/{movie_id}/songs/lyrics")
def all_lyrics(movie_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_movie(session, movie_id)
    return {
        "movie_id": movie_id,
        "songs": [
            {
                "idx": r.idx,
                "title": r.title,
                "start_s": r.start_s,
                "end_s": r.end_s,
                "language": (r.lyrics or {}).get("language"),
                "lines": lines(r),
            }
            for r in _songs(session, movie_id)
        ],
    }


@router.get("/movies/{movie_id}/songs/{idx}")
def get_song(movie_id: int, idx: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_movie(session, movie_id)
    r = session.scalar(select(Song).where(Song.movie_id == movie_id, Song.idx == idx))
    if r is None:
        raise HTTPException(404, f"song {idx} not found")
    ly = dict(r.lyrics or {})
    ly.pop("lines", None)
    return {
        **brief(r),
        "lines": lines(r),
        "audio_features": r.audio_features or {},
        "video_features": r.video_features or {},
        "lyrics": ly,
        "score_detail": r.scores or {},
        "detection": r.data or {},
    }
