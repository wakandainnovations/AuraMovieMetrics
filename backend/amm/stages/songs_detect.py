"""songs_detect: full songs (P15, PLAN §5.4) from singing / music evidence, lyric lines, scene
types and P06's song regions; merged across instrumental breaks and dialogue interruptions;
performance vs background; composer / singers / lyricists from credits (OCR + TMDB).

Method: `amm.services.songs_detect`. Writes the `songs` rows (idx, span, kind, presentation,
provisional song type, composer, evidence + rationale in `data`, field sources in `sources`) and
`songs/detect.json` (every candidate, kept or dropped, with its evidence).

Titles, and singers / lyricists per song, need the lyrics: the LLM matches them in
`song_lyrics` (constrained to credited names), which updates the rows.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
from sqlalchemy import delete, select

from amm.db.models import Credit, Movie, Person, Region, Scene, Shot, Song, Utterance
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import songs_detect as sd

DETECT_JSON = "songs/detect.json"


class SongsDetectConfig(StageConfig):
    smooth_s: float
    seed_on: float
    seed_min_s: float
    lyric_weight: float
    scene_weight: float
    merge_gap_s: float
    instrumental_gap_s: float
    instrumental_share: float
    interrupt_max_s: float
    same_song_chroma: float
    chroma_window_s: float
    extend_on: float
    intro_max_s: float
    outro_max_s: float
    snap_s: float
    min_song_s: float
    full_song_s: float
    speech_veto: float
    min_vocal_s: float  # seconds of vocals stem (or lyric lines) a song needs
    seed_vocal_share: float  # and a seed needs vocals in this share of its seconds
    edge_novelty_min: float  # an intro / outro stops at a music change this strong (0..1)…
    edge_inside_s: float  # …found up to this far inside the sung edge, too
    edge_novelty_kernel_s: float  # novelty checkerboard half-width
    vocal_on_db: float  # the vocals stem counts as sounding at or above this level…
    vocal_margin_db: float  # …and this far over the dialogue stem
    seed_regions: bool  # P06's song regions count as singing evidence too
    scene_types: list[str]  # P13 scene types that mark a song scene
    min_scene_confidence: float
    dance_energy: float  # a pose sample counts as dancing at energy ≥ this…
    dance_share: float  # …and a song is a performance when dancing covers this share
    face_share: float  # below this face share (and little dance) it is a background song


@register
class SongsDetectStage(Stage):
    name = "songs_detect"
    version = "1"
    depends_on = (
        "audio_separation",
        "audio_segmentation",
        "audio_features",
        "translate",
        "tmdb_enrich",
        "pose_energy",
        "scene_understanding",
        "roles",
    )
    resource = "cpu"
    config_model = SongsDetectConfig
    label = "Songs: detect"
    description = "Full songs from singing, lyrics and scene types; interruptions; performance"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.songs import songs_hash

        return {"songs_taxonomy": songs_hash()}

    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.services.series import read_series, series_relpath
        from amm.taxonomy.songs import load_songs

        cfg: SongsDetectConfig = ctx.config
        tax = load_songs()
        seg = ctx.upstream.get("audio_segmentation", {})
        mid = ctx.movie.id
        cls_path = ctx.path(series_relpath("audio.class"))
        if not seg.get("has_audio", True) or not cls_path.is_file():
            with ctx.db() as s:
                s.execute(delete(Song).where(Song.movie_id == mid))
            ctx.log("no audio classes: no songs", "warning")
            return self._out([], 0, {"reason": "no audio"})

        ctx.progress(0.05, "evidence")
        ac = read_series(cls_path)
        with ctx.db() as s:
            data = self._load(s, mid)
        duration = max(
            float(ctx.movie.duration_s or 0.0),
            float(ac.t[-1]) if ac.t.size else 0.0,
            *(sc["end_s"] for sc in data["scenes"]),
        )
        n = int(np.ceil(duration))
        lyric = sd.span_mask(data["lyrics"], n)
        singing = sd.per_second(ac.t, ac.columns["singing"], n)
        if cfg.seed_regions:
            regions = [(float(a), float(b)) for a, b in seg.get("song_regions") or []]
            # P06 regions are padded; they lift weak singing evidence, never replace it
            singing = np.maximum(singing, 0.5 * sd.span_mask(regions, n) * (singing > 0.1))
        music = sd.per_second(ac.t, ac.columns["music"], n)
        speech = sd.per_second(ac.t, ac.columns["speech"], n)
        if "speech_over_music" in ac.columns:
            som = sd.per_second(ac.t, ac.columns["speech_over_music"], n)
            speech = speech + 0.5 * som
            music = music + 0.5 * som
        scene_song = self._scene_song(data, n, cfg)
        vocal = self._vocal(ctx, n, cfg)
        ev = sd.Evidence(
            singing, np.clip(music, 0, 1), np.clip(speech, 0, 1), lyric, scene_song, vocal
        )

        dcfg = sd.DetectConfig(**{k: getattr(cfg, k) for k in sd.DetectConfig.__dataclass_fields__})
        ctx.progress(0.3, "seeds + merge")
        same_song = self._chroma_fn(ctx)
        end_credits = [r for r in data["regions"] if r[2] == "end_credits"]
        dropped: list[dict[str, Any]] = []
        cands = sd.detect(
            ev,
            dcfg,
            cuts=np.asarray(data["cuts"], np.float64),
            same_song=same_song,
            hard_bounds=[(a, b) for a, b, _ in end_credits],
            scene_bounds=[sc["start_s"] for sc in data["scenes"] if sc["start_s"] > 0],
            dropped=dropped,
            music_change=self._change_fn(ctx, cfg),
        )
        for d in dropped:
            ctx.log(f"dropped {d['span']}: {d['reason']}")
        ctx.check_cancelled()

        ctx.progress(0.7, "presentation + credits")
        pose = self._series(ctx, "visual.pose")
        faces = self._series(ctx, "faces.people")
        hints = sd.credit_hints(data["credits"])
        rows: list[Song] = []
        docs: list[dict[str, Any]] = []
        for i, c in enumerate(cands):
            dance, face = self._dance_faces(pose, faces, c.start_s, c.end_s, cfg)
            pres, pres_why = sd.presentation_guess(dance, face, cfg)
            types = self._types_in(data, c.start_s, c.end_s, cfg)
            stype = sd.provisional_type(types, tax, pres)
            in_credits = any(a <= c.start_s < b for a, b, _ in end_credits)
            composer = hints["composers"][0] if hints["composers"] else None
            doc = {
                "idx": i,
                "start_s": round(c.start_s, 2),
                "end_s": round(c.end_s, 2),
                "kind": c.kind,
                "parts": [[round(a, 2), round(b, 2)] for a, b in c.parts],
                "interruptions": c.interruptions,
                "extended": c.extended,
                "snapped": c.snapped,
                "evidence": {
                    **c.evidence,
                    "dance_share": None if dance is None else round(dance, 3),
                    "face_share": None if face is None else round(face, 3),
                    "scene_types": {k: round(v, 2) for k, v in types.items()},
                },
                "presentation_why": pres_why,
                "in_end_credits": in_credits,
                "rationale": c.rationale,
            }
            docs.append(doc)
            rows.append(
                Song(
                    movie_id=mid,
                    idx=i,
                    start_s=round(c.start_s, 3),
                    end_s=round(c.end_s, 3),
                    composer=composer,
                    song_type=stype,
                    presentation=pres,
                    confidence=c.confidence,
                    sources={
                        "composer": "credits" if composer else None,
                        "song_type": "scene_types" if types else "default",
                        "presentation": "heuristic",
                    },
                    data=doc,
                )
            )
        with ctx.db() as s:
            s.execute(delete(Song).where(Song.movie_id == mid))
            s.add_all(rows)
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(DETECT_JSON) as tmp:
            tmp.write_text(
                json.dumps(
                    {
                        "version": self.version,
                        "taxonomy": tax.version,
                        "seeds": [[round(a, 1), round(b, 1)] for a, b in sd.seeds(ev, dcfg)],
                        "songs": docs,
                        "dropped": dropped,
                        "vocal_stem": vocal is not None,
                        "credits": hints,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
        full = sum(1 for c in cands if c.kind == "song")
        ctx.log(
            f"{len(cands)} song(s) ({full} full, {len(cands) - full} bit): "
            + "; ".join(
                f"{_tc(c.start_s)}-{_tc(c.end_s)} {c.kind}"
                + (f" ({len(c.interruptions)} interruption)" if c.interruptions else "")
                for c in cands
            )
        )
        return self._out(docs, full, {"credits_songs": len(hints["songs"])})

    # ----------------------------------------------------------------------------------------
    @staticmethod
    def _vocal(ctx: StageContext, n: int, cfg: SongsDetectConfig) -> np.ndarray | None:
        """Per-second vocal presence from the P06 vocals / dialogue stems (None without)."""
        if ctx.upstream.get("audio_separation", {}).get("approximate"):
            # score leaks into an approximate vocals stem: only sung words prove a song
            return np.zeros(n)
        stems = ctx.path("audio/stems")
        v, d = stems / "vocals.flac", stems / "dialogue.flac"
        if not (v.is_file() and d.is_file()):
            ctx.log("no vocals / dialogue stems: songs are not checked for vocals", "warning")
            return None
        return sd.vocal_presence(
            sd.stem_levels(v, n), sd.stem_levels(d, n), cfg.vocal_on_db, cfg.vocal_margin_db
        )

    # ----------------------------------------------------------------------------------------
    @staticmethod
    def _out(docs: list[dict[str, Any]], full: int, extra: dict[str, Any]) -> dict[str, Any]:
        return {
            "files": [DETECT_JSON] if docs or extra.get("reason") is None else [],
            "count": len(docs),
            "songs": [[d["start_s"], d["end_s"]] for d in docs],
            "detect_json": DETECT_JSON,
            "metrics": {"songs": len(docs), "full": full, "bit": len(docs) - full, **extra},
        }

    def outputs_ok(self, ctx: StageContext, outputs: dict[str, Any]) -> bool:
        if not super().outputs_ok(ctx, outputs):
            return False
        with ctx.db() as s:
            n = len(list(s.scalars(select(Song.id).where(Song.movie_id == ctx.movie.id))))
        return n == int(outputs.get("count", 0))

    @staticmethod
    def _load(s: Any, mid: int) -> dict[str, Any]:
        scenes = [
            {
                "start_s": float(r.start_s),
                "end_s": float(r.end_s),
                "types": [t for t in (r.scene_types or []) if isinstance(t, dict)],
            }
            for r in s.scalars(select(Scene).where(Scene.movie_id == mid).order_by(Scene.idx))
        ]
        lyrics = [
            (float(a), float(b))
            for a, b in s.execute(
                select(Utterance.start_s, Utterance.end_s).where(
                    Utterance.movie_id == mid, Utterance.kind == "lyrics"
                )
            )
        ]
        cuts = [
            float(x)
            for x in s.scalars(select(Shot.start_s).where(Shot.movie_id == mid).order_by(Shot.idx))
        ]
        regions = [
            (float(r.start_s), float(r.end_s), str(r.kind))
            for r in s.scalars(select(Region).where(Region.movie_id == mid))
        ]
        movie = s.get(Movie, mid)
        segments = ((movie.story or {}).get("key_segments") or []) if movie else []
        key_songs = [
            (float(k["start_s"]), float(k["end_s"]))
            for k in segments
            if k.get("kind") == "song" and k.get("start_s") is not None
        ]
        credits = []
        for c, p in s.execute(
            select(Credit, Person)
            .join(Person, Person.id == Credit.person_id, isouter=True)
            .where(
                Credit.movie_id == mid,
                Credit.role.in_(("singer", "lyricist", "music_director", "composer")),
                Credit.status.not_in(("rejected", "unverified")),
            )
            .order_by(Credit.billing_order.nulls_last(), Credit.id)
        ):
            credits.append(
                {
                    "role": c.role,
                    "name": (p.name if p is not None else None) or c.raw_name,
                    "song": (c.data or {}).get("song"),
                    "sources": list(c.sources or []),
                }
            )
        return {
            "scenes": scenes,
            "lyrics": lyrics,
            "cuts": cuts,
            "regions": regions,
            "key_songs": key_songs,
            "credits": credits,
        }

    @staticmethod
    def _scene_song(data: dict[str, Any], n: int, cfg: SongsDetectConfig) -> np.ndarray:
        out = np.zeros(n)
        for sc in data["scenes"]:
            conf = max(
                (
                    float(t.get("confidence") or 0)
                    for t in sc["types"]
                    if t.get("type") in cfg.scene_types
                ),
                default=0.0,
            )
            if conf >= cfg.min_scene_confidence:
                a, b = int(sc["start_s"]), min(n, int(np.ceil(sc["end_s"])))
                out[a:b] = np.maximum(out[a:b], conf)
        out = np.maximum(out, 0.9 * sd.span_mask(data["key_songs"], n))
        return out

    @staticmethod
    def _types_in(
        data: dict[str, Any], a: float, b: float, cfg: SongsDetectConfig
    ) -> dict[str, float]:
        """Scene types of the scenes the song overlaps, weighted by overlap share."""
        out: dict[str, float] = {}
        dur = max(b - a, 1e-6)
        for sc in data["scenes"]:
            ov = min(b, sc["end_s"]) - max(a, sc["start_s"])
            if ov <= 0:
                continue
            for t in sc["types"]:
                conf = float(t.get("confidence") or 0)
                if conf < cfg.min_scene_confidence or not t.get("type"):
                    continue
                k = str(t["type"])
                out[k] = max(out.get(k, 0.0), conf * min(1.0, ov / dur + 0.25))
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    @staticmethod
    def _series(ctx: StageContext, key: str) -> Any:
        from amm.services.series import read_series, series_relpath

        p = ctx.path(series_relpath(key))
        return read_series(p) if p.is_file() else None

    @staticmethod
    def _dance_faces(
        pose: Any, faces: Any, a: float, b: float, cfg: SongsDetectConfig
    ) -> tuple[float | None, float | None]:
        dance = face = None
        if pose is not None:
            sel = (pose.t >= a) & (pose.t < b)
            e = pose.columns["energy"][sel]
            ok = np.isfinite(e)
            if ok.sum() >= 4 and ok.mean() >= 0.5:
                ppl = pose.columns["people"][sel][ok]
                dance = float(np.mean((e[ok] >= cfg.dance_energy) & (ppl >= 1)))
        if faces is not None:
            sel = (faces.t >= a) & (faces.t < b)
            f = faces.columns["faces"][sel]
            if f.size:
                face = float(np.mean(np.nan_to_num(f) >= 1))
        return dance, face

    @staticmethod
    def _change_fn(ctx: StageContext, cfg: SongsDetectConfig) -> Any:
        """music_change(edge, direction, window_s) on the music stem (mel + chroma novelty)."""
        sep = ctx.upstream.get("audio_separation", {})
        rel = (sep.get("stems") or {}).get("music")
        if not rel or not ctx.path(rel).is_file():
            return None
        import librosa

        from amm.ml import audio_io

        path = ctx.path(rel)
        inf = audio_io.info(path)
        sr, hop_s = 22050, 0.25
        hop = int(sr * hop_s)
        k = cfg.edge_novelty_kernel_s

        def fn(edge: float, direction: int, window_s: float) -> float | None:
            a = max(0.0, edge - window_s - k if direction < 0 else edge - cfg.edge_inside_s - k)
            b = edge + cfg.edge_inside_s + k if direction < 0 else edge + window_s + k
            b = min(b, float(inf.duration_s))
            if b - a < 4 * k:
                return None
            y = audio_io.read(
                path,
                round(a * inf.sample_rate),
                round((b - a) * inf.sample_rate),
                mono=True,
                sr_out=sr,
            )
            y = np.asarray(y, np.float32).reshape(-1)
            mel = librosa.power_to_db(
                librosa.feature.melspectrogram(y=y, sr=sr, n_mels=48, hop_length=hop, n_fft=4096)
            )
            mel = (mel - mel.mean(1, keepdims=True)) / (mel.std(1, keepdims=True) + 1e-6)
            mel /= np.linalg.norm(mel, axis=0, keepdims=True) + 1e-9
            chroma = librosa.feature.chroma_stft(y=y, sr=sr, hop_length=hop, n_fft=4096)
            nov = sd.music_novelty(np.vstack([mel, 2 * chroma]), hop_s, k)
            t = a + np.arange(nov.size) * hop_s
            keep = (t >= a + k) & (t <= b - k)  # the kernel is blind at the window's ends
            return sd.nearest_change(
                t[keep], nov[keep], edge, direction, cfg.edge_novelty_min, cfg.edge_inside_s
            )

        return fn

    @staticmethod
    def _chroma_fn(ctx: StageContext) -> Any:
        sep = ctx.upstream.get("audio_separation", {})
        rel = (sep.get("stems") or {}).get("music")
        if not rel or not ctx.path(rel).is_file():
            return None
        from amm.ml import audio_io

        path = ctx.path(rel)
        inf = audio_io.info(path)
        sr = 22050

        def profile(span: sd.Span) -> np.ndarray | None:
            a, b = span
            if b - a < 2:
                return None
            x = audio_io.read(
                path,
                round(a * inf.sample_rate),
                round((b - a) * inf.sample_rate),
                mono=True,
                sr_out=sr,
            )
            return sd.chroma_profile(np.asarray(x, np.float32).reshape(-1), sr)

        def fn(left: sd.Span, right: sd.Span) -> float | None:
            return sd.profile_similarity(profile(left), profile(right))

        return fn


def _tc(t: float) -> str:
    t = round(t)
    return (
        f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"
    )
