"""Chunked audio I/O for long films: read any WAV/FLAC piece by piece (optionally down-mixed and
resampled), write FLAC stems, and per-block levels. Memory stays bounded by the chunk size."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

EPS = 1e-10


@dataclass(frozen=True)
class AudioInfo:
    sample_rate: int
    frames: int
    channels: int

    @property
    def duration_s(self) -> float:
        return self.frames / self.sample_rate if self.sample_rate else 0.0


def info(path: Path) -> AudioInfo:
    import soundfile as sf

    i = sf.info(str(path))
    return AudioInfo(int(i.samplerate), int(i.frames), int(i.channels))


def read(
    path: Path,
    start: int = 0,
    frames: int = -1,
    *,
    mono: bool = False,
    sr_out: int | None = None,
) -> np.ndarray:
    """float32 [n] (mono) or [n, ch]; `start`/`frames` are in the file's sample rate."""
    import soundfile as sf

    x, sr = sf.read(str(path), start=start, frames=frames, dtype="float32", always_2d=True)
    if mono:
        x = x.mean(axis=1, keepdims=True)
    if sr_out and sr_out != sr and len(x):
        import soxr

        x = soxr.resample(x, sr, sr_out, quality="HQ").astype(np.float32, copy=False)
    return np.asarray(x[:, 0] if mono else x)


def iter_chunks(
    path: Path,
    chunk_s: float,
    context_s: float = 0.0,
    *,
    mono: bool = True,
    sr_out: int | None = None,
) -> Iterator[tuple[int, np.ndarray]]:
    """(start sample in the *output* rate, audio) for consecutive chunks. Each chunk carries up to
    `context_s` of extra audio before and after (clipped at the file edges), for models that need
    surrounding context; `start` is where the chunk's own part begins."""
    inf = info(path)
    sr = inf.sample_rate
    out_sr = sr_out or sr
    step = max(1, round(chunk_s * sr))
    ctx = round(context_s * sr)
    for s in range(0, inf.frames, step):
        lo = max(0, s - ctx)
        hi = min(inf.frames, s + step + ctx)
        audio = read(path, lo, hi - lo, mono=mono, sr_out=out_sr)
        yield round(s * out_sr / sr), audio


class FlacWriter:
    """`with FlacWriter(path, sr, 2) as w: w.write(block)`: 16-bit FLAC, samples clipped."""

    def __init__(self, path: Path, sample_rate: int, channels: int) -> None:
        import soundfile as sf

        self._f = sf.SoundFile(
            str(path),
            "w",
            samplerate=sample_rate,
            channels=channels,
            format="FLAC",
            subtype="PCM_16",
        )
        self.frames = 0

    def write(self, block: np.ndarray) -> None:
        if len(block):
            self._f.write(np.clip(block, -1.0, 1.0))
            self.frames += len(block)

    def close(self) -> None:
        self._f.close()

    def __enter__(self) -> FlacWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def block_power(x: np.ndarray, block: int) -> np.ndarray:
    """Mean square per block of `block` samples (mono, or summed over channels' mean)."""
    if x.ndim == 2:
        x = x.mean(axis=1)
    n = math.ceil(len(x) / block) if len(x) else 0
    if not n:
        return np.zeros(0, np.float64)
    pad = np.zeros(n * block, np.float64)
    pad[: len(x)] = x
    return np.asarray((pad.reshape(n, block) ** 2).mean(axis=1))


def to_db(power: np.ndarray) -> np.ndarray:
    return np.asarray(10.0 * np.log10(np.maximum(power, EPS)))


def block_db_file(path: Path, hz: float, chunk_s: float = 60.0) -> np.ndarray:
    """RMS level (dBFS) of a whole file in steps of 1/hz seconds."""
    inf = info(path)
    block = max(1, round(inf.sample_rate / hz))
    # chunks must hold whole blocks so the grid never shifts
    step = max(block, (round(chunk_s * inf.sample_rate) // block) * block)
    parts = []
    for s in range(0, inf.frames, step):
        parts.append(block_power(read(path, s, min(step, inf.frames - s), mono=True), block))
    return to_db(np.concatenate(parts)) if parts else np.zeros(0)
