"""Music clip embeddings for BGM cues.

* `clap`: LAION CLAP (`laion/clap-htsat-unfused` via transformers; 48 kHz, 10 s clips, 512-d,
  audio and text share one space, so cues also get a zero-shot mood from text prompts). Weights
  come from the HF hub cache. `laion/larger_clap_music` was tried first: its HF checkpoint gives
  collapsed embeddings (cosine ≈ 0.999 between music and white noise) under transformers 4.57 and
  5.27 alike, so it is not used.
* `chroma`: weight-free (tests, offline): mean + std of a 12-bin chroma and 13 MFCCs over the
  clip (librosa), L2-normalised. Captures harmony/timbre, no text space (no mood).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np


class MusicEmbedder(Protocol):
    name: str
    device: str
    sample_rate: int
    clip_s: float
    has_text: bool

    def embed(self, clips: Sequence[np.ndarray]) -> np.ndarray: ...

    def embed_text(self, prompts: Sequence[str]) -> np.ndarray: ...

    def close(self) -> None: ...


def _l2(x: np.ndarray) -> np.ndarray:
    return np.asarray(x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12), np.float32)


class ClapEmbedder:
    sample_rate = 48000
    clip_s = 10.0
    has_text = True

    def __init__(self, model: str, device: str, batch: int = 16) -> None:
        import torch
        from transformers import ClapModel, ClapProcessor

        self.torch = torch
        self.processor: Any = ClapProcessor.from_pretrained(model)
        net: Any = ClapModel.from_pretrained(model)
        self.model: Any = net.eval().to(device)
        self.device = device
        self.name = f"clap/{model}"
        self.batch = batch

    @staticmethod
    def _pooled(out: Any) -> Any:
        return out if hasattr(out, "shape") else out.pooler_output

    def embed(self, clips: Sequence[np.ndarray]) -> np.ndarray:
        if not clips:
            return np.zeros((0, 512), np.float32)
        parts = []
        for i in range(0, len(clips), self.batch):
            inp = self.processor(
                audio=list(clips[i : i + self.batch]),
                sampling_rate=self.sample_rate,
                return_tensors="pt",
            )
            with self.torch.inference_mode():
                e = self._pooled(self.model.get_audio_features(**inp.to(self.device)))
            parts.append(e.float().cpu().numpy())
        return _l2(np.concatenate(parts))

    def embed_text(self, prompts: Sequence[str]) -> np.ndarray:
        inp = self.processor(text=list(prompts), return_tensors="pt", padding=True)
        with self.torch.inference_mode():
            e = self._pooled(self.model.get_text_features(**inp.to(self.device)))
        return _l2(e.float().cpu().numpy())

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.model = None
        free_device_memory()


class ChromaEmbedder:
    sample_rate = 22050
    clip_s = 10.0
    has_text = False
    device = "cpu"

    def __init__(self) -> None:
        self.name = "chroma_mfcc_v1"

    def embed(self, clips: Sequence[np.ndarray]) -> np.ndarray:
        import librosa

        out = []
        for c in clips:
            c = np.asarray(c, np.float32)
            if len(c) < 2048:
                c = np.pad(c, (0, 2048 - len(c)))
            chroma = librosa.feature.chroma_stft(
                y=c, sr=self.sample_rate, n_fft=2048, hop_length=1024
            )
            mfcc = librosa.feature.mfcc(y=c, sr=self.sample_rate, n_mfcc=13, hop_length=1024)
            mfcc = (mfcc - mfcc.mean()) / (mfcc.std() + 1e-6)
            out.append(
                np.concatenate(
                    [chroma.mean(1), chroma.std(1), 0.5 * mfcc.mean(1), 0.5 * mfcc.std(1)]
                )
            )
        return _l2(np.asarray(out, np.float32)) if out else np.zeros((0, 50), np.float32)

    def embed_text(self, prompts: Sequence[str]) -> np.ndarray:
        raise NotImplementedError("chroma embeddings have no text space")

    def close(self) -> None:
        pass


def load_music_embedder(backend: str, model: str, device: str) -> MusicEmbedder:
    if backend == "chroma":
        return ChromaEmbedder()
    return ClapEmbedder(model, device)
