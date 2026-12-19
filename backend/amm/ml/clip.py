"""Image embeddings for keyframes.

* `open_clip`: SigLIP2 (default `ViT-B-16-SigLIP2-256`, webli). The weights download from the
  HuggingFace hub on first use into the HF cache (never into the repo). Runs on MPS when the
  device probe passes. Only the image tower is used here. P12 reuses the same model's text tower
  for its zero-shot tag bank, so the embeddings stay comparable.
* `color_hist`: a deterministic 3-D HSV histogram (no weights). For tests, offline machines and as a
  last resort. It separates "different place/lighting" well enough for scene grouping, though far
  worse than SigLIP.

Vectors are L2-normalised float32.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np


class ImageEmbedder(Protocol):
    name: str
    dim: int
    device: str

    def embed(self, paths: Sequence[Path]) -> np.ndarray: ...

    def close(self) -> None: ...


def _l2(x: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return np.asarray(x / np.maximum(n, 1e-12), dtype=np.float32)


class ColorHistEmbedder:
    dim = 8 * 4 * 4 + 16  # HSV histogram + a 4x4 grid of mean luma
    device = "cpu"

    def __init__(self) -> None:
        self.name = "color_hist_v1"

    def _one(self, path: Path) -> np.ndarray:
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            return np.zeros(self.dim, np.float32)
        small = cv2.resize(bgr, (64, 36), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
        hist = np.sqrt(hist / max(hist.sum(), 1.0))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        grid = cv2.resize(gray, (4, 4), interpolation=cv2.INTER_AREA).ravel()
        return np.concatenate([hist, 0.5 * grid]).astype(np.float32)

    def embed(self, paths: Sequence[Path]) -> np.ndarray:
        if not paths:
            return np.zeros((0, self.dim), np.float32)
        return _l2(np.stack([self._one(p) for p in paths]))

    def close(self) -> None:
        pass


class OpenClipEmbedder:
    def __init__(self, model: str, pretrained: str, device: str) -> None:
        import open_clip
        import torch

        self.torch = torch
        m, _, preprocess = open_clip.create_model_and_transforms(model, pretrained=pretrained)
        m.eval()
        self.visual: Any = m.visual.to(device)
        del m  # the text tower is not needed here
        self.preprocess: Callable[[Any], Any] = preprocess
        self.device = device
        self.name = f"{model}/{pretrained}"
        with torch.inference_mode():
            probe = self.visual(torch.zeros(1, 3, *self._size(), device=device))
        self.dim = int(probe.shape[-1])

    def _size(self) -> tuple[int, int]:
        size = getattr(self.visual, "image_size", None) or (224, 224)
        if isinstance(size, int):
            return (size, size)
        return (int(size[0]), int(size[1]))

    def embed(self, paths: Sequence[Path]) -> np.ndarray:
        from PIL import Image

        if not paths:
            return np.zeros((0, self.dim), np.float32)
        imgs = []
        for p in paths:
            with Image.open(p) as im:
                imgs.append(self.preprocess(im.convert("RGB")))
        x = self.torch.stack(imgs).to(self.device)
        with self.torch.inference_mode():
            e = self.visual(x).float().cpu().numpy()
        return _l2(e)

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.visual = None
        free_device_memory()


def load_embedder(backend: str, model: str, pretrained: str, device: str) -> ImageEmbedder:
    if backend == "color_hist":
        return ColorHistEmbedder()
    return OpenClipEmbedder(model, pretrained, device)


class TextTower:
    """The text side of an open_clip model (P12 zero-shot tags), with the model's own logit
    scale and bias (SigLIP: p = sigmoid(scale · cos + bias)). Text is cheap: runs on CPU."""

    def __init__(self, model: str, pretrained: str, device: str = "cpu") -> None:
        import open_clip
        import torch

        self.torch = torch
        m, _, _ = open_clip.create_model_and_transforms(model, pretrained=pretrained)
        m.eval()
        self.model: Any = m.to(device)
        self.tokenizer: Any = open_clip.get_tokenizer(model)
        self.device = device
        self.name = f"{model}/{pretrained}"
        with torch.no_grad():
            self.scale = float(m.logit_scale.exp().item())
            bias = getattr(m, "logit_bias", None)
            self.bias = float(bias.item()) if bias is not None else 0.0

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), np.float32)
        with self.torch.inference_mode():
            e = self.model.encode_text(self.tokenizer(list(texts)).to(self.device))
        return _l2(e.float().cpu().numpy())

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.model = None
        free_device_memory()
