"""AudioSet sound tagging (527 classes) over long audio, frame by frame.

* `panns`: PANNs **Cnn14_DecisionLevelMax** (Kong et al. 2020, sound event detection head; MIT
  licence). The model definition is vendored below because the `panns_inference` package shells
  out to `wget` when it is imported. Weights (`Cnn14_DecisionLevelMax_mAP=0.385.pth`, 320 MB,
  Zenodo record 3987831) download once into `AMM_MODEL_DIR/panns/` and are checked by sha256.
  Input is 32 kHz mono. The head predicts every 320 ms (`native_hz` 3.125).
* `heuristic`: a weight-free stand-in for tests and offline machines. It scores only a handful of
  classes (Speech, Music, Singing, Silence, Explosion) from spectral flatness, harmonicity and
  syllable-rate modulation. It is not a model: it keeps the pipeline and UI working.

`tag_long` runs a tagger over a whole file in chunks with context, and returns probabilities at a
fixed `out_hz` (mean of the frames in each output step), so memory stays bounded for any runtime.
The AudioSet ontology labels ship in `amm/ml/data/audioset_labels.csv` (CC BY 4.0, Google).
"""

from __future__ import annotations

import csv
import hashlib
import math
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np

LABELS_CSV = Path(__file__).parent / "data" / "audioset_labels.csv"
PANNS_FILE = "Cnn14_DecisionLevelMax_mAP=0.385.pth"
PANNS_URL = (
    "https://zenodo.org/record/3987831/files/Cnn14_DecisionLevelMax_mAP%3D0.385.pth?download=1"
)
PANNS_SHA256 = "dd3b4043a87d4ec13df8082c0fcfee3fb5084151808e47e060987a95eabdd142"


@lru_cache(maxsize=1)
def audioset_labels() -> tuple[str, ...]:
    with LABELS_CSV.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return tuple(r["display_name"] for r in sorted(rows, key=lambda r: int(r["index"])))


def label_index() -> dict[str, int]:
    return {name: i for i, name in enumerate(audioset_labels())}


class Tagger(Protocol):
    name: str
    device: str
    sample_rate: int
    native_hz: float

    def frames(self, audio: np.ndarray) -> np.ndarray:
        """mono float32 at `sample_rate` → [n_frames, 527] probabilities at `native_hz`."""
        ...

    def close(self) -> None: ...


# --------------------------------------------------------------------------------------------
# PANNs Cnn14_DecisionLevelMax (vendored from qiuqiangkong/panns_inference, MIT licence)
# --------------------------------------------------------------------------------------------
def _build_cnn14_sed(classes: int) -> Any:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    from torchlibrosa.stft import LogmelFilterBank, Spectrogram

    class ConvBlock(nn.Module):
        def __init__(self, cin: int, cout: int) -> None:
            super().__init__()
            self.conv1 = nn.Conv2d(cin, cout, 3, 1, 1, bias=False)
            self.conv2 = nn.Conv2d(cout, cout, 3, 1, 1, bias=False)
            self.bn1 = nn.BatchNorm2d(cout)
            self.bn2 = nn.BatchNorm2d(cout)

        def forward(self, x: Any, pool: tuple[int, int]) -> Any:
            x = F.relu_(self.bn1(self.conv1(x)))
            x = F.relu_(self.bn2(self.conv2(x)))
            return F.avg_pool2d(x, kernel_size=pool)

    class Cnn14SED(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.spectrogram_extractor = Spectrogram(
                n_fft=1024,
                hop_length=320,
                win_length=1024,
                window="hann",
                center=True,
                pad_mode="reflect",
                freeze_parameters=True,
            )
            self.logmel_extractor = LogmelFilterBank(
                sr=32000,
                n_fft=1024,
                n_mels=64,
                fmin=50,
                fmax=14000,
                ref=1.0,
                amin=1e-10,
                top_db=None,
                freeze_parameters=True,
            )
            self.bn0 = nn.BatchNorm2d(64)
            chans = [1, 64, 128, 256, 512, 1024, 2048]
            for i in range(6):
                setattr(self, f"conv_block{i + 1}", ConvBlock(chans[i], chans[i + 1]))
            self.fc1 = nn.Linear(2048, 2048, bias=True)
            self.fc_audioset = nn.Linear(2048, classes, bias=True)

        def forward(self, wav: Any) -> Any:
            x = self.logmel_extractor(self.spectrogram_extractor(wav))  # [b, 1, t, 64]
            x = self.bn0(x.transpose(1, 3)).transpose(1, 3)
            for i in range(6):
                x = getattr(self, f"conv_block{i + 1}")(x, (2, 2) if i < 5 else (1, 1))
            x = torch.mean(x, dim=3)
            x = F.max_pool1d(x, 3, 1, 1) + F.avg_pool1d(x, 3, 1, 1)
            x = F.relu_(self.fc1(x.transpose(1, 2)))
            return torch.sigmoid(self.fc_audioset(x))  # [b, t/32, classes]: one row per 320 ms

    return Cnn14SED()


def ensure_panns_weights(model_dir: Path, download: bool = True) -> Path:
    target = model_dir / "panns" / PANNS_FILE
    if target.is_file() and target.stat().st_size > 300_000_000:
        return target
    if not download:
        raise FileNotFoundError(f"PANNs weights missing: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".partial")
    h = hashlib.sha256()
    with urllib.request.urlopen(PANNS_URL, timeout=60) as resp, tmp.open("wb") as fh:
        while block := resp.read(1 << 20):
            h.update(block)
            fh.write(block)
    if h.hexdigest() != PANNS_SHA256:
        tmp.unlink(missing_ok=True)
        raise OSError("PANNs weights failed the sha256 check")
    tmp.replace(target)
    return target


class PannsTagger:
    sample_rate = 32000
    native_hz = 32000 / 320 / 32  # 3.125

    def __init__(self, weights: Path, device: str, batch_s: float = 60.0) -> None:
        import torch

        self.torch = torch
        model = _build_cnn14_sed(len(audioset_labels()))
        state = torch.load(weights, map_location="cpu", weights_only=True)["model"]
        model.load_state_dict(state, strict=False)
        model.eval()
        self.model: Any = model.to(device)
        self.device = device
        self.name = "panns/Cnn14_DecisionLevelMax"
        self.batch = max(1, round(batch_s * self.sample_rate))

    def frames(self, audio: np.ndarray) -> np.ndarray:
        torch = self.torch
        parts = []
        for i in range(0, len(audio), self.batch):
            seg = np.ascontiguousarray(audio[i : i + self.batch], dtype=np.float32)
            if len(seg) < 1024:  # less than one FFT window
                seg = np.pad(seg, (0, 1024 - len(seg)))
            with torch.inference_mode():
                out = self.model(torch.from_numpy(seg)[None].to(self.device))
            parts.append(out[0].float().cpu().numpy())
        return np.concatenate(parts) if parts else np.zeros((0, len(audioset_labels())), np.float32)

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.model = None
        free_device_memory()


# --------------------------------------------------------------------------------------------
# Weight-free heuristic tagger (tests / offline)
# --------------------------------------------------------------------------------------------
class HeuristicTagger:
    sample_rate = 16000
    native_hz = 10.0
    device = "cpu"

    def __init__(self) -> None:
        self.name = "heuristic_v2"
        idx = label_index()
        self.ix = {k: idx[k] for k in ("Speech", "Music", "Singing", "Silence", "Explosion")}

    def frames(self, audio: np.ndarray) -> np.ndarray:
        """Three cues per 100 ms frame: level, voice-band (300-3400 Hz) level modulation over
        +-1 s (syllables; a kick drum sits below the band), and spectral stability (cosine of
        consecutive mean-removed log spectra: sustained chords ~0.95, a gliding voice ~0.7)."""
        sr, hop, n_fft = self.sample_rate, 1600, 2048
        n = max(1, math.ceil(len(audio) / hop))
        out = np.zeros((n, len(audioset_labels())), np.float32)
        x = np.pad(np.asarray(audio, np.float32), (0, n * hop + n_fft - len(audio)))
        win = np.hanning(n_fft).astype(np.float32)
        freqs = np.fft.rfftfreq(n_fft, 1 / sr)
        voice = (freqs > 300) & (freqs < 3400)
        band = (freqs > 200) & (freqs < 4000)
        frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop][:n]
        mag = np.abs(np.fft.rfft(frames * win, axis=1)) + 1e-9
        rms = np.sqrt(np.mean(frames**2, axis=1)) + 1e-12
        db = 20 * np.log10(rms)
        flat = np.exp(np.mean(np.log(mag), axis=1)) / np.mean(mag, axis=1)  # 1 noise, 0 tonal
        vfrac = mag[:, voice].sum(1) / mag.sum(1)
        vdb = 10 * np.log10((mag[:, voice] ** 2).sum(1) + 1e-12)
        logs = np.log(mag[:, band])
        logs -= logs.mean(1, keepdims=True)
        unit = logs / (np.linalg.norm(logs, axis=1, keepdims=True) + 1e-9)
        sim = np.r_[1.0, np.sum(unit[1:] * unit[:-1], axis=1)]
        mod = np.array([np.std(np.diff(vdb[max(0, j - 10) : j + 11])) for j in range(n)])
        loud = np.clip((db + 50) / 30, 0, 1)
        modn = np.clip(mod / 10, 0, 1)
        steady = np.clip((sim - 0.6) / 0.3, 0, 1)
        tonal = np.clip((0.35 - flat) / 0.3, 0, 1)
        out[:, self.ix["Silence"]] = 1 - loud
        out[:, self.ix["Music"]] = loud * tonal * steady
        out[:, self.ix["Speech"]] = (
            loud * tonal * modn * np.clip(2 * vfrac, 0, 1) * (1 - 0.5 * steady)
        )
        out[:, self.ix["Singing"]] = 0.6 * loud * tonal * steady * modn * vfrac
        out[:, self.ix["Explosion"]] = loud * np.clip((flat - 0.5) / 0.3, 0, 1) * (db > -12)
        return out

    def close(self) -> None:
        pass


def load_tagger(backend: str, model_dir: Path, device: str) -> Tagger:
    if backend == "heuristic":
        return HeuristicTagger()
    return PannsTagger(ensure_panns_weights(model_dir), device)


# --------------------------------------------------------------------------------------------
# Long files
# --------------------------------------------------------------------------------------------
def tag_long(
    tagger: Tagger,
    chunks: Iterator[tuple[int, np.ndarray]],
    total_samples: int,
    out_hz: float,
    context_samples: int,
    on_chunk: Callable[[float], None] | None = None,
) -> np.ndarray:
    """`chunks` yields (start_sample, mono audio at tagger.sample_rate) covering the file in order,
    each with `context_samples` of extra audio before and after the part it stands for (except at
    the file edges). Returns [ceil(duration·out_hz), 527] float16, the mean of native frames per
    output step."""
    sr = tagger.sample_rate
    n_out = max(1, math.ceil(total_samples / sr * out_hz))
    acc = np.zeros((n_out, len(audioset_labels())), np.float32)
    cnt = np.zeros(n_out, np.float32)
    for start, audio in chunks:
        lead = min(context_samples, start)
        probs = tagger.frames(audio)
        if not len(probs):
            continue
        t = (start - lead) / sr + (np.arange(len(probs)) + 0.5) / tagger.native_hz
        core_lo = start / sr
        core_hi = (start - lead + len(audio)) / sr - (
            context_samples / sr if start - lead + len(audio) < total_samples else 0
        )
        keep = (t >= core_lo) & (t < core_hi)
        idx = np.clip((t[keep] * out_hz).astype(np.int64), 0, n_out - 1)
        np.add.at(acc, idx, probs[keep])
        np.add.at(cnt, idx, 1)
        if on_chunk:
            on_chunk(min(1.0, (start + len(audio) - lead) / max(total_samples, 1)))
    # steps without a native frame (out_hz > native_hz) take the nearest filled step
    filled = np.flatnonzero(cnt)
    if filled.size and filled.size < n_out:
        near = filled[np.clip(np.searchsorted(filled, np.arange(n_out)), 0, filled.size - 1)]
        prev = filled[np.clip(np.searchsorted(filled, np.arange(n_out)) - 1, 0, filled.size - 1)]
        pick = np.where(
            np.abs(prev - np.arange(n_out)) <= np.abs(near - np.arange(n_out)), prev, near
        )
        acc[cnt == 0] = acc[pick[cnt == 0]]
        cnt[cnt == 0] = cnt[pick[cnt == 0]]
    return (acc / np.maximum(cnt, 1)[:, None]).astype(np.float16)


def columns(probs: np.ndarray, names: Sequence[str]) -> np.ndarray:
    """[T, len(names)] float32: the named AudioSet classes."""
    idx = label_index()
    return (
        np.stack([probs[:, idx[n]].astype(np.float32) for n in names], axis=1)
        if names
        else np.zeros((len(probs), 0), np.float32)
    )
