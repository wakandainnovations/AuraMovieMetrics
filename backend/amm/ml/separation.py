"""Music source separation for long films, in bounded memory.

Backends (`audio_separation.backend` in profiles.yaml):

* `demucs`: Demucs v4 (`htdemucs_ft` by default: a bag of 4 fine-tuned HTDemucs models, one per
  source). Weights download into the torch hub cache on first use (never into the repo). On MPS,
  PyTorch cannot run a convolution whose output is longer than 65536 samples, and HTDemucs' time
  branch works on 7.8 s x 44.1 kHz = 344k samples. `patch_long_convs` makes the model's own
  Conv1d/ConvTranspose1d layers run in time blocks (exact: each block sees its full receptive
  field; transposed convs overlap-add). Nothing global in torch is patched.
* `hpss`: a weight-free fallback (tests, offline machines, the `fast` profile). Median-filter
  harmonic/percussive separation plus a mid/side split: vocals ≈ harmonic mid minus side,
  drums ≈ percussive, bass ≈ harmonic below 160 Hz, other = the rest. Much worse than Demucs; it
  only keeps the pipeline and UI working.

A film is processed in **chunks** (`chunk_s` long, with `context_s` extra audio on each side so the
model never sees a chunk edge inside the kept part). The kept parts are joined with a short
equal-gain crossfade. `plan_chunks` and `Crossfader` are pure and unit-tested.
"""

from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

SOURCES = ("vocals", "drums", "bass", "other")
MPS_MAX_OUT = 65536
BLOCK_OUT = 32768


# --------------------------------------------------------------------------------------------
# Chunk planning + assembly (pure)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Chunk:
    idx: int
    keep_start: int  # samples: the part of the output this chunk contributes…
    keep_end: int
    read_start: int  # …and the input read for it (keep ± context, clipped to the file)
    read_end: int

    @property
    def offset(self) -> int:
        """Where the kept part starts inside the read buffer."""
        return self.keep_start - self.read_start


def plan_chunks(
    n_samples: int, sr: int, chunk_s: float, context_s: float, xfade_s: float
) -> list[Chunk]:
    """Split [0, n) into kept parts of ~chunk_s. Each kept part is extended by xfade/2 on inner
    edges (so neighbours overlap by `xfade` samples to crossfade), and read with `context_s`
    more audio on each side."""
    if n_samples <= 0:
        return []
    step = max(1, round(chunk_s * sr))
    half = max(0, round(xfade_s * sr / 2))
    ctx = max(0, round(context_s * sr))
    bounds = [*range(0, n_samples, step), n_samples]
    if len(bounds) > 2 and bounds[-1] - bounds[-2] < step // 4:  # no tiny tail chunk
        bounds.pop(-2)
    out = []
    for i in range(len(bounds) - 1):
        ks = max(0, bounds[i] - (half if i > 0 else 0))
        ke = min(n_samples, bounds[i + 1] + (half if i < len(bounds) - 2 else 0))
        out.append(Chunk(i, ks, ke, max(0, ks - ctx), min(n_samples, ke + ctx)))
    return out


class Crossfader:
    """Joins consecutive kept parts that overlap by `overlap` samples with an equal-gain linear
    crossfade, emitting finished audio as soon as it cannot change any more."""

    def __init__(self, overlap: int) -> None:
        self.overlap = overlap
        self.tail: np.ndarray | None = None  # [overlap, ch] held back from the previous part

    def push(self, part: np.ndarray, first: bool, last: bool) -> np.ndarray:
        """`part` is [n, ch]. Returns the samples that are final now."""
        part = np.asarray(part, dtype=np.float32)
        ov = self.overlap
        if not first and self.tail is not None and ov:
            n = min(ov, len(part), len(self.tail))
            ramp = np.linspace(0.0, 1.0, n + 2, dtype=np.float32)[1:-1, None]
            head = self.tail[:n] * (1 - ramp) + part[:n] * ramp
            part = np.concatenate([head, part[n:]])
        if last or not ov or len(part) <= ov:
            self.tail = None
            return part
        self.tail = part[-ov:].copy()
        return part[:-ov]


# --------------------------------------------------------------------------------------------
# MPS: long convolutions in time blocks
# --------------------------------------------------------------------------------------------
def _conv1d_blocks(mod: Any, x: Any) -> Any:
    import torch.nn.functional as F

    (k,), (s,), (d,) = mod.kernel_size, mod.stride, mod.dilation
    if isinstance(mod.padding, str) or mod.padding_mode != "zeros":
        return mod._amm_forward(x)
    p = mod.padding[0]
    if p:
        x = F.pad(x, (p, p))
    span = d * (k - 1) + 1
    n_out = (x.shape[-1] - span) // s + 1
    if n_out <= MPS_MAX_OUT:
        return F.conv1d(x, mod.weight, mod.bias, s, 0, d, mod.groups)
    parts = []
    for j0 in range(0, n_out, BLOCK_OUT):
        j1 = min(n_out, j0 + BLOCK_OUT)
        seg = x[..., j0 * s : (j1 - 1) * s + span]
        parts.append(F.conv1d(seg, mod.weight, mod.bias, s, 0, d, mod.groups))
    import torch

    return torch.cat(parts, dim=-1)


def _conv_t1d_blocks(mod: Any, x: Any, output_size: Any = None) -> Any:
    import torch
    import torch.nn.functional as F

    (k,), (s,), (d,), (p,) = mod.kernel_size, mod.stride, mod.dilation, mod.padding
    (op,) = mod.output_padding
    n_in = x.shape[-1]
    full = (n_in - 1) * s + d * (k - 1) + 1 + op
    if output_size is not None:
        return mod._amm_forward(x, output_size)
    if full - 2 * p <= MPS_MAX_OUT:
        return mod._amm_forward(x)
    out = torch.zeros(*x.shape[:-2], mod.out_channels, full, device=x.device, dtype=x.dtype)
    step = max(1, (BLOCK_OUT - d * (k - 1)) // s)
    for i0 in range(0, n_in, step):
        i1 = min(n_in, i0 + step)
        y = F.conv_transpose1d(x[..., i0:i1], mod.weight, None, s, 0, 0, mod.groups, d)
        out[..., i0 * s : i0 * s + y.shape[-1]] += y
    if mod.bias is not None:
        out += mod.bias[:, None]
    return out[..., p : full - p] if p else out


def patch_long_convs(model: Any) -> int:
    """Make every Conv1d / ConvTranspose1d inside `model` run in blocks when its output would be
    longer than MPS allows. Returns how many layers were patched."""
    import torch.nn as nn

    n = 0
    for m in model.modules():
        if getattr(m, "_amm_forward", None) is not None:
            continue
        if isinstance(m, nn.Conv1d | nn.ConvTranspose1d):
            blocks = _conv1d_blocks if isinstance(m, nn.Conv1d) else _conv_t1d_blocks
            setattr(m, "_amm_forward", m.forward)  # noqa: B010 (nn.Module attribute)
            setattr(m, "forward", types.MethodType(blocks, m))  # noqa: B010
            n += 1
    return n


# --------------------------------------------------------------------------------------------
# Separators
# --------------------------------------------------------------------------------------------
class Separator(Protocol):
    name: str
    device: str
    sample_rate: int
    sources: tuple[str, ...]

    def separate(self, audio: np.ndarray) -> np.ndarray:
        """audio [n, 2] float32 at `sample_rate` → [len(sources), n, 2] float32."""
        ...

    def close(self) -> None: ...


class DemucsSeparator:
    def __init__(self, model: str, device: str, shifts: int, overlap: float) -> None:
        import torch
        from demucs.pretrained import get_model

        self.torch = torch
        self.model: Any = get_model(model)
        self.model.eval()
        self.patched = patch_long_convs(self.model) if device == "mps" else 0
        self.name = f"demucs/{model}"
        self.device = device
        self.sample_rate = int(self.model.samplerate)
        self.sources: tuple[str, ...] = tuple(str(x) for x in self.model.sources)
        self.shifts = shifts
        self.overlap = overlap

    def separate(self, audio: np.ndarray) -> np.ndarray:
        from demucs.apply import apply_model

        torch = self.torch
        x = torch.from_numpy(np.ascontiguousarray(audio.T, dtype=np.float32))
        ref = x.mean(0)
        mean, std = float(ref.mean()), float(ref.std())
        std = std if std > 1e-8 else 1.0
        with torch.inference_mode():
            out = apply_model(
                self.model,
                ((x - mean) / std)[None],
                device=self.device,
                shifts=self.shifts,
                split=True,
                overlap=self.overlap,
                progress=False,
            )[0]
        out = out * std + mean
        return np.ascontiguousarray(out.cpu().numpy().transpose(0, 2, 1), dtype=np.float32)

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.model = None
        free_device_memory()


class HpssSeparator:
    """Weight-free approximation (see module doc)."""

    sources: tuple[str, ...] = SOURCES
    device = "cpu"

    def __init__(self, sample_rate: int) -> None:
        self.name = "hpss_v1"
        self.sample_rate = sample_rate

    def separate(self, audio: np.ndarray) -> np.ndarray:
        import librosa

        n = len(audio)
        mid = audio.mean(axis=1)
        side = (audio[:, 0] - audio[:, 1]) / 2 if audio.shape[1] > 1 else np.zeros(n, np.float32)
        n_fft, hop = 2048, 512
        spec = librosa.stft(mid, n_fft=n_fft, hop_length=hop)
        harm, perc = librosa.decompose.hpss(spec, margin=1.0)
        freqs = librosa.fft_frequencies(sr=self.sample_rate, n_fft=n_fft)
        low = (freqs < 160)[:, None]
        voice_band = ((freqs >= 160) & (freqs <= 4000))[:, None]
        bass = np.where(low, harm, 0)
        vocals = np.where(voice_band, harm, 0) * 0.8
        other = harm - bass - vocals

        def back(s: np.ndarray) -> np.ndarray:
            y = librosa.istft(s, hop_length=hop, length=n)
            return np.stack([y, y], axis=1).astype(np.float32)

        out = np.stack([back(vocals), back(perc), back(bass), back(other)])
        out[3, :, 0] += side
        out[3, :, 1] -= side
        return out

    def close(self) -> None:
        pass


def load_separator(
    backend: str, model: str, device: str, sample_rate: int, shifts: int, overlap: float
) -> Separator:
    if backend == "hpss":
        return HpssSeparator(sample_rate)
    return DemucsSeparator(model, device, shifts, overlap)
