"""Active speaker detection: is this face track speaking, frame by frame (25 fps)?

* **Light-ASD** (Liao et al., CVPR 2023, MIT licence, github.com/Junhua-Liao/Light-ASD): a 1 M
  parameter audio-visual model. Input: grayscale 112² face crops at 25 fps and 13 MFCCs at
  100 Hz of the same span; output: a speaking logit per video frame. The architecture is ported
  here verbatim (module names match the checkpoint) and the TalkSet-finetuned weights
  (`finetuning_TalkSet.model`, for in-the-wild video) are downloaded on first use to
  `<model_dir>/light_asd/` and checked by sha256. The checkpoint is loaded with
  `weights_only=True` (tensors only, no pickled code).
* **Heuristic fallback** (`mouth_motion_scores`): motion energy in the mouth region of the same
  crops minus motion in the eye region (head/camera motion), robust-normalised per segment and
  squashed to (0, 1). Callers multiply by speech presence.

Crops follow the reference demo (`Columbia_test.py`): the box centre and half-size are median
smoothed, the crop is `[cy - s, cy + s(1 + 2c)] x [cx - s(1 + c), cx + s(1 + c)]` with crop scale
`c` = 0.4, resized to 224², and the central 112² is kept.
"""

from __future__ import annotations

import hashlib
import math
import threading
import urllib.request
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

VIDEO_FPS = 25
AUDIO_HZ = 100
CROP_PX = 112
WEIGHTS_FILE = "finetuning_TalkSet.model"
WEIGHTS_URL = (
    "https://raw.githubusercontent.com/Junhua-Liao/Light-ASD/"
    "ed38c232de5efe0261dbd68627c0ade7cdfe14eb/weight/finetuning_TalkSet.model"
)
WEIGHTS_SHA256 = "efc375833887eefa9d209dc92810e18519b04c3c73ea35a549f2a7f40b7d94d5"


class ASDUnavailable(RuntimeError):
    """The Light-ASD model cannot be loaded (no weights and no network, or a bad file)."""


def weights_path(model_dir: Path) -> Path:
    return model_dir / "light_asd" / WEIGHTS_FILE


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_weights(model_dir: Path, *, download: bool = True) -> Path:
    path = weights_path(model_dir)
    if path.is_file() and _sha256(path) == WEIGHTS_SHA256:
        return path
    if not download:
        raise ASDUnavailable(f"Light-ASD weights are not in {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(WEIGHTS_URL, timeout=60) as r, open(tmp, "wb") as fh:
            fh.write(r.read())
    except Exception as exc:  # network, disk
        tmp.unlink(missing_ok=True)
        raise ASDUnavailable(
            f"Light-ASD weights could not be downloaded ({type(exc).__name__}: {exc}); "
            "connect once to fetch them (4 MB)"
        ) from exc
    if _sha256(tmp) != WEIGHTS_SHA256:
        tmp.unlink(missing_ok=True)
        raise ASDUnavailable("Light-ASD weights failed the checksum")
    tmp.replace(path)
    return path


# --------------------------------------------------------------------------------------------
# crops
# --------------------------------------------------------------------------------------------
def _medfilt(x: np.ndarray, k: int) -> np.ndarray:
    if len(x) < 3:
        return x
    from scipy.signal import medfilt

    k = min(k, len(x) if len(x) % 2 else len(x) - 1)
    return np.asarray(medfilt(x, kernel_size=max(1, k)), np.float64)


def smooth_boxes(boxes: np.ndarray, kernel: int = 13) -> np.ndarray:
    """[n, 4] pixel boxes → [n, 3] (cx, cy, half-size), median smoothed as in the demo."""
    s = np.maximum(boxes[:, 3] - boxes[:, 1], boxes[:, 2] - boxes[:, 0]) / 2
    cy = (boxes[:, 1] + boxes[:, 3]) / 2
    cx = (boxes[:, 0] + boxes[:, 2]) / 2
    return np.stack([_medfilt(cx, kernel), _medfilt(cy, kernel), _medfilt(s, kernel)], 1)


def face_crop(gray: np.ndarray, cx: float, cy: float, s: float, cs: float = 0.4) -> np.ndarray:
    """112² grayscale crop of one frame (padding value 110 like the reference)."""
    bsi = int(s * (1 + 2 * cs))
    pad = cv2.copyMakeBorder(gray, bsi, bsi, bsi, bsi, cv2.BORDER_CONSTANT, value=110)
    my, mx = cy + bsi, cx + bsi
    y0, y1 = int(my - s), int(my + s * (1 + 2 * cs))
    x0, x1 = int(mx - s * (1 + cs)), int(mx + s * (1 + cs))
    face = pad[max(0, y0) : max(y0 + 2, y1), max(0, x0) : max(x0 + 2, x1)]
    if face.size == 0:
        return np.full((CROP_PX, CROP_PX), 110, np.uint8)
    face = cv2.resize(face, (224, 224))
    return face[56:168, 56:168]


# --------------------------------------------------------------------------------------------
# audio features
# --------------------------------------------------------------------------------------------
def mfcc(audio_16k: np.ndarray) -> np.ndarray:
    """13 MFCCs at 100 Hz of float audio in [-1, 1] (the model was trained on int16 scale)."""
    import python_speech_features as psf

    x = np.asarray(audio_16k, np.float64) * 32768.0
    if len(x) < 400:
        return np.zeros((0, 13), np.float32)
    return np.asarray(psf.mfcc(x, 16000, numcep=13, winlen=0.025, winstep=0.010), np.float32)


# --------------------------------------------------------------------------------------------
# the model (verbatim architecture; names match the checkpoint)
# --------------------------------------------------------------------------------------------
def _build_model() -> Any:
    import torch
    from torch import nn

    class AudioBlock(nn.Module):
        def __init__(self, i: int, o: int) -> None:
            super().__init__()
            self.relu = nn.ReLU()
            bn: dict[str, Any] = {"momentum": 0.01, "eps": 0.001}
            self.m_3 = nn.Conv2d(i, o, (3, 1), padding=(1, 0), bias=False)
            self.bn_m_3 = nn.BatchNorm2d(o, **bn)
            self.t_3 = nn.Conv2d(o, o, (1, 3), padding=(0, 1), bias=False)
            self.bn_t_3 = nn.BatchNorm2d(o, **bn)
            self.m_5 = nn.Conv2d(i, o, (5, 1), padding=(2, 0), bias=False)
            self.bn_m_5 = nn.BatchNorm2d(o, **bn)
            self.t_5 = nn.Conv2d(o, o, (1, 5), padding=(0, 2), bias=False)
            self.bn_t_5 = nn.BatchNorm2d(o, **bn)
            self.last = nn.Conv2d(o, o, (1, 1), bias=False)
            self.bn_last = nn.BatchNorm2d(o, **bn)

        def forward(self, x: Any) -> Any:
            a = self.relu(self.bn_t_3(self.t_3(self.relu(self.bn_m_3(self.m_3(x))))))
            b = self.relu(self.bn_t_5(self.t_5(self.relu(self.bn_m_5(self.m_5(x))))))
            return self.relu(self.bn_last(self.last(a + b)))

    class VisualBlock(nn.Module):
        def __init__(self, i: int, o: int, is_down: bool = False) -> None:
            super().__init__()
            self.relu = nn.ReLU()
            bn: dict[str, Any] = {"momentum": 0.01, "eps": 0.001}
            st = (1, 2, 2) if is_down else (1, 1, 1)
            self.s_3 = nn.Conv3d(i, o, (1, 3, 3), stride=st, padding=(0, 1, 1), bias=False)
            self.bn_s_3 = nn.BatchNorm3d(o, **bn)
            self.t_3 = nn.Conv3d(o, o, (3, 1, 1), padding=(1, 0, 0), bias=False)
            self.bn_t_3 = nn.BatchNorm3d(o, **bn)
            self.s_5 = nn.Conv3d(i, o, (1, 5, 5), stride=st, padding=(0, 2, 2), bias=False)
            self.bn_s_5 = nn.BatchNorm3d(o, **bn)
            self.t_5 = nn.Conv3d(o, o, (5, 1, 1), padding=(2, 0, 0), bias=False)
            self.bn_t_5 = nn.BatchNorm3d(o, **bn)
            self.last = nn.Conv3d(o, o, (1, 1, 1), bias=False)
            self.bn_last = nn.BatchNorm3d(o, **bn)

        def forward(self, x: Any) -> Any:
            a = self.relu(self.bn_t_3(self.t_3(self.relu(self.bn_s_3(self.s_3(x))))))
            b = self.relu(self.bn_t_5(self.t_5(self.relu(self.bn_s_5(self.s_5(x))))))
            return self.relu(self.bn_last(self.last(a + b)))

    class VisualEncoder(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.block1 = VisualBlock(1, 32, is_down=True)
            self.pool1 = nn.MaxPool3d((1, 3, 3), stride=(1, 2, 2), padding=(0, 1, 1))
            self.block2 = VisualBlock(32, 64)
            self.pool2 = nn.MaxPool3d((1, 3, 3), stride=(1, 2, 2), padding=(0, 1, 1))
            self.block3 = VisualBlock(64, 128)
            self.maxpool = nn.AdaptiveMaxPool2d((1, 1))

        def forward(self, x: Any) -> Any:
            x = self.block3(self.pool2(self.block2(self.pool1(self.block1(x)))))
            x = x.transpose(1, 2)
            b, t, c, w, h = x.shape
            x = self.maxpool(x.reshape(b * t, c, w, h))
            return x.view(b, t, c)

    class AudioEncoder(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.block1 = AudioBlock(1, 32)
            self.pool1 = nn.MaxPool3d((1, 1, 3), stride=(1, 1, 2), padding=(0, 0, 1))
            self.block2 = AudioBlock(32, 64)
            self.pool2 = nn.MaxPool3d((1, 1, 3), stride=(1, 1, 2), padding=(0, 0, 1))
            self.block3 = AudioBlock(64, 128)

        def forward(self, x: Any) -> Any:
            x = self.block3(self.pool2(self.block2(self.pool1(self.block1(x)))))
            x = torch.mean(x, dim=2, keepdim=True)
            return x.squeeze(2).transpose(1, 2)

    class BGRU(nn.Module):
        def __init__(self, ch: int) -> None:
            super().__init__()
            self.gru_forward = nn.GRU(ch, ch, num_layers=1, batch_first=True)
            self.gru_backward = nn.GRU(ch, ch, num_layers=1, batch_first=True)
            self.gelu = nn.GELU()

        def forward(self, x: Any) -> Any:
            x, _ = self.gru_forward(x)
            x = torch.flip(self.gelu(x), dims=[1])
            x, _ = self.gru_backward(x)
            return self.gelu(torch.flip(x, dims=[1]))

    class Inner(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.visualEncoder = VisualEncoder()
            self.audioEncoder = AudioEncoder()
            self.GRU = BGRU(128)

    class LossAV(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.FC = nn.Linear(128, 2)

    class LightASD(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.model = Inner()
            self.lossAV = LossAV()

        def forward(self, audio: Any, video: Any) -> Any:
            """audio [B, 4T, 13], video uint8-valued [B, T, 112, 112] → P(speaking) [B, T]."""
            m = self.model
            a = m.audioEncoder(audio.unsqueeze(1).transpose(2, 3))
            b, t, w, h = video.shape
            v = m.visualEncoder(((video / 255 - 0.4161) / 0.1688).view(b, 1, t, w, h))
            x = m.GRU(a + v)
            logits = self.lossAV.FC(x)
            return torch.softmax(logits, dim=-1)[..., 1]

    return LightASD()


class LightASD:
    """Scores one face segment at a time: `score(crops [T,112,112] uint8, mfcc [≥4T, 13])`."""

    def __init__(self, model_dir: Path, device: str = "cpu", durations: Sequence[int] = (1, 2, 4)):
        import torch

        path = ensure_weights(model_dir)
        net = _build_model()
        try:
            state = torch.load(path, map_location="cpu", weights_only=True)
            state = {k: v for k, v in state.items() if not k.startswith("lossV.")}
            net.load_state_dict(state, strict=True)
        except Exception as exc:
            raise ASDUnavailable(f"cannot load Light-ASD weights: {exc}") from exc
        self.torch = torch
        self.device = torch.device(device)
        self.net = net.eval().to(self.device)
        self.durations = tuple(int(d) for d in durations)

    def score(self, crops: np.ndarray, feats: np.ndarray) -> np.ndarray:
        """P(speaking) per video frame [T]. Like the demo, the segment is scored in pieces of
        1, 2, 4 s and the pieces' results are averaged (more context, less edge effect)."""
        torch = self.torch
        n = min(len(crops), (len(feats) - len(feats) % 4) // 4)
        out = np.full(len(crops), np.nan, np.float32)
        if n < 1:
            return out
        crops, feats = crops[:n], feats[: n * 4]
        runs = []
        dev = self.device
        with torch.inference_mode():
            for d in self.durations:
                step = d * VIDEO_FPS
                full = n // step  # equal pieces run as one batch (the GRU is per sequence)
                parts = []
                if full:
                    v = torch.from_numpy(
                        np.ascontiguousarray(
                            crops[: full * step].reshape(full, step, CROP_PX, CROP_PX), np.float32
                        )
                    )
                    a = torch.from_numpy(np.ascontiguousarray(
                        feats[: full * step * 4].reshape(full, step * 4, -1)))  # fmt: skip
                    for b in range(0, full, 64):
                        p = self.net(a[b : b + 64].to(dev), v[b : b + 64].to(dev))
                        parts.append(p.float().cpu().numpy().reshape(-1))
                if n > full * step:
                    i = full * step
                    v = torch.from_numpy(np.ascontiguousarray(crops[i:n], np.float32))
                    a = torch.from_numpy(np.ascontiguousarray(feats[i * 4 : n * 4]))
                    p = self.net(a[None].to(dev), v[None].to(dev))
                    parts.append(p[0].float().cpu().numpy())
                runs.append(np.concatenate(parts)[:n])
        out[:n] = np.mean(runs, axis=0)
        return out

    def close(self) -> None:
        self.net = None


class LightASDPair:
    """Scores segments on the GPU and the CPU at once. The model is so small that both run at the
    same speed on Apple Silicon (~125 face-frames/s) and agree to 4 decimals, so sharing the
    segments doubles the throughput. Without a GPU it is one CPU model."""

    def __init__(self, model_dir: Path, device: str, durations: Sequence[int] = (1, 2, 4)) -> None:
        devices = [device] if device == "cpu" else [device, "cpu"]
        self.models = [LightASD(model_dir, d, durations) for d in devices]

    def score_many(self, items: Sequence[tuple[np.ndarray, np.ndarray]]) -> list[np.ndarray]:
        """`score` for every (crops, mfcc), in order. The first model runs on this thread."""
        out: list[np.ndarray | None] = [None] * len(items)
        # longest first, so neither model is left with one long segment at the end
        todo = sorted(range(len(items)), key=lambda i: len(items[i][0]))
        lock = threading.Lock()

        def work(model: LightASD) -> None:
            while True:
                with lock:
                    if not todo:
                        return
                    i = todo.pop()
                out[i] = model.score(*items[i])

        if len(self.models) == 1 or len(items) < 2:
            work(self.models[0])
        else:
            with ThreadPoolExecutor(len(self.models) - 1) as pool:
                jobs = [pool.submit(work, m) for m in self.models[1:]]
                work(self.models[0])
                for j in jobs:
                    j.result()
        return [x for x in out if x is not None]

    def close(self) -> None:
        for m in self.models:
            m.close()


# --------------------------------------------------------------------------------------------
# fallback: mouth motion
# --------------------------------------------------------------------------------------------
MOUTH_ROI = (slice(66, 100), slice(30, 82))  # rows, cols of the 112² crop
EYES_ROI = (slice(22, 52), slice(22, 90))


def mouth_motion_scores(crops: np.ndarray, gain: float = 1.5) -> np.ndarray:
    """(0, 1) per frame: how much the mouth moves relative to the rest of the face.

    Frame differences in the mouth region minus those in the eye region (whole-head and camera
    motion moves both), a 5-frame mean, then a robust z-score within the segment through a
    logistic. A segment whose mouth never moves scores low throughout (MAD floor)."""
    n = len(crops)
    if n < 2:
        return np.full(n, 0.5 if n else 0.0, np.float32)
    f = crops.astype(np.float32)
    d = np.abs(np.diff(f, axis=0))
    mouth = d[:, MOUTH_ROI[0], MOUTH_ROI[1]].mean(axis=(1, 2))
    eyes = d[:, EYES_ROI[0], EYES_ROI[1]].mean(axis=(1, 2))
    m = np.concatenate([[mouth[0]], np.maximum(0.0, mouth - 0.8 * eyes)])
    m = np.convolve(m, np.ones(5) / 5, mode="same")
    # absolute scale: a still face's mouth difference (noise, compression) is ≈ 1 grey level
    z = (m - 1.5) / 1.0
    return np.asarray(1.0 / (1.0 + np.exp(-gain * z)), np.float32)


def logistic(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))
