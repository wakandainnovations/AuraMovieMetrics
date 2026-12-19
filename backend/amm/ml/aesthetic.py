"""Aesthetic score per keyframe.

* `laion`: the LAION improved aesthetic predictor (v2, `sac+logos+ava1-l14-linearMSE`, MIT,
  christophschuhmann/improved-aesthetic-predictor): a 5-layer linear MLP over the L2-normalised
  **OpenAI CLIP ViT-L/14** image embedding, trained on AVA + SAC + LAION-Logos ratings. Output is
  a 1-10 rating (most film frames land 4-6.5). The CLIP tower comes from open_clip (HF cache);
  the 3.7 MB head is downloaded once to `<model_dir>/laion_aesthetic/` and checked by sha256.
* `heuristic`: a weight-free stand-in (sharpness, contrast, colourfulness, exposure) mapped onto
  the same 1-10 range. Marked approximate; used by tests and when the model cannot load.
"""

from __future__ import annotations

import hashlib
import math
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

# the file on `main` is pinned by HEAD_SHA256 below (a changed file fails the checksum)
HEAD_URL = (
    "https://github.com/christophschuhmann/improved-aesthetic-predictor/raw/main/"
    "sac+logos+ava1-l14-linearMSE.pth"
)
HEAD_FILE = "sac+logos+ava1-l14-linearMSE.pth"
HEAD_SHA256 = "21dd590f3ccdc646f0d53120778b296013b096a035a2718c9cb0d511bff0f1e0"


class AestheticUnavailable(RuntimeError):
    pass


class AestheticScorer(Protocol):
    name: str
    device: str

    def score(self, paths: Sequence[Path]) -> np.ndarray: ...

    def close(self) -> None: ...


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_head(model_dir: Path, *, download: bool = True) -> Path:
    path = model_dir / "laion_aesthetic" / HEAD_FILE
    if path.is_file() and _sha256(path) == HEAD_SHA256:
        return path
    if not download:
        raise AestheticUnavailable(f"LAION aesthetic head is not in {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(HEAD_URL, timeout=60) as r, open(tmp, "wb") as fh:
            fh.write(r.read())
    except Exception as exc:  # network, disk
        tmp.unlink(missing_ok=True)
        raise AestheticUnavailable(f"could not download the aesthetic head ({exc})") from exc
    if _sha256(tmp) != HEAD_SHA256:
        tmp.unlink(missing_ok=True)
        raise AestheticUnavailable("aesthetic head failed the checksum")
    tmp.replace(path)
    return path


class LaionAesthetic:
    def __init__(self, model_dir: Path, clip_model: str, clip_pretrained: str, device: str):
        import open_clip
        import torch

        head_path = ensure_head(model_dir)
        self.torch = torch
        m, _, preprocess = open_clip.create_model_and_transforms(
            clip_model, pretrained=clip_pretrained
        )
        m.eval()
        self.visual: Any = m.visual.to(device)
        del m
        self.preprocess = preprocess
        sd = torch.load(head_path, map_location="cpu", weights_only=True)
        nn = torch.nn
        self.head: Any = nn.Sequential(
            nn.Linear(768, 1024),
            nn.Dropout(0.2),
            nn.Linear(1024, 128),
            nn.Dropout(0.2),
            nn.Linear(128, 64),
            nn.Dropout(0.1),
            nn.Linear(64, 16),
            nn.Linear(16, 1),
        )
        self.head.load_state_dict({k.removeprefix("layers."): v for k, v in sd.items()})
        self.head.eval().to(device)
        self.device = device
        self.name = f"laion-aesthetic-v2/{clip_model}-{clip_pretrained}"

    def score(self, paths: Sequence[Path]) -> np.ndarray:
        from PIL import Image

        if not paths:
            return np.zeros(0, np.float32)
        imgs = []
        for p in paths:
            with Image.open(p) as im:
                imgs.append(self.preprocess(im.convert("RGB")))
        x = self.torch.stack(imgs).to(self.device)
        with self.torch.inference_mode():
            e = self.visual(x).float()
            e = e / e.norm(dim=-1, keepdim=True).clamp_min(1e-12)
            s = self.head(e).squeeze(-1).cpu().numpy()
        return np.asarray(s, dtype=np.float32)

    def close(self) -> None:
        from amm.ml.device import free_device_memory

        self.visual = None
        self.head = None
        free_device_memory()


class HeuristicAesthetic:
    """Sharp, well-exposed, contrasty, colourful frames score higher. 1-10, approximate."""

    name = "heuristic_v1"
    device = "cpu"

    def _one(self, path: Path) -> float:
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            return float("nan")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        from amm.ml.visual import colourfulness, tone

        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        sharp = min(1.0, math.log10(1.0 + float(cv2.Laplacian(g, cv2.CV_32F).var())) / 3.5)
        t = tone(rgb, 0.12, 0.9)
        expo = 1.0 - min(1.0, abs(t.luma - 0.42) / 0.42)
        contrast = min(1.0, t.range_ / 0.7)
        colour = min(1.0, colourfulness(rgb) / 0.6)
        s = 0.35 * sharp + 0.25 * expo + 0.2 * contrast + 0.2 * colour
        return 3.0 + 4.0 * s

    def score(self, paths: Sequence[Path]) -> np.ndarray:
        return np.asarray([self._one(p) for p in paths], dtype=np.float32)

    def close(self) -> None:
        pass


def load_aesthetic(
    backend: str, model_dir: Path, clip_model: str, clip_pretrained: str, device: str
) -> AestheticScorer:
    if backend == "heuristic":
        return HeuristicAesthetic()
    return LaionAesthetic(model_dir, clip_model, clip_pretrained, device)
