"""waveform: min/max peaks of the 16 kHz mix, in audiowaveform's JSON format (version 2, 8-bit),
at the resolutions listed in profiles.yaml. Streams the WAV in chunks with numpy (constant memory).
"""

from __future__ import annotations

import json
import wave
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from amm.pipeline.registry import register
from amm.pipeline.stage import Stage, StageConfig, StageContext

CHUNK_S = 30


class WaveformLevel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    file: str = Field(pattern=r"^[A-Za-z0-9_.-]+\.json$")
    peaks_per_s: float = Field(gt=0)


class WaveformConfig(StageConfig):
    levels: tuple[WaveformLevel, ...]


class _Level:
    def __init__(self, spec: WaveformLevel, sample_rate: int) -> None:
        self.spec = spec
        self.spp = max(1, round(sample_rate / spec.peaks_per_s))
        self.rem = np.zeros(0, dtype=np.int16)
        self.parts: list[np.ndarray] = []

    def feed(self, samples: np.ndarray) -> None:
        buf = np.concatenate([self.rem, samples]) if self.rem.size else samples
        n = buf.size // self.spp
        if n:
            blocks = buf[: n * self.spp].reshape(n, self.spp)
            self.parts.append(_pairs(blocks.min(axis=1), blocks.max(axis=1)))
        self.rem = buf[n * self.spp :].copy()

    def finish(self) -> np.ndarray:
        if self.rem.size:
            self.parts.append(_pairs(np.array([self.rem.min()]), np.array([self.rem.max()])))
            self.rem = np.zeros(0, dtype=np.int16)
        return np.concatenate(self.parts) if self.parts else np.zeros(0, dtype=np.int8)


def _pairs(mins: np.ndarray, maxs: np.ndarray) -> np.ndarray:
    """Interleave [min0, max0, min1, max1, …] as 8-bit (int16 >> 8, like audiowaveform -b 8)."""
    out = np.empty(mins.size * 2, dtype=np.int8)
    out[0::2] = (mins.astype(np.int16) >> 8).astype(np.int8)
    out[1::2] = (maxs.astype(np.int16) >> 8).astype(np.int8)
    return out


@register
class WaveformStage(Stage):
    name = "waveform"
    version = "1"
    depends_on = ("audio",)
    resource = "cpu"
    overlap = True
    config_model = WaveformConfig
    label = "Waveform"
    description = "Peaks JSON for the timeline (audiowaveform v2 format)"

    def run(self, ctx: StageContext) -> dict[str, Any]:
        cfg: WaveformConfig = ctx.config
        audio = ctx.upstream["audio"]
        files = [spec.file for spec in cfg.levels]
        if not audio.get("has_audio"):
            for spec in cfg.levels:
                self._write(ctx, spec.file, 16000, max(1, round(16000 / spec.peaks_per_s)), [])
            return {"files": files, "levels": [], "has_audio": False}

        with wave.open(str(ctx.path(audio["mono_16k"])), "rb") as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                raise ValueError("expected 16-bit mono WAV")
            sr = w.getframerate()
            total = w.getnframes()
            levels = [_Level(spec, sr) for spec in cfg.levels]
            done = 0
            while True:
                ctx.check_cancelled()
                raw = w.readframes(sr * CHUNK_S)
                if not raw:
                    break
                samples = np.frombuffer(raw, dtype="<i2")
                for lvl in levels:
                    lvl.feed(samples)
                done += samples.size
                ctx.progress(min(0.95, done / max(total, 1)), "computing peaks")

        out_levels = []
        for lvl in levels:
            data = lvl.finish()
            self._write(ctx, lvl.spec.file, sr, lvl.spp, data.tolist())
            out_levels.append(
                {
                    "file": lvl.spec.file,
                    "peaks_per_s": sr / lvl.spp,
                    "samples_per_pixel": lvl.spp,
                    "length": data.size // 2,
                }
            )
        ctx.log("waveform: " + ", ".join(f"{x['file']} ({x['length']} peaks)" for x in out_levels))
        return {"files": files, "levels": out_levels, "has_audio": True, "sample_rate": sr}

    @staticmethod
    def _write(ctx: StageContext, rel: str, sr: int, spp: int, data: list[int]) -> None:
        doc = {
            "version": 2,
            "channels": 1,
            "sample_rate": sr,
            "samples_per_pixel": spp,
            "bits": 8,
            "length": len(data) // 2,
            "data": data,
        }
        with ctx.atomic(rel) as tmp:
            tmp.write_text(json.dumps(doc, separators=(",", ":")))
