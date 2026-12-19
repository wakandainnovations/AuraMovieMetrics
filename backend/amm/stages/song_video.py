"""song_video: picture features of every song (P15, PLAN §5.4 "Video").

Aesthetics, location diversity, palette, colourfulness, cut rate and beat-cut alignment (cuts
against song_audio's beat grid), choreography energy and dancer sync (P12 pose; songs P12 did
not pose are posed here with RTMO and the pose_energy settings), lead presence, scale (crowds,
big sets) and VFX share (`amm.services.song_video`).

Writes `songs.video_features` and `songs/video.json`.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import numpy as np
from sqlalchemy import select

from amm.db.models import Shot, Song
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import song_video as sv

VIDEO_JSON = "songs/video.json"


class SongVideoConfig(StageConfig):
    beat_tolerance_s: float  # a cut within this of a beat is "on the beat"
    pose: Literal["auto", "reuse", "none"]  # auto: reuse P12 pose, pose uncovered songs here
    pose_cover: float  # P12 pose covering this share of a song is reused


@register
class SongVideoStage(Stage):
    name = "song_video"
    version = "1"
    depends_on = (
        "songs_detect",
        "song_audio",
        "proxy",
        "cinematography",
        "visual_tags",
        "pose_energy",
        "characters",
    )
    resource = "gpu-heavy"
    config_model = SongVideoConfig
    label = "Songs: video"
    description = (
        "Aesthetics, locations, palette, choreography, beat-cut sync, lead presence, scale"
    )

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.series import read_series, series_relpath

        cfg: SongVideoConfig = ctx.config
        mid = ctx.movie.id
        with ctx.db() as s:
            songs = [
                (int(r.id), int(r.idx or 0), float(r.start_s), float(r.end_s))
                for r in s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s))
            ]
            shots = [
                self._shot(r)
                for r in s.scalars(select(Shot).where(Shot.movie_id == mid).order_by(Shot.idx))
            ]
        if not songs:
            return self._write(ctx, [], {}, 0)
        beats: dict[int, list[float]] = {}
        aj = ctx.path("songs/audio.json")
        if aj.is_file():
            for x in json.loads(aj.read_text()).get("songs") or []:
                beats[int(x["id"])] = list(x.get("beats") or [])

        def series(key: str) -> Any:
            p = ctx.path(series_relpath(key))
            return read_series(p) if p.is_file() else None

        pose_s, people_s = series("visual.pose"), series("faces.people")
        leads = (
            (people_s.t, np.nan_to_num(people_s.columns["leads"]))
            if people_s is not None and "leads" in people_s.columns
            else None
        )

        # pose: reuse P12 where it covers the song, else pose here
        pose: dict[int, dict[str, Any]] = {}
        todo: list[tuple[int, float, float]] = []
        for sid, _i, a, b in songs:
            got = self._reuse_pose(pose_s, a, b, cfg.pose_cover) if cfg.pose != "none" else None
            if got is not None:
                pose[sid] = got
            elif cfg.pose == "auto":
                todo.append((sid, a, b))
        posed = 0
        if todo:
            posed = self._pose(ctx, todo, pose)

        feats = {}
        for k, (sid, _i, a, b) in enumerate(songs):
            ctx.check_cancelled()
            ctx.progress(0.85 + 0.1 * k / len(songs), "features")
            feats[sid] = sv.features(
                a, b, shots, beats.get(sid, []), pose.get(sid), leads, cfg.beat_tolerance_s
            )
        return self._write(ctx, songs, feats, posed)

    # ----------------------------------------------------------------------------------------
    @staticmethod
    def _shot(r: Shot) -> sv.ShotIn:
        cin = r.cinematography or {}
        col = cin.get("color") or {}
        single = (r.clip_tags or {}).get("single") or {}

        def top(group: str) -> str | None:
            g = single.get(group) or {}
            if g.get("tag"):
                return str(g["tag"])
            t = g.get("top") or []
            return str(t[0][0]) if t else None

        return sv.ShotIn(
            float(r.start_s),
            float(r.end_s),
            float(r.aesthetic_score) if r.aesthetic_score is not None else None,
            col.get("colourfulness"),
            col.get("saturation"),
            list(col.get("palette") or r.color_palette or [])
            if isinstance(col.get("palette") or r.color_palette, list)
            else [],
            top("location"),
            top("crowd"),
            dict((r.clip_tags or {}).get("on") or {}),
        )

    @staticmethod
    def _reuse_pose(pose_s: Any, a: float, b: float, cover: float) -> dict[str, Any] | None:
        if pose_s is None:
            return None
        sel = (pose_s.t >= a) & (pose_s.t < b)
        e = pose_s.columns["energy"][sel]
        if not sel.any() or np.isfinite(e).mean() < cover:
            return None
        sync = pose_s.columns["sync"][sel]
        ppl = pose_s.columns["people"][sel]
        ok = np.isfinite(e)
        return {
            "energy": round(float(np.mean(e[ok])), 3),
            "sync": round(float(np.nanmean(sync)), 3) if np.isfinite(sync).any() else None,
            "people_median": float(np.median(ppl[ok])) if ok.any() else None,
            "source": "pose_energy",
        }

    def _pose(
        self,
        ctx: StageContext,
        todo: list[tuple[int, float, float]],
        pose: dict[int, dict[str, Any]],
    ) -> int:
        from amm.core.config import get_settings
        from amm.pipeline import default_registry
        from amm.pipeline.profiles import get_pipeline_config
        from amm.stages.pose_energy import PoseEnergyStage

        pcfg = get_pipeline_config().stage_config(
            default_registry(), "pose_energy", ctx.movie.profile
        )
        if pcfg.backend == "none" or "proxy" not in ctx.upstream:
            return 0
        try:
            from amm.ml.pose import RTMO, PoseUnavailable

            model = RTMO(get_settings().amm_model_dir, pcfg.device, pcfg.min_score)
        except (ImportError, OSError, RuntimeError) as exc:
            ctx.log(f"pose unavailable for songs ({exc})", "warning")
            return 0
        except PoseUnavailable as exc:
            ctx.log(f"pose unavailable for songs ({exc})", "warning")
            return 0
        stage = PoseEnergyStage()
        n = 0
        try:
            for k, (sid, a, b) in enumerate(todo):
                ctx.check_cancelled()
                got = stage._span(
                    ctx, pcfg, model, {"kind": "song", "start_s": a, "end_s": b}, k, len(todo)
                )
                sm = got["summary"]
                pose[sid] = {
                    "energy": sm.get("energy"),
                    "sync": sm.get("sync"),
                    "people_median": sm.get("people_median"),
                    "source": "song_video",
                    "samples": sm.get("samples"),
                }
                n += 1
        finally:
            model.close()
        ctx.log(f"posed {n} song(s) P12 had not covered")
        return n

    def _write(
        self,
        ctx: StageContext,
        songs: list[tuple[int, int, float, float]],
        feats: dict[int, dict[str, Any]],
        posed: int,
    ) -> dict[str, Any]:
        with ctx.db() as s:
            for sid, *_ in songs:
                row = s.get(Song, sid)
                if row is not None:
                    row.video_features = feats.get(sid, {})
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(VIDEO_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {"version": self.version, "songs": {str(k): v for k, v in feats.items()}},
                    separators=(",", ":"),
                )
            )
        if songs:
            ctx.log(
                "; ".join(
                    f"#{i + 1}: {feats[sid]['rationale']}" for sid, i, *_ in songs if sid in feats
                )
            )
        return {
            "files": [VIDEO_JSON],
            "video_json": VIDEO_JSON,
            "count": len(songs),
            "metrics": {"songs": len(songs), "posed_here": posed},
        }
