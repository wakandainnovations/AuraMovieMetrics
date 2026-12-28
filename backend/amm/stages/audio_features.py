"""audio_features: loudness, dynamics, flux/onsets, music energy, tempo, silence and dialogue
intelligibility as time series (`amm.services.audio_features` documents each measure).

Series written (key → columns, rate):

* `audio.loudness` → short_term, momentary (LUFS, 10 Hz)
* `audio.music_energy` → value (0-1, music stem level, 10 Hz)
* `audio.flux` → value (spectral flux of the mix, 10 Hz)
* `audio.dynamics` → dynamic_range (LU, local LRA), crest_db (1 Hz)
* `audio.rhythm` → onset_rate (onsets/s), tempo (BPM, NaN without music), tempo_strength (1 Hz)
* `audio.silence` → value (share of silent 100 ms blocks in a centred window, 1 Hz)
* `audio.intelligibility` → snr_db (dialogue vs music stem, NaN outside speech, 1 Hz)

Also `audio/scene_features.parquet` (1 Hz: class posteriors, music energy, loudness, flux), which
the `scenes` stage's audio continuity signal reads (`outputs.scene_features.audio`).
"""

from __future__ import annotations

import json
import warnings
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from amm.ml import audio_io
from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext
from amm.services import audio_features as af
from amm.services.series import read_series, write_series

SCENE_FEATURES = "audio/scene_features.parquet"
SERIES = (
    "audio.loudness",
    "audio.music_energy",
    "audio.flux",
    "audio.dynamics",
    "audio.rhythm",
    "audio.silence",
    "audio.intelligibility",
)


class AudioFeaturesConfig(StageConfig):
    chunk_s: float
    dynamic_window_s: float
    music_floor_db: float
    music_ceil_db: float
    silence_db: float
    silence_window_s: float
    tempo_window_s: float
    tempo_min_bpm: float
    tempo_max_bpm: float
    tempo_min_energy: float  # no tempo where music energy is below this
    speech_min_share: float  # a second counts as speech when speech classes cover this much


@register
class AudioFeaturesStage(Stage):
    name = "audio_features"
    version = "1"
    depends_on = ("audio", "audio_separation", "audio_segmentation")
    resource = "cpu"
    overlap = True
    config_model = AudioFeaturesConfig
    label = "Audio features"
    description = (
        "Loudness (LUFS), dynamics, flux/onsets, music energy, tempo, silence, intelligibility"
    )

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: AudioFeaturesConfig = ctx.config
        audio, sep, seg = (
            ctx.upstream[k] for k in ("audio", "audio_separation", "audio_segmentation")
        )
        if not seg.get("has_audio"):
            return {"files": [], "has_audio": False}
        mix44, mix16 = ctx.path(audio["stereo_44k"]), ctx.path(audio["mono_16k"])
        stems = {**sep.get("stems", {}), **seg.get("stems", {})}
        inf = audio_io.info(mix44)
        dur = inf.duration_s
        n10, n1 = int(np.ceil(dur * 10)), int(np.ceil(dur))

        # --- loudness + crest (mix, 44.1 kHz stereo) -------------------------------------------
        kw = af.KWeighter(inf.sample_rate, inf.channels)
        blocks, peak1, rms1 = [], [], []
        step = inf.sample_rate * int(cfg.chunk_s)
        for s0, s1 in af.chunked(inf.frames, step):
            ctx.check_cancelled()
            x = audio_io.read(mix44, s0, s1 - s0)
            blocks.append(kw.feed(x))
            mono = np.abs(x).max(axis=1)
            sec = inf.sample_rate
            for a in range(0, len(x), sec):
                w = x[a : a + sec]
                peak1.append(float(mono[a : a + sec].max()) if len(w) else 0.0)
                rms1.append(float(np.sqrt((w.astype(np.float64) ** 2).mean())) if len(w) else 0.0)
            ctx.progress(0.35 * s1 / inf.frames, "loudness")
        blocks.append(kw.finish())
        ms = np.concatenate(blocks)[:n10]
        momentary = af.lufs(af.centred_mean(ms, 4))
        short_term = af.lufs(af.centred_mean(ms, 30))
        integrated = af.integrated_lufs(ms)
        lra = af.loudness_range(short_term)
        crest = 20 * np.log10(
            np.maximum(np.asarray(peak1), 1e-9) / np.maximum(np.asarray(rms1), 1e-9)
        )
        dyn = af.local_range(short_term, round(cfg.dynamic_window_s * 10), 10)

        # --- flux + onsets (mix, 16 kHz mono, 100 fps) ------------------------------------------
        ctx.progress(0.4, "spectral flux")
        flux = self._flux(ctx, mix16, cfg.chunk_s)
        fps = 100.0
        onsets = af.pick_onsets(flux, fps)
        onset_rate = np.bincount((onsets / fps).astype(np.int64), minlength=n1)[:n1].astype(
            np.float64
        )
        onset_rate = af.centred_mean(onset_rate, 3)
        flux10 = self._pool(flux, 10, n10)  # 100 fps → 10 Hz

        # --- music stem: energy + tempo ---------------------------------------------------------
        ctx.progress(0.6, "music energy + tempo")
        music_db = audio_io.block_db_file(ctx.path(stems["music"]), 10.0)[:n10]
        energy = np.clip(
            (music_db - cfg.music_floor_db) / (cfg.music_ceil_db - cfg.music_floor_db), 0, 1
        )
        mflux = self._flux(ctx, ctx.path(stems["music"]), cfg.chunk_s, sr_out=16000)
        bpm, strength = af.tempo_track(
            mflux, fps, cfg.tempo_window_s, 1.0, (cfg.tempo_min_bpm, cfg.tempo_max_bpm)
        )
        bpm, strength = self._fit(bpm, n1, np.nan), self._fit(strength, n1, 0.0)
        e1 = self._pool(energy, 10, n1)
        bpm[e1 < cfg.tempo_min_energy] = np.nan

        # --- silence + intelligibility ----------------------------------------------------------
        ctx.progress(0.8, "silence + intelligibility")
        mix_db = audio_io.block_db_file(mix44, 10.0)[:n10]
        silent = (mix_db < cfg.silence_db).astype(np.float64)
        silence = af.centred_mean(silent, round(cfg.silence_window_s * 10))[::10][:n1]
        silence = self._fit(silence, n1, 0.0)
        dlg_db = audio_io.block_db_file(ctx.path(stems.get("dialogue") or stems["vocals"]), 1.0)[
            :n1
        ]
        mus_db1 = audio_io.block_db_file(ctx.path(stems["music"]), 1.0)[:n1]
        cls = read_series(ctx.path("series/audio.class.parquet"))
        kc = max(1, round(1 / cls.native_dt)) if cls.native_dt > 0 else 1
        speech_p = cls.columns["speech"] + cls.columns["speech_over_music"]
        speech1 = self._pool(np.asarray(speech_p), kc, n1)
        snr = self._fit(dlg_db, n1, -100) - self._fit(mus_db1, n1, -100)
        snr = np.where(speech1 >= cfg.speech_min_share, np.clip(snr, -30, 60), np.nan)

        # --- write ------------------------------------------------------------------------------
        t10 = (np.arange(n10) + 0.5) / 10
        t1 = np.arange(n1) + 0.5
        st_valid = short_term[short_term > -70]
        snr_valid = snr[np.isfinite(snr)]
        summary = {
            "integrated_lufs": None if integrated is None else round(integrated, 2),
            "loudness_range_lu": None if lra is None else round(lra, 2),
            "max_short_term_lufs": round(float(st_valid.max()), 2) if st_valid.size else None,
            "sample_peak_dbfs": round(float(20 * np.log10(max(max(peak1, default=0), 1e-9))), 2),
            "silence_share": round(float(silent.mean()), 3) if silent.size else 0.0,
            "median_dialogue_snr_db": round(float(np.median(snr_valid)), 2)
            if snr_valid.size
            else None,
            "masked_dialogue_share": round(float((snr_valid < 6).mean()), 3)
            if snr_valid.size
            else None,
            "median_tempo_bpm": round(float(np.nanmedian(bpm)), 1)
            if np.isfinite(bpm).any()
            else None,
            "onsets_per_min": round(len(onsets) / max(dur / 60, 1e-6), 1),
        }
        with ctx.db() as s:

            def put(
                key: str,
                t: np.ndarray,
                cols: dict[str, np.ndarray],
                hz: float,
                extra: dict[str, Any],
            ) -> None:
                write_series(s, ctx.movie_dir, ctx.movie.id, key, t, cols, hz, self.version, extra)

            put(
                "audio.loudness",
                t10,
                {"short_term": short_term, "momentary": momentary},
                10,
                {
                    "label": "Loudness",
                    "unit": "LUFS",
                    "integrated_lufs": summary["integrated_lufs"],
                    "loudness_range_lu": summary["loudness_range_lu"],
                },
            )
            put(
                "audio.music_energy",
                t10,
                {"value": energy},
                10,
                {"label": "Music energy", "unit": "0-1"},
            )
            put(
                "audio.flux", t10, {"value": flux10}, 10, {"label": "Spectral flux", "unit": "flux"}
            )
            put(
                "audio.dynamics",
                t1,
                {
                    "dynamic_range": self._fit(dyn, n1, np.nan),
                    "crest_db": self._fit(crest, n1, np.nan),
                },
                1,
                {"label": "Dynamics", "unit": "LU / dB"},
            )
            put(
                "audio.rhythm",
                t1,
                {"onset_rate": onset_rate, "tempo": bpm, "tempo_strength": strength},
                1,
                {"label": "Rhythm", "unit": "onsets/s · BPM"},
            )
            put(
                "audio.silence",
                t1,
                {"value": silence},
                1,
                {"label": "Silence ratio", "unit": "share"},
            )
            put(
                "audio.intelligibility",
                t1,
                {"snr_db": snr},
                1,
                {
                    "label": "Dialogue vs music",
                    "unit": "dB",
                    "median_db": summary["median_dialogue_snr_db"],
                    "masked_share": summary["masked_dialogue_share"],
                },
            )

        # scene continuity features (1 Hz)
        feats = {c: self._pool(np.asarray(v), kc, n1) for c, v in cls.columns.items()}
        feats["music_energy"] = e1
        feats["loudness"] = np.clip((self._pool(short_term, 10, n1) + 60) / 60, 0, 1)
        f99 = float(np.percentile(flux10, 99)) if flux10.size else 1.0
        feats["flux"] = np.clip(self._pool(flux10, 10, n1) / (f99 or 1.0), 0, 1)
        with ctx.atomic(SCENE_FEATURES) as tmp:
            pq.write_table(pa.table({"t": t1, **feats}), tmp, compression="zstd")
        ctx.log("audio features: " + json.dumps(summary))
        return {
            "files": [*(f"series/{k}.parquet" for k in SERIES), SCENE_FEATURES],
            "has_audio": True,
            "series": list(SERIES),
            "summary": summary,
            "scene_features": {"audio": SCENE_FEATURES},
            "metrics": {
                k: v
                for k, v in summary.items()
                if k in ("integrated_lufs", "loudness_range_lu", "median_dialogue_snr_db")
            },
        }

    @staticmethod
    def _fit(x: np.ndarray, n: int, fill: float) -> np.ndarray:
        x = np.asarray(x, np.float64)[:n]
        return np.pad(x, (0, n - len(x)), constant_values=fill) if len(x) < n else x

    @classmethod
    def _pool(cls, x: np.ndarray, k: int, n: int) -> np.ndarray:
        """Mean of every `k` consecutive samples (NaN-aware), fitted to n steps."""
        x = np.asarray(x, np.float64)
        k = max(1, int(k))
        m = int(np.ceil(len(x) / k)) if len(x) else 0
        pad = np.full(m * k, np.nan)
        pad[: len(x)] = x
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN buckets → 0 below
            out = np.nanmean(pad.reshape(m, k), axis=1) if m else np.zeros(0)
        return cls._fit(np.nan_to_num(out, nan=0.0), n, 0.0)

    @staticmethod
    def _flux(
        ctx: StageContext, path: Any, chunk_s: float, sr_out: int | None = None
    ) -> np.ndarray:
        """Spectral flux at 100 fps (16 kHz, hop 160) for a whole file. Chunks carry 0.1 s of
        context so the frame grid and the frame-to-frame difference continue across chunk edges."""
        inf = audio_io.info(path)
        sr = sr_out or inf.sample_rate
        hop, ctx_s = sr // 100, 0.1
        total = int(np.ceil(inf.frames * sr / inf.sample_rate / hop))
        per = round(chunk_s * sr / hop)
        parts = []
        for start, x in audio_io.iter_chunks(path, chunk_s, ctx_s, mono=True, sr_out=sr_out):
            ctx.check_cancelled()
            lead = min(round(ctx_s * sr), start)
            f = af.stft_flux(np.pad(x, (0, 1024)), 1024, hop)
            parts.append(f[lead // hop : lead // hop + per])
        out = np.concatenate(parts) if parts else np.zeros(0)
        return np.pad(out, (0, max(0, total - len(out))))[:total]
