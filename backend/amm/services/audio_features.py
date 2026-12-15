"""Signal features for the `audio_features` stage (numpy/scipy, streamed in chunks).

Loudness follows ITU-R BS.1770-4 / EBU R128: K-weighting (a high shelf and a high pass, the
standard biquads re-derived for any sample rate, as libebur128 does), the mean square per 100 ms
block summed over channels, then

* momentary loudness: 400 ms windows, short-term loudness: 3 s windows (both centred on the block,
  10 Hz), in LUFS = -0.691 + 10·log10(mean square);
* integrated loudness: 400 ms blocks gated at -70 LUFS, then at -10 LU below the ungated mean;
* loudness range (LRA): 95th - 10th percentile of short-term values gated at -70 LUFS and at -20 LU.

Other per-step features (see `audio_features` stage for the series they become):

* `dynamic_range`: a local LRA (p95 - p10 of short-term loudness) over a centred window;
* `crest_db`: peak / RMS per second (transient-heavy sound has a high crest factor);
* spectral flux: mean positive log-magnitude difference between STFT frames (100 fps at 16 kHz),
  and onsets (local maxima above an adaptive threshold) per second;
* music energy: the music stem's RMS mapped from [floor, ceil] dBFS to [0, 1];
* tempo: the strongest beat period in the music stem's onset envelope (autocorrelation over a
  window, 60-200 BPM), only where there is music;
* silence ratio: the share of 100 ms blocks below `silence_db` in a centred window;
* intelligibility proxy: dialogue-stem vs music-stem energy ratio (dB) in speech frames.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np

LUFS_OFFSET = -0.691


# --------------------------------------------------------------------------------------------
# K-weighting
# --------------------------------------------------------------------------------------------
def k_weighting_sos(sr: int) -> np.ndarray:
    """Second-order sections for the BS.1770 pre-filter (shelf) + RLB filter (high pass)."""
    # shelf
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / sr)
    vh = 10 ** (g / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = [
        (vh + vb * k / q + k * k) / a0,
        2 * (k * k - vh) / a0,
        (vh - vb * k / q + k * k) / a0,
        1.0,
        2 * (k * k - 1) / a0,
        (1 - k / q + k * k) / a0,
    ]
    # high pass
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / sr)
    a0 = 1 + k / q + k * k
    hp = [1.0, -2.0, 1.0, 1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    return np.asarray([shelf, hp], dtype=np.float64)


class KWeighter:
    """Streams K-weighted mean square per block (summed over channels, weights 1.0 for L/R)."""

    def __init__(self, sr: int, channels: int, block_s: float = 0.1) -> None:
        from scipy.signal import sosfilt_zi

        self.sos = k_weighting_sos(sr)
        zi = sosfilt_zi(self.sos)
        self.zi = [zi * 0.0 for _ in range(channels)]
        self.block = round(sr * block_s)
        self.rem = np.zeros((0, channels))

    def feed(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import sosfilt

        x = np.asarray(x, np.float64)
        if x.ndim == 1:
            x = x[:, None]
        y = np.empty_like(x)
        for c in range(x.shape[1]):
            y[:, c], self.zi[c] = sosfilt(self.sos, x[:, c], zi=self.zi[c])
        buf = np.concatenate([self.rem, y]) if len(self.rem) else y
        n = len(buf) // self.block
        self.rem = buf[n * self.block :]
        if not n:
            return np.zeros(0)
        b = buf[: n * self.block].reshape(n, self.block, -1)
        return np.asarray((b**2).mean(axis=1).sum(axis=1))

    def finish(self) -> np.ndarray:
        if not len(self.rem):
            return np.zeros(0)
        out = np.asarray([(self.rem**2).mean(axis=0).sum()])
        self.rem = self.rem[:0]
        return out


def lufs(ms: np.ndarray) -> np.ndarray:
    return np.asarray(LUFS_OFFSET + 10 * np.log10(np.maximum(ms, 1e-12)))


def centred_mean(x: np.ndarray, width: int) -> np.ndarray:
    """Mean over a centred window of `width` samples (shrinks at the edges)."""
    if not len(x):
        return x
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(len(x))
    lo = np.clip(i - width // 2, 0, len(x))
    hi = np.clip(i - width // 2 + width, 0, len(x))
    return np.asarray((c[hi] - c[lo]) / np.maximum(hi - lo, 1))


def trailing_mean(x: np.ndarray, width: int) -> np.ndarray:
    """Mean over the `width` samples ending at each index (the BS.1770 window definition)."""
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(1, len(x) + 1)
    lo = np.clip(i - width, 0, None)
    return np.asarray((c[i] - c[lo]) / (i - lo))


def integrated_lufs(block_ms: np.ndarray, block_s: float = 0.1) -> float | None:
    """Gated integrated loudness from 100 ms block mean squares (400 ms gating blocks, 75 %
    overlap). None when everything is below the absolute gate."""
    per = round(0.4 / block_s)
    g = block_ms if len(block_ms) < per else trailing_mean(block_ms, per)[per - 1 :]
    loud = lufs(g)
    g = g[loud > -70]
    if not len(g):
        return None
    rel = float(lufs(np.asarray([g.mean()]))[0]) - 10
    g2 = g[lufs(g) > rel]
    return float(lufs(np.asarray([g2.mean()]))[0]) if len(g2) else None


def loudness_range(short_term: np.ndarray) -> float | None:
    st = short_term[short_term > -70]
    if len(st) < 2:
        return None
    ms = 10 ** ((st - LUFS_OFFSET) / 10)
    rel = float(lufs(np.asarray([ms.mean()]))[0]) - 20
    st = st[st > rel]
    if len(st) < 2:
        return None
    return float(np.percentile(st, 95) - np.percentile(st, 10))


def local_range(short_term: np.ndarray, width: int, step: int, floor: float = -70.0) -> np.ndarray:
    """p95 - p10 of gated short-term loudness over a centred window, sampled every `step`."""
    n = math.ceil(len(short_term) / step)
    out = np.full(n, np.nan)
    for j in range(n):
        c = j * step + step // 2
        w = short_term[max(0, c - width // 2) : c + width // 2]
        w = w[w > floor]
        if len(w) >= 4:
            out[j] = float(np.percentile(w, 95) - np.percentile(w, 10))
    return out


# --------------------------------------------------------------------------------------------
# Spectral flux, onsets, tempo
# --------------------------------------------------------------------------------------------
def stft_flux(x: np.ndarray, n_fft: int = 1024, hop: int = 160) -> np.ndarray:
    """Spectral flux per hop (mean positive log-magnitude difference)."""
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    n = 1 + (len(x) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    frames = x[idx] * np.hanning(n_fft)[None, :]
    mag = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
    d = np.diff(mag, axis=0, prepend=mag[:1])
    return np.asarray(np.maximum(d, 0).mean(axis=1))


def pick_onsets(
    env: np.ndarray, fps: float, wait_s: float = 0.05, delta: float = 0.05, window_s: float = 0.5
) -> np.ndarray:
    """Indices of local maxima above a moving average + delta (relative to the envelope's
    robust scale), at least `wait_s` apart."""
    if len(env) < 3:
        return np.zeros(0, np.int64)
    scale = float(np.percentile(env, 95)) or 1.0
    e = env / scale
    avg = centred_mean(e, max(1, round(window_s * fps)))
    peak = (e[1:-1] >= e[:-2]) & (e[1:-1] > e[2:]) & (e[1:-1] > avg[1:-1] + delta)
    cand = np.flatnonzero(peak) + 1
    out: list[int] = []
    wait = max(1, round(wait_s * fps))
    for c in cand:
        if not out or c - out[-1] >= wait:
            out.append(int(c))
    return np.asarray(out, np.int64)


def tempo_track(
    env: np.ndarray, fps: float, window_s: float, step_s: float, bpm_range: tuple[float, float]
) -> tuple[np.ndarray, np.ndarray]:
    """(bpm, strength) every `step_s` from windowed autocorrelation of an onset envelope. Strength
    is the normalised autocorrelation at the chosen lag (0-1)."""
    win = max(8, round(window_s * fps))
    step = max(1, round(step_s * fps))
    lo = max(1, round(60 * fps / bpm_range[1]))
    hi = round(60 * fps / bpm_range[0])
    n = math.ceil(len(env) / step)
    bpm = np.full(n, np.nan)
    strength = np.zeros(n)
    lags = np.arange(lo, hi + 1)
    # a mild prior around 120 BPM (log-Gaussian, as in librosa's tempo estimator)
    prior = np.exp(-0.5 * (np.log2(60 * fps / lags / 120) / 1.0) ** 2)
    for j in range(n):
        c = j * step + step // 2
        w = env[max(0, c - win // 2) : c + win // 2]
        if len(w) < hi * 2:
            continue
        w = w - w.mean()
        den = float((w * w).sum())
        if den <= 1e-12:
            continue
        ac = np.asarray([float((w[:-lag] * w[lag:]).sum()) / den for lag in lags])
        k = int(np.argmax(ac * prior))
        # parabolic interpolation of the peak: integer lags alone quantise BPM in ~2 % steps
        lag = float(lags[k])
        if 0 < k < len(ac) - 1:
            a, b, c3 = ac[k - 1], ac[k], ac[k + 1]
            d = a - 2 * b + c3
            if d < 0:
                lag += float(np.clip(0.5 * (a - c3) / d, -0.5, 0.5))
        bpm[j] = 60 * fps / lag
        strength[j] = max(0.0, float(ac[k]))
    return bpm, strength


def chunked(x_len: int, step: int) -> Iterator[tuple[int, int]]:
    for s in range(0, x_len, step):
        yield s, min(x_len, s + step)
