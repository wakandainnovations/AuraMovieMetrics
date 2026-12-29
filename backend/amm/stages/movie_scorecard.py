"""movie_scorecard: the movie-level metrics and the virtual-audience rating (P17, PLAN.md §5.6).

Reads the audience steps (P14), scenes with their scores, reaction markers, songs (P15),
characters with their face tracks and face emotions, dialogue lines, audio events and the LLM
story calls (P13, when present) and the film judgement. Writes one `movie_scorecards` row per
scorecard version and `scorecard/scorecard.json`. No models and no LLM
calls: it takes about a second.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import delete, select

from amm.db.models import (
    AudioEvent,
    Character,
    FaceTrack,
    Movie,
    MovieScorecard,
    Scene,
    Song,
    Utterance,
)
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import movie_scorecard as ms
from amm.stages.audience_model import STEPS_PARQUET

SCORECARD_JSON = "scorecard/scorecard.json"
REACTIONS_JSON = "audience/reactions.json"
AUDIENCE_SUMMARY = "audience/summary.json"
FACE_EMOTIONS = "emotion/faces.parquet"


class MovieScorecardConfig(StageConfig):
    skip_regions: list[str]
    presence_bins: int


def _json(path: Path) -> dict[str, Any]:
    try:
        doc: dict[str, Any] = json.loads(path.read_text())
        return doc
    except (OSError, json.JSONDecodeError):
        return {}


def _types(raw: list[Any] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for t in raw or []:
        if isinstance(t, dict) and t.get("type"):
            k = str(t["type"])
            out[k] = max(out.get(k, 0.0), float(t.get("confidence") or 0.0))
    return out


def _val(d: Any) -> float | None:
    v = (d or {}).get("value") if isinstance(d, dict) else None
    return float(v) if isinstance(v, (int, float)) else None


@register
class MovieScorecardStage(Stage):
    name = "movie_scorecard"
    version = ms.SCORECARD_VERSION
    depends_on = ("scene_scores", "song_scores", "film_judgement")
    resource = "cpu"
    config_model = MovieScorecardConfig
    label = "Movie scorecard"
    description = "Arc and shape, structure, balance, songs, craft, risk and the 0-10 rating"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.scorecard import scorecard_hash

        return {"scorecard": scorecard_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.taxonomy.loader import load_emotions, load_scene_types
        from amm.taxonomy.scorecard import load_scorecard

        cfg: MovieScorecardConfig = ctx.config
        tx = load_scorecard()
        mid = ctx.movie.id
        ctx.progress(0.05, "loading")
        steps = self._steps(ctx)
        reactions = _json(ctx.path(REACTIONS_JSON))
        summary = _json(ctx.path(AUDIENCE_SUMMARY))
        face_emo = self._face_emotions(ctx)

        with ctx.db() as s:
            movie = s.get(Movie, mid)
            story = dict((movie.story if movie else None) or {})
            scenes = [
                ms.SceneIn(
                    idx=int(r.idx),
                    start=float(r.start_s),
                    end=float(r.end_s),
                    types=_types(r.scene_types),
                    region=r.region,
                    scores=r.scores or {},
                    engagement=r.engagement or {},
                    audience=r.audience_emotion or {},
                    llm=r.llm_analysis or {},
                    summary=r.summary,
                )
                for r in s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
            ]
            spans: dict[int, list[tuple[float, float]]] = {}
            track_char: dict[int, int] = {}
            for tr in s.execute(
                select(
                    FaceTrack.track_id, FaceTrack.start_s, FaceTrack.end_s, FaceTrack.character_id
                ).where(FaceTrack.movie_id == mid, FaceTrack.character_id.is_not(None))
            ):
                spans.setdefault(int(tr.character_id), []).append(
                    (float(tr.start_s), float(tr.end_s))
                )
                track_char[int(tr.track_id)] = int(tr.character_id)
            emo_by_char: dict[int, Counter[tuple[str, str]]] = {}
            inten: dict[int, list[float]] = {}
            for track, fam, nu, it in face_emo:
                c = track_char.get(track)
                if c is not None:
                    emo_by_char.setdefault(c, Counter())[(fam, nu)] += 1
                    inten.setdefault(c, []).append(it)
            chars = [
                ms.CharIn(
                    id=c.id,
                    name=c.character_name or (c.stats or {}).get("label") or f"#{c.id}",
                    role=c.story_role
                    or (None if story.get("roles") else (c.stats or {}).get("lead_role")),
                    screen_s=float(c.screen_time_s or 0),
                    dialogue_s=(c.stats or {}).get("dialogue_s"),
                    lead_rank=c.lead_rank,
                    first_s=c.first_appearance_s,
                    spans=spans.get(c.id, []),
                    emotions=emo_by_char.get(c.id, Counter()),
                    intensity=float(np.mean(inten[c.id])) if inten.get(c.id) else None,
                )
                for c in s.scalars(select(Character).where(Character.movie_id == mid))
            ]
            songs = [
                ms.SongIn(
                    idx=int(r.idx or 0),
                    start=float(r.start_s),
                    end=float(r.end_s),
                    title=r.title,
                    presentation=r.presentation,
                    overall=_val((r.scores or {}).get("overall")),
                    virality=_val((r.scores or {}).get("virality")),
                    speed_breaker=(r.placement or {}).get("speed_breaker_risk"),
                )
                for r in s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s))
            ]
            lines = [
                ms.LineIn(
                    t=float(r.start_s),
                    text=r.text_en or r.text_original or "",
                    kinds={
                        str(k): float(v) for k, v in ((r.impact or {}).get("kinds") or {}).items()
                    },
                    language=r.language,
                )
                for r in s.scalars(
                    select(Utterance)
                    .where(Utterance.movie_id == mid, Utterance.kind == "dialogue")
                    .order_by(Utterance.start_s)
                )
            ]
            events = [
                (float(r.start_s), str(r.label), float(r.confidence))
                for r in s.execute(
                    select(AudioEvent.start_s, AudioEvent.label, AudioEvent.confidence).where(
                        AudioEvent.movie_id == mid
                    )
                )
            ]
        duration = max(
            float(ctx.movie.duration_s or 0.0), max((x.end for x in scenes), default=0.0)
        )
        film = ms.FilmIn(
            duration=duration,
            steps=steps,
            scenes=scenes,
            valence={f.id: float(f.valence) for f in load_emotions().families},
            type_labels={t.id: t.label for t in load_scene_types().scene_types},
            markers=list(reactions.get("markers") or []),
            characters=chars,
            songs=songs,
            lines=lines,
            events=events,
            story=story,
            interval_s=(summary.get("film") or {}).get("interval_reset_s"),
            skip_regions=tuple(cfg.skip_regions),
            presence_bins=cfg.presence_bins,
        )
        ctx.progress(0.5, "scoring the film")
        sc = ms.build_scorecard(film, tx)
        rating = sc["rating"]
        with ctx.db() as s:
            s.execute(
                delete(MovieScorecard).where(
                    MovieScorecard.movie_id == mid, MovieScorecard.version == ms.SCORECARD_VERSION
                )
            )
            s.add(
                MovieScorecard(
                    movie_id=mid,
                    version=ms.SCORECARD_VERSION,
                    metrics=sc,
                    segment_rubrics={"segments": sc["segments"]},
                    overall_rating=rating.get("value"),
                    rationale=rating.get("verdict_line"),
                )
            )
        with ctx.atomic(SCORECARD_JSON) as tmp:
            Path(tmp).write_text(json.dumps(sc, separators=(",", ":")))
        shape = sc["arc"]["shape"]
        ctx.log(
            f"rating {rating.get('value')}/10 ({rating.get('verdict')}); arc {shape['label']} "
            f"(r={shape.get('fit')}); {len(sc['arc']['peaks'])} peaks; "
            f"{len(sc['segments'])} segments"
        )
        return {
            "files": [SCORECARD_JSON],
            "scorecard_json": SCORECARD_JSON,
            "metrics": {
                "rating": rating.get("value"),
                "verdict": rating.get("verdict"),
                "arc_shape": shape["id"],
                "arc_fit": shape.get("fit"),
                "peaks": len(sc["arc"]["peaks"]),
                "segments": len(sc["segments"]),
            },
        }

    # -- inputs -------------------------------------------------------------------------------
    def _steps(self, ctx: StageContext) -> dict[str, np.ndarray]:
        import pyarrow.parquet as pq

        rel = ctx.upstream.get("audience_model", {}).get("steps_parquet", STEPS_PARQUET)
        path = ctx.path(rel)
        if not path.is_file():
            return {}
        tab = pq.read_table(path)
        keep = [
            c
            for c in tab.column_names
            if c in ("t", "engagement", "risk") or c.startswith(("i_", "r_"))
        ]
        return {c: tab.column(c).to_numpy() for c in keep}

    @staticmethod
    def _face_emotions(ctx: StageContext) -> list[tuple[int, str, str, float]]:
        import pyarrow.parquet as pq

        path = ctx.path(FACE_EMOTIONS)
        if not path.is_file():
            return []
        tab = pq.read_table(path, columns=["track", "family", "nuance", "intensity"])
        meta = tab.schema.metadata or {}
        fams = json.loads(meta.get(b"families", b"[]"))
        nus = json.loads(meta.get(b"nuances", b"[]"))
        if not fams or not nus:
            return []
        tr, fa, nu, it = (
            tab.column(c).to_numpy() for c in ("track", "family", "nuance", "intensity")
        )
        out = []
        for i in range(len(tr)):
            f, n = int(fa[i]), int(nu[i])
            if 0 <= f < len(fams) and 0 <= n < len(nus) and fams[f] != "neutral":
                out.append((int(tr[i]), str(fams[f]), str(nus[n]), float(it[i])))
        return out
