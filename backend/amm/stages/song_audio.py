"""song_audio: music features of every detected song (P15, PLAN §5.4 "Audio").

On the full mix and the stems of each song span:

* Essentia (isolated child, `amm.ml.essentia_music`): tempo + beat grid, key / mode, Discogs-
  EffNet moods, danceability, voice share, genres, instruments, mood/theme tags, emoMusic
  arousal / valence, female / male voice. Without Essentia (`backend: librosa`, or `auto` when
  the child cannot run): librosa beats, a Krumhansl key, heuristic energy / danceability.
* Main process (`amm.services.song_audio`): structure by self-similarity (intro / verse /
  chorus / bridge / interlude / outro), the hook (occurrences, repetitions, time-to-hook,
  strength), a melodic memorability proxy from the vocal pitch, loudness (LUFS, LRA), vocal
  clarity (vocals vs music stem), vocal pitch range and brightness.
* CLAP (or chroma) embedding per song → `songs/embeddings.npz`; similarity to the songs of the
  benchmark films (nearest songs, hit similarity, originality).

Writes `songs.audio_features` and `songs/audio.json` (+ beat grids and voice curves, which
song_video reads).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np
from sqlalchemy import select

from amm.db.models import Benchmark, Movie, Song
from amm.ml import audio_io
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import song_audio as sa

AUDIO_JSON = "songs/audio.json"
EMB_NPZ = "songs/embeddings.npz"


class SongAudioConfig(StageConfig):
    backend: Literal["auto", "essentia", "librosa"]
    essentia_cmd: list[str]
    essentia_timeout_s: float
    embedder: Literal["clap", "chroma"]
    model: str
    device: Literal["auto", "mps", "cpu"]
    frame_s: float
    min_section_s: float
    novelty_kernel_s: float
    cluster_distance: float
    hook_s: float
    hook_sim: float
    hook_z: float
    vocal_db: float
    pitch: bool  # pYIN on the vocals stem (melodic memorability, range)
    pitch_min_prob: float  # drop pitch readings the tracker is less sure of
    pitch_floor_db: float  # drop sounds this far under the voice
    library_top_k: int


@register
class SongAudioStage(Stage):
    name = "song_audio"
    version = "2"
    depends_on = ("songs_detect", "audio", "audio_separation")
    resource = "gpu-heavy"
    config_model = SongAudioConfig
    label = "Songs: audio"
    description = "Tempo, key, moods, structure, hook, memorability, mix, CLAP similarity"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: SongAudioConfig = ctx.config
        mid = ctx.movie.id
        with ctx.db() as s:
            songs = [
                (int(r.id), int(r.idx or 0), float(r.start_s), float(r.end_s), dict(r.data or {}))
                for r in s.scalars(select(Song).where(Song.movie_id == mid).order_by(Song.start_s))
            ]
        if not songs:
            return self._write(ctx, [], {}, None, "none", "none", 0.0)
        audio = ctx.upstream.get("audio", {})
        sep = ctx.upstream.get("audio_separation", {})
        mix = ctx.path(audio["stereo_44k"])
        stems = sep.get("stems") or {}
        vocals = ctx.path(stems["vocals"]) if stems.get("vocals") else None
        music = ctx.path(stems["music"]) if stems.get("music") else None
        acfg = sa.AudioConfig(
            frame_s=cfg.frame_s,
            min_section_s=cfg.min_section_s,
            novelty_kernel_s=cfg.novelty_kernel_s,
            cluster_distance=cfg.cluster_distance,
            hook_s=cfg.hook_s,
            hook_sim=cfg.hook_sim,
            hook_z=cfg.hook_z,
            vocal_db=cfg.vocal_db,
        )
        t0 = time.monotonic()

        # 1. Essentia (one child for every song)
        ess: dict[int, dict[str, Any]] = {}
        backend = "librosa"
        if cfg.backend in ("auto", "essentia"):
            ctx.progress(0.05, "Essentia descriptors")
            ess, why = self._essentia(ctx, cfg, songs, mix, vocals)
            if ess:
                backend = "essentia"
            elif cfg.backend == "essentia":
                from amm.pipeline.stage import NonRetryableError

                raise NonRetryableError(f"Essentia unavailable: {why}")
            else:
                ctx.log(f"Essentia unavailable ({why}); librosa descriptors", "warning")
        ctx.check_cancelled()

        # 2. per-song analysis
        feats: dict[int, dict[str, Any]] = {}
        files: dict[int, dict[str, Any]] = {}
        for k, (sid, idx, a, b, data) in enumerate(songs):
            ctx.check_cancelled()
            ctx.progress(0.25 + 0.5 * k / len(songs), f"song {idx + 1}: structure + hook")
            f, extra = self._analyse(ctx, cfg, acfg, mix, vocals, music, a, b, data, ess.get(sid))
            feats[sid], files[sid] = f, extra

        # 3. embeddings + library similarity
        ctx.progress(0.8, "embeddings")
        embs, emb_model = self._embed(ctx, cfg, songs, mix)
        library = self._library(ctx, emb_model)
        for sid, *_ in songs:
            if sid in embs:
                feats[sid]["similarity"] = sa.similarity(embs[sid], library, cfg.library_top_k)
            feats[sid]["embedding_model"] = emb_model
        return self._write(
            ctx,
            songs,
            {"feats": feats, "files": files},
            embs,
            emb_model,
            backend,
            time.monotonic() - t0,
        )

    # ----------------------------------------------------------------------------------------
    def _essentia(
        self,
        ctx: StageContext,
        cfg: SongAudioConfig,
        songs: list[tuple[int, int, float, float, dict[str, Any]]],
        mix: Path,
        vocals: Path | None,
    ) -> tuple[dict[int, dict[str, Any]], str]:
        from amm.core.config import get_settings
        from amm.ml.essentia_music import EssentiaUnavailable, analyse

        jobs = [
            {
                "id": sid,
                "mix": str(mix),
                "vocals": str(vocals) if vocals else None,
                "start": a,
                "end": b,
            }
            for sid, _i, a, b, _d in songs
        ]
        try:
            res = analyse(
                jobs,
                model_dir=get_settings().amm_model_dir,
                cmd=cfg.essentia_cmd,
                work_dir=ctx.path("songs/.essentia"),
                timeout_s=cfg.essentia_timeout_s,
                should_stop=lambda: ctx.cancelled,
                on_pid=ctx.track_child,
            )
        except EssentiaUnavailable as exc:
            ctx.check_cancelled()
            return {}, str(exc)
        return {int(r["id"]): r for r in res}, "ok"

    def _analyse(
        self,
        ctx: StageContext,
        cfg: SongAudioConfig,
        acfg: sa.AudioConfig,
        mix: Path,
        vocals: Path | None,
        music: Path | None,
        a: float,
        b: float,
        data: dict[str, Any],
        ess: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        def clip(path: Path, sr: int) -> np.ndarray:
            inf = audio_io.info(path)
            return np.asarray(
                audio_io.read(
                    path,
                    round(a * inf.sample_rate),
                    round((b - a) * inf.sample_rate),
                    mono=True,
                    sr_out=sr,
                ),
                np.float32,
            ).reshape(-1)

        y = clip(mix, sa.SR)
        v = clip(vocals, sa.SR) if vocals else None
        fb = None if ess and "error" not in ess else sa.fallback_descriptors(y, a)
        head = sa.summarise(ess, fb)
        beats_abs = ((ess or {}).get("rhythm") or (fb or {}).get("rhythm") or {}).get("beats") or []
        beats = [t - a for t in beats_abs]
        fr = sa.frame_features(y, v, beats, acfg)
        inter = [
            (float(x["start_s"]) - a, float(x["end_s"]) - a)
            for x in data.get("interruptions") or []
            if x.get("kind") == "dialogue"
        ]
        secs = sa.structure(fr, acfg, inter)
        hk = sa.hook(fr, acfg, secs)
        if hk:
            hk["time_to_hook_s"] = hk["start"]
            hk["start_s"], hk["end_s"] = round(a + hk["start"], 2), round(a + hk["end"], 2)
            hk["occurrences_s"] = [round(a + x, 2) for x in hk["occurrences"]]
        for x in secs:
            x["start_s"], x["end_s"] = round(a + x["start"], 2), round(a + x["end"], 2)

        # loudness + clarity
        from amm.services import audio_features as af

        inf = audio_io.info(mix)
        raw = audio_io.read(mix, round(a * inf.sample_rate), round((b - a) * inf.sample_rate))
        kw = af.KWeighter(inf.sample_rate, raw.shape[1] if raw.ndim > 1 else 1)
        ms = np.concatenate([kw.feed(raw), kw.finish()])
        lufs = af.integrated_lufs(ms)
        st = af.lufs(af.trailing_mean(ms, 30)) if ms.size >= 30 else np.zeros(0)
        lra = af.loudness_range(st) if st.size else None
        clar = None
        if v is not None and music is not None:
            m = clip(music, sa.SR)
            mf = sa.frame_features(m, None, beats, acfg)
            clar = sa.clarity(fr.vocal_db, mf.rms_db, acfg.vocal_db)

        # vocal pitch
        mel: dict[str, Any] = {"value": None, "rationale": "pitch tracking off"}
        vocal: dict[str, Any] = {}
        if cfg.pitch and vocals is not None:
            v16 = clip(vocals, 16000)
            t, f0 = sa.vocal_pitch(v16, 16000, cfg.pitch_min_prob, cfg.pitch_floor_db)
            ns = sa.notes(t, f0)
            mel = sa.melodic_memorability(ns)
            ok = np.isfinite(f0)
            if ok.sum() >= 20:
                import librosa

                cent = librosa.feature.spectral_centroid(y=v16, sr=16000, hop_length=320)[0]
                vocal = {
                    "pitch_median_hz": round(float(np.median(f0[ok])), 1),
                    "range_semitones": round(sa.sung_range(ns), 1) if ns else None,
                    "brightness_hz": round(float(np.median(cent[: f0.size][ok[: cent.size]])), 0)
                    if cent.size
                    else None,
                    "voiced_share": round(float(ok.mean()), 3),
                }
        vocal["gender"] = head.pop("vocal_gender", None)
        reps = hk["repetitions"] if hk else 0
        feats = {
            **head,
            "duration_s": round(b - a, 1),
            "beats": len(beats_abs),
            "loudness_lufs": None if lufs is None else round(lufs, 1),
            "loudness_range_lu": None if lra is None else round(lra, 1),
            "vocal_clarity_db": clar,
            "vocal": vocal,
            "structure": secs,
            "hook": hk,
            "melodic_memorability": mel,
            "rationale": (
                f"{head.get('tempo_bpm') or 0:.0f} BPM, {head.get('key')} {head.get('mode')}, "
                f"energy {head.get('energy') or 0:.2f}, "
                f"danceability {head.get('danceability') or 0:.2f}; "
                f"{len(secs)} sections ({', '.join(x['label'] for x in secs)}); "
                + (
                    f"hook at +{hk['time_to_hook_s']:.0f} s, heard {reps}x"
                    if hk
                    else "no recurring hook found"
                )
                + f"; via {head['backend']}"
            ),
        }
        extra = {
            "beats": beats_abs,
            "voice_curve": (ess or {}).get("voice_curve"),
            "voice_curve_hz": (ess or {}).get("patch_hz"),
        }
        return feats, extra

    def _embed(
        self,
        ctx: StageContext,
        cfg: SongAudioConfig,
        songs: list[tuple[int, int, float, float, dict[str, Any]]],
        mix: Path,
    ) -> tuple[dict[int, np.ndarray], str]:
        from amm.ml.clap import load_music_embedder
        from amm.ml.device import resolve_device

        try:
            emb = (
                load_music_embedder("chroma", "", "cpu")
                if cfg.embedder == "chroma"
                else load_music_embedder("clap", cfg.model, resolve_device(cfg.device))
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            ctx.log(f"CLAP unavailable ({exc}); chroma embeddings", "warning")
            emb = load_music_embedder("chroma", "", "cpu")
        out: dict[int, np.ndarray] = {}
        inf = audio_io.info(mix)
        try:
            for sid, _i, a, b, data in songs:
                holes = [
                    (float(x["start_s"]), float(x["end_s"]))
                    for x in data.get("interruptions") or []
                ]
                clips = []
                t = a
                while t + 3 <= b:
                    e = min(b, t + emb.clip_s)
                    if not any(h0 < e and h1 > t for h0, h1 in holes):
                        x = audio_io.read(
                            mix,
                            round(t * inf.sample_rate),
                            round((e - t) * inf.sample_rate),
                            mono=True,
                            sr_out=emb.sample_rate,
                        )
                        clips.append(np.asarray(x, np.float32).reshape(-1))
                    t += emb.clip_s
                if not clips:
                    continue
                e = emb.embed(clips).mean(0)
                out[sid] = e / max(float(np.linalg.norm(e)), 1e-9)
        finally:
            emb.close()
        return out, emb.name

    def _library(self, ctx: StageContext, model: str) -> list[dict[str, Any]]:
        """Songs of the active benchmark films (other than this one) embedded with `model`."""
        from amm.core.storage import movie_dir

        lib: list[dict[str, Any]] = []
        base = ctx.movie_dir.parent
        with ctx.db() as s:
            rows = s.execute(
                select(Benchmark.movie_id, Benchmark.label, Movie.title)
                .join(Movie, Movie.id == Benchmark.movie_id)
                .where(Benchmark.active.is_(True), Benchmark.movie_id != ctx.movie.id)
            ).all()
            titles = {
                (int(r.movie_id), int(r.idx or 0)): r.title
                for r in s.execute(
                    select(Song.movie_id, Song.idx, Song.title).where(
                        Song.movie_id.in_([int(r.movie_id) for r in rows] or [-1])
                    )
                )
            }
        for r in rows:
            f = movie_dir(base, int(r.movie_id)) / EMB_NPZ
            if not f.is_file():
                continue
            with np.load(f, allow_pickle=False) as z:
                if str(z["model"]) != model:
                    continue
                for idx, e in zip(z["idx"].tolist(), z["emb"], strict=True):
                    lib.append(
                        {
                            "movie_id": int(r.movie_id),
                            "movie": r.title,
                            "idx": int(idx),
                            "label": r.label,
                            "title": titles.get((int(r.movie_id), int(idx))),
                            "emb": np.asarray(e, np.float32),
                        }
                    )
        return lib

    def _write(
        self,
        ctx: StageContext,
        songs: list[tuple[int, int, float, float, dict[str, Any]]],
        res: dict[str, Any],
        embs: dict[int, np.ndarray] | None,
        emb_model: str,
        backend: str,
        secs: float,
    ) -> dict[str, Any]:
        feats: dict[int, dict[str, Any]] = res.get("feats", {})
        files: dict[int, dict[str, Any]] = res.get("files", {})
        with ctx.db() as s:
            for sid, *_ in songs:
                row = s.get(Song, sid)
                if row is not None:
                    row.audio_features = feats.get(sid, {})
        ctx.path("songs").mkdir(parents=True, exist_ok=True)
        with ctx.atomic(AUDIO_JSON) as tmp:
            Path(tmp).write_text(
                json.dumps(
                    {
                        "version": self.version,
                        "backend": backend,
                        "embedder": emb_model,
                        "songs": [
                            {"id": sid, "idx": idx, "start_s": a, "end_s": b, **files.get(sid, {})}
                            for sid, idx, a, b, _d in songs
                        ],
                    },
                    separators=(",", ":"),
                )
            )
        ids = [sid for sid, *_ in songs if embs and sid in embs]
        idxs = {sid: idx for sid, idx, *_ in songs}
        with ctx.atomic(EMB_NPZ) as tmp, open(tmp, "wb") as fh:
            np.savez_compressed(
                fh,
                emb=np.stack([embs[i] for i in ids])
                if ids and embs
                else np.zeros((0, 0), np.float32),
                idx=np.asarray([idxs[i] for i in ids], np.int32),
                model=np.asarray(emb_model),
            )
        if songs:
            ctx.log(
                f"{len(songs)} song(s) analysed in {secs:.0f} s via {backend} + {emb_model}: "
                + "; ".join(
                    f"#{idx + 1} {feats[sid].get('tempo_bpm') or 0:.0f} BPM "
                    f"{feats[sid].get('key')} {feats[sid].get('mode')}, hook "
                    + (
                        f"+{feats[sid]['hook']['time_to_hook_s']:.0f} s "
                        f"x{feats[sid]['hook']['repetitions']}"
                        if feats[sid].get("hook")
                        else "none"
                    )
                    for sid, idx, *_ in songs
                    if sid in feats
                )
            )
        return {
            "files": [AUDIO_JSON, EMB_NPZ],
            "audio_json": AUDIO_JSON,
            "embeddings": EMB_NPZ,
            "backend": backend,
            "embedder": emb_model,
            "count": len(songs),
            "metrics": {
                "songs": len(songs),
                "backend": backend,
                "embedder": emb_model,
                "seconds": round(secs, 1),
            },
        }
