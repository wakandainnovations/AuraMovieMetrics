"""song_scores: audio / lyrics / video / placement → overall, "why it works / what to fix",
predicted virality (P15, PLAN §5.4 "Scores"; `amm.services.song_scores`, taxonomy/songs.yaml).

Placement reads the Virtual Audience (P14 `audience.engagement`): engagement before / during /
after each song and the speed-breaker risk. The hook scored is the stronger of the audio hook
(song_audio) and the lyric hook (the most repeated line, song_lyrics).

Writes `songs.scores`, `songs.placement` and `songs/scores.json` (the film's songs ranked).
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
from sqlalchemy import select

from amm.db.models import Song
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import song_scores as ss

SCORES_JSON = "songs/scores.json"


class SongScoresConfig(StageConfig):
    lyric_hook_min_reps: int  # a repeated lyric line counts as a hook from this many repeats
    drop_risk_at: float  # P14 risk at or above this is a "phone-check" second


def combined_hook(
    audio: dict[str, Any], lyrics: dict[str, Any], start: float, min_reps: int
) -> dict[str, Any] | None:
    ah = (audio or {}).get("hook")
    lh = (lyrics or {}).get("lyric_hook")
    chant = (((lyrics or {}).get("analysis") or {}).get("chantability") or {}).get("score")
    cands = []
    if ah:
        cands.append(
            {
                "source": "audio",
                "strength": float(ah["strength"]),
                "repetitions": int(ah["repetitions"]),
                "time_to_hook_s": float(ah["time_to_hook_s"]),
                "start_s": ah.get("start_s"),
                "occurrences_s": ah.get("occurrences_s"),
            }
        )
    if lh and int(lh.get("repetitions") or 0) >= min_reps:
        reps = int(lh["repetitions"])
        strength = 0.6 * float(np.clip((reps - 1) / 5, 0, 1)) + 0.4 * (
            0.5 if chant is None else float(chant)
        )
        occ = lh.get("occurrences_s") or []
        cands.append(
            {
                "source": "lyrics",
                "strength": round(strength, 3),
                "repetitions": reps,
                "time_to_hook_s": round(float(occ[0]) - start, 1) if occ else None,
                "start_s": occ[0] if occ else None,
                "occurrences_s": occ,
                "text": lh.get("text"),
                "en": lh.get("en"),
            }
        )
    if not cands:
        return None
    best = max(cands, key=lambda c: c["strength"])
    return {**best, "candidates": [c["source"] for c in cands]}


@register
class SongScoresStage(Stage):
    name = "song_scores"
    version = "2"
    depends_on = ("song_audio", "song_lyrics", "song_video", "audience_model")
    resource = "cpu"
    config_model = SongScoresConfig
    label = "Songs: scores"
    description = (
        "Audio / lyrics / video / placement → overall, why it works, what to fix, virality"
    )

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.songs import songs_hash

        return {"songs_taxonomy": songs_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.series import read_series, series_relpath
        from amm.taxonomy.songs import load_songs

        cfg: SongScoresConfig = ctx.config
        tax = load_songs()
        mid = ctx.movie.id
        with ctx.db() as s:
            rows = list(s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s)))
            songs: list[dict[str, Any]] = [
                {
                    "id": int(r.id),
                    "idx": int(r.idx or 0),
                    "start_s": float(r.start_s),
                    "end_s": float(r.end_s),
                    "title": r.title,
                    "song_type": r.song_type,
                    "presentation": r.presentation,
                    "audio": dict(r.audio_features or {}),
                    "lyrics": dict(r.lyrics or {}),
                    "video": dict(r.video_features or {}),
                }
                for r in rows
            ]
        p = ctx.path(series_relpath("audience.engagement"))
        eng = None
        if p.is_file():
            sd = read_series(p)
            eng = ss.EngagementSeries(sd.t, sd.columns["engagement"], sd.columns.get("risk"))
        else:
            ctx.log("no engagement curve: placement without engagement", "warning")
        spans = [(x["start_s"], x["end_s"]) for x in songs]
        duration = float(ctx.movie.duration_s or (max(b for _, b in spans) if spans else 0.0))
        out: dict[int, dict[str, Any]] = {}
        places: dict[int, dict[str, Any]] = {}
        for x in songs:
            pl = ss.placement(
                x["start_s"], x["end_s"], eng, spans, duration, tax.placement, cfg.drop_risk_at
            )
            hook = combined_hook(x["audio"], x["lyrics"], x["start_s"], cfg.lyric_hook_min_reps)
            feats = {
                "audio": {**x["audio"], "hook": hook},
                "lyrics": x["lyrics"],
                "video": x["video"],
                "placement": pl,
            }
            sc = ss.score_song(feats, tax, x["presentation"])
            sc["hook"] = hook
            out[x["id"]], places[x["id"]] = sc, pl
        with ctx.db() as s:
            for x in songs:
                r = s.get(Song, x["id"])
                if r is not None:
                    r.scores, r.placement = out[x["id"]], places[x["id"]]
        ranked = sorted(songs, key=lambda x: -(out[x["id"]]["overall"]["value"] or -1))
        doc = {
            "version": self.version,
            "taxonomy": tax.version,
            "songs": [
                {
                    "idx": x["idx"],
                    "title": x["title"],
                    "start_s": x["start_s"],
                    "end_s": x["end_s"],
                    "overall": out[x["id"]]["overall"]["value"],
                    **{
                        k: out[x["id"]][k]["value"]
                        for k in ("audio", "lyrics", "video", "placement")
                    },
                    "virality": out[x["id"]]["virality"]["value"],
                }
                for x in ranked
            ],
        }
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(SCORES_JSON) as tmp:
            tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        if songs:
            ctx.log(
                "; ".join(
                    f"#{x['idx'] + 1} {x['title'] or '(untitled)'}: "
                    f"overall {out[x['id']]['overall']['value']}, "
                    + ", ".join(
                        f"{k} {out[x['id']][k]['value']}"
                        for k in ("audio", "lyrics", "video", "placement")
                    )
                    + f", virality {out[x['id']]['virality']['value']}"
                    for x in songs
                )
            )
        return {
            "files": [SCORES_JSON],
            "scores_json": SCORES_JSON,
            "count": len(songs),
            "metrics": {
                "songs": len(songs),
                "overall": [out[x["id"]]["overall"]["value"] for x in songs],
            },
        }
