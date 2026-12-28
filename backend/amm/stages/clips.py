"""Stages of the clip graph (P27): the film stages with new dependencies, and declared versions of
the ones that would otherwise have to guess from a whole film.

* `ingest` (audio files): no video stream needed.
* `scenes`: the clip is one scene.
* `identity`: the project's cast list stands in for the credits, and faces tagged in earlier
  clips of the project are references beside the cast photos.
* `scene_understanding`: the model is told it sees one unfinished clip. It is **not** told what the
  director intended, so its reading can be held against the declaration.
* `roles`: declared by the project, no LLM. Without a tagged cast, the face with the most screen
  time is taken as the scene's key role, and the review says so.
* `songs_detect`: a clip declared a song is one song from start to end.
* `clip_review`: the comparison with the reference scenes and the feedback.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
from sqlalchemy import delete, select

from amm.db.models import (
    BgmCue,
    Character,
    Credit,
    Person,
    Scene,
    Shot,
    Song,
    StudioClip,
    StudioProject,
)
from amm.pipeline.stage import NonRetryableError, Stage, StageContext
from amm.services import scenes as scenes_svc
from amm.stages import _llm
from amm.stages.identity import IdentityStage
from amm.stages.ingest import IngestStage
from amm.stages.scenes import ScenesStage
from amm.stages.songs_detect import DETECT_JSON, SongsDetectStage
from amm.stages.story import RolesStage, SceneUnderstandingStage

REVIEW_JSON = "studio/review.json"
ROLES_JSON = "studio/roles.json"
CLIP_NOTE = (
    "NOTE: this is not a whole film. It is one clip of a film still in production: a single scene, "
    "take or song. Its position in the film is unknown, so ignore every percentage of the runtime "
    "and judge the scene types only from what happens in it. Characters may be unnamed."
)


def adapt(cls: type[Stage], deps: tuple[str, ...]) -> type[Stage]:
    """The same stage with other dependencies."""
    return type(cls.__name__, (cls,), {"depends_on": deps, "__module__": cls.__module__})


def load_clip(s: Any, movie_id: int) -> tuple[StudioClip, StudioProject]:
    row = s.execute(
        select(StudioClip, StudioProject)
        .join(StudioProject, StudioProject.id == StudioClip.project_id)
        .where(StudioClip.movie_id == movie_id)
    ).first()
    if row is None:
        raise NonRetryableError("this clip no longer belongs to a project")
    return row[0], row[1]


# --------------------------------------------------------------------------------------------
class AudioIngestStage(IngestStage):
    description = "Validate, fast-hash and probe the audio file"

    def video_stream(self, probe: dict[str, Any]) -> dict[str, Any]:
        from amm.services.media import audio_streams

        if not audio_streams(probe):
            raise NonRetryableError("no audio stream found")
        return {}


class ClipScenesStage(ScenesStage):
    version = "clip-1"
    description = "The clip is one scene"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        with ctx.db() as s:
            shots = list(
                s.execute(
                    select(Shot.idx, Shot.end_s)
                    .where(Shot.movie_id == ctx.movie.id)
                    .order_by(Shot.idx)
                )
            )
            duration = max(float(ctx.movie.duration_s or 0.0), *(float(e) for _, e in shots), 0.0)
            row = scenes_svc.SceneRow(
                0, 0.0, duration, [int(i) for i, _ in shots], 1.0, "auto", {"kind": "clip"}, None
            )
            scenes_svc.persist_scenes(s, ctx.movie.id, [row])
        return {"files": [], "count": 1, "metrics": {"scenes": 1}}


class ClipIdentityStage(IdentityStage):
    version = "clip-1"
    description = "Match faces to the project's cast (photos and faces tagged before)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        with ctx.db() as s:
            _, project = load_clip(s, ctx.movie.id)
            sync_cast(s, ctx.movie.id, project.cast_list)
        return super().run(ctx)

    def _save_refs(self, ctx: StageContext, pids: list[int], embs: list[np.ndarray]) -> None:  # type: ignore[override]
        with ctx.db() as s:
            _, project = load_clip(s, ctx.movie.id)
            tagged = [
                (int(c["person_id"]), np.asarray(f["emb"], np.float32))
                for c in project.cast_list
                for f in c.get("faces") or []
            ]
        pids = [*pids, *(p for p, _ in tagged)]
        embs = [*embs, *(e for _, e in tagged)]
        IdentityStage._save_refs(ctx, pids, embs)


def sync_cast(s: Any, movie_id: int, cast: list[dict[str, Any]]) -> None:
    """The project's cast as this clip's credits: what identity and characters read."""
    s.execute(delete(Credit).where(Credit.movie_id == movie_id, Credit.source == "manual"))
    known = set(
        s.scalars(select(Person.id).where(Person.id.in_([int(c["person_id"]) for c in cast])))
    )
    for i, c in enumerate(cast):
        if int(c["person_id"]) not in known:
            continue
        s.add(
            Credit(
                movie_id=movie_id,
                person_id=int(c["person_id"]),
                raw_name=c["name"],
                role="actor",
                character=c.get("character"),
                billing_order=i,
                source="manual",
                sources=["manual"],
                status="confirmed",
                confidence=1.0,
                data={"rationale": "the project's cast list"},
            )
        )


# --------------------------------------------------------------------------------------------
class ClipUnderstandingStage(SceneUnderstandingStage):
    version = "clip-1"
    depends_on = (
        "scenes",
        "characters",
        "emotion_fusion",
        "cinematography",
        "visual_tags",
        "bgm_cues",
        "audio_events",
    )

    def evidence(self, ctx: StageContext) -> Any:
        ev = super().evidence(ctx)
        # the clip's title usually says what the scene is meant to be: the model must not see it
        ev.title, ev.year, ev.tmdb, ev.note = "Untitled clip", None, {}, CLIP_NOTE
        return ev


class ClipRolesStage(RolesStage):
    version = "clip-1"
    label = "Declared roles"
    description = "Scene type, story roles and the music's role, as declared in the project"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.studio import studio_hash

        return {"studio": studio_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        with ctx.db() as s:
            clip, project = load_clip(s, ctx.movie.id)
            out = declare_roles(s, ctx.movie.id, clip.scene_type, project.cast_list)
        ctx.path("studio").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(ROLES_JSON) as tmp:
            tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))
        for a in out["assumptions"]:
            ctx.log(a, "warning")
        return {"files": [ROLES_JSON], **out, "metrics": {"roles": len(out["roles"])}}


def declare_roles(
    s: Any, movie_id: int, scene_type: str, cast: list[dict[str, Any]]
) -> dict[str, Any]:
    from amm.taxonomy.studio import load_studio

    tax = load_studio()
    role_of = {int(c["person_id"]): c.get("role") for c in cast}
    chars = list(s.scalars(select(Character).where(Character.movie_id == movie_id)))
    roles, assumptions = [], []
    for c in chars:
        c.story_role = role_of.get(int(c.person_id)) if c.person_id else None
        if c.story_role:
            roles.append({"role": c.story_role, "name": c.character_name, "character_id": c.id})
    want = tax.key_role.get(scene_type)
    have = {"secondary_villain": "villain"}
    if want and chars and not any(have.get(r["role"], r["role"]) == want for r in roles):
        free = [c for c in chars if not c.story_role]
        if free:
            top = max(free, key=lambda c: c.screen_time_s)
            top.story_role = want
            name = top.character_name or (top.stats or {}).get("label") or "the main face"
            roles.append({"role": want, "name": name, "character_id": top.id})
            assumptions.append(
                f"No {want} is tagged in this clip, so {name}, the face on screen the longest, "
                f"is taken as the {want}. Tag the faces to correct it."
            )
    for sc in s.scalars(select(Scene).where(Scene.movie_id == movie_id)):
        why = "declared in the project"
        sc.scene_types = [{"type": scene_type, "confidence": 1.0, "why": why, "source": "declared"}]
    cues = list(s.scalars(select(BgmCue).where(BgmCue.movie_id == movie_id)))
    theme = tax.theme_role.get(scene_type)
    for cue in cues:
        cue.theme_role = theme
    if theme and cues:
        assumptions.append(f"All the music in this clip is taken as {theme} music.")
    return {"roles": roles, "assumptions": assumptions}


# --------------------------------------------------------------------------------------------
class ClipSongsStage(SongsDetectStage):
    version = "clip-1"
    description = "A clip declared a song is one song"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services import songs_detect as sd
        from amm.taxonomy.songs import load_songs

        mid, cfg, tax = ctx.movie.id, ctx.config, load_songs()
        with ctx.db() as s:
            clip, _ = load_clip(s, mid)
            is_song, declared = clip.content == "song", clip.scene_type
            s.execute(delete(Song).where(Song.movie_id == mid))
        docs: list[dict[str, Any]] = []
        if is_song:
            end = float(ctx.movie.duration_s or 0.0)
            dance, face = self._dance_faces(
                self._series(ctx, "visual.pose"), self._series(ctx, "faces.people"), 0.0, end, cfg
            )
            pres, why = sd.presentation_guess(dance, face, cfg)
            doc = {
                "idx": 0,
                "start_s": 0.0,
                "end_s": round(end, 2),
                "kind": "song",
                "parts": [[0.0, round(end, 2)]],
                "interruptions": [],
                "evidence": {"dance_share": dance, "face_share": face},
                "presentation_why": why,
                "rationale": "declared a song in the project",
            }
            docs.append(doc)
            with ctx.db() as s:
                s.add(
                    Song(
                        movie_id=mid,
                        idx=0,
                        start_s=0.0,
                        end_s=round(end, 3),
                        song_type=sd.provisional_type({declared: 1.0}, tax, pres),
                        presentation=pres,
                        confidence=1.0,
                        sources={"song_type": "declared", "presentation": "heuristic"},
                        data=doc,
                    )
                )
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(DETECT_JSON) as tmp:
            tmp.write_text(json.dumps({"version": self.version, "songs": docs, "credits": {}}))
        return self._out(docs, len(docs), {})


# --------------------------------------------------------------------------------------------
class ClipReviewConfig(_llm.LLMStageConfig):
    max_lines: int


class ClipReviewStage(Stage):
    name = "clip_review"
    version = "1"
    depends_on = ("roles", "bgm_cues", "song_scores", "audience_model")
    resource = "io"
    config_model = ClipReviewConfig
    label = "Review"
    description = "Scores against the reference scenes, findings and feedback"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.audience import audience_hash, rubrics_hash
        from amm.taxonomy.studio import studio_hash

        return {
            **_llm.fingerprint("studio_feedback", taxonomies=False),
            "studio": studio_hash(),
            "rubrics": rubrics_hash(),
            "audience": audience_hash(),
        }

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.clip_run import run_review

        review = run_review(ctx, (ctx.upstream.get("roles") or {}).get("assumptions") or [])
        ctx.path("studio").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(REVIEW_JSON) as tmp:
            tmp.write_text(json.dumps(review, ensure_ascii=False))
        with ctx.db() as s:
            clip, _ = load_clip(s, ctx.movie.id)
            clip.review = review
        o = review["overall"]
        ctx.log(f"overall {o['score']} (percentile {o['percentile']}): {o['rationale']}")
        return {
            "files": [REVIEW_JSON],
            "metrics": {
                "score": o["score"],
                "percentile": o["percentile"],
                "findings": len(review["findings"]),
                "references": sum(g["refs"]["n"] for g in review["groups"]),
                "feedback": review["feedback"]["source"],
                "cost_usd": review["feedback"].get("cost_usd", 0.0),
            },
        }


# --------------------------------------------------------------------------------------------
# the graphs, in run order: a film stage by name, (stage, new dependencies), or a clip stage
# --------------------------------------------------------------------------------------------
Item = str | type[Stage] | tuple[str | type[Stage], tuple[str, ...]]

_AUDIO: list[Item] = [
    "audio",
    "waveform",
    "audio_separation",
    "audio_segmentation",
    "audio_events",
    "audio_features",
    "bgm_cues",
    "asr",
    "diarization",
]

VIDEO_GRAPH: list[Item] = [
    "ingest",
    "proxy",
    "thumbnails",
    *_AUDIO,
    "shots",
    "shot_embeddings",
    (ClipScenesStage, ("shots", "audio_features", "diarization")),
    "translate",
    "faces",
    "face_tracks",
    "face_clusters",
    (ClipIdentityStage, ("face_clusters", "translate")),
    "active_speaker",
    "speaker_identity",
    ("characters", ("identity", "faces", "scenes", "diarization", "speaker_identity")),
    ("visual_tags", ("shots", "shot_embeddings", "scenes")),
    ("cinematography", ("proxy", "shots", "visual_tags", "faces", "scenes")),
    "facial_emotion",
    "speech_emotion",
    "text_emotion",
    (
        "emotion_fusion",
        (
            "facial_emotion",
            "speech_emotion",
            "text_emotion",
            "active_speaker",
            "characters",
            "bgm_cues",
            "audio_events",
            "scenes",
            "cinematography",
        ),
    ),
    "pose_energy",
    ClipUnderstandingStage,
    ClipRolesStage,
    "audience_model",
    (
        ClipSongsStage,
        ("audio_separation", "audio_segmentation", "audio_features", "translate", "pose_energy",
         "scene_understanding", "roles"),
    ),
    "song_audio",
    "song_lyrics",
    "song_video",
    "song_scores",
    ClipReviewStage,
]  # fmt: skip

AUDIO_GRAPH: list[Item] = [
    AudioIngestStage,
    *_AUDIO,
    (ClipScenesStage, ("audio_features", "diarization")),
    "translate",
    (ClipSongsStage, ("audio_separation", "audio_segmentation", "audio_features", "translate")),
    "song_audio",
    "song_lyrics",
    ("song_scores", ("song_audio", "song_lyrics")),
    (ClipReviewStage, ("bgm_cues", "song_scores")),
]
