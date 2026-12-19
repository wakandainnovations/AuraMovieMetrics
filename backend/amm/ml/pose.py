"""Multi-person 2-D pose: **RTMO-s** (OpenMMLab, Apache-2.0), one-stage (no separate person
detector), COCO-17 keypoints, exported end-to-end to ONNX with NMS inside the graph (the
`onnx_sdk` release zip). Run with ONNX Runtime (CPU by default; CoreML splits the graph into 10
partitions for a 1.4x gain, selectable).

Input as in the SDK's pipeline.json: BGR uint8 → `BottomupResize` to 640² (aspect kept, padded
with 114 at the bottom/right), no normalisation, NCHW float32. Outputs `dets` [1, N, 5]
(x0, y0, x1, y1, score) and `keypoints` [1, N, 17, 3] (x, y, score) in input pixels; dividing by
the resize ratio maps them back.

The zip is downloaded once into `<model_dir>/rtmo/` and checked by sha256.
"""

from __future__ import annotations

import hashlib
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ZIP_URL = (
    "https://download.openmmlab.com/mmpose/v1/projects/rtmo/onnx_sdk/"
    "rtmo-s_8xb32-600e_body7-640x640-dac2bf74_20231211.zip"
)
ZIP_SHA256 = "3da7ad88b209f9da8be87ba5c325610639af04de3b5c8a96649b98cd9e2848a2"
INPUT = 640

# COCO-17
KEYPOINTS = (
    "nose",
    "l_eye",
    "r_eye",
    "l_ear",
    "r_ear",
    "l_shoulder",
    "r_shoulder",
    "l_elbow",
    "r_elbow",
    "l_wrist",
    "r_wrist",
    "l_hip",
    "r_hip",
    "l_knee",
    "r_knee",
    "l_ankle",
    "r_ankle",
)
# limbs as (joint, parent, child): the angle at `joint` between the two bones
ANGLES = (
    (7, 5, 9),
    (8, 6, 10),
    (5, 7, 11),
    (6, 8, 12),
    (13, 11, 15),
    (14, 12, 16),
    (11, 5, 13),
    (12, 6, 14),
)
EXTREMITIES = (9, 10, 15, 16)  # wrists, ankles


class PoseUnavailable(RuntimeError):
    pass


@dataclass
class Person:
    box: np.ndarray  # x0, y0, x1, y1 as fractions of the frame
    score: float
    kps: np.ndarray  # [17, 3]: x, y (fractions of the frame), confidence


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_model(model_dir: Path, *, download: bool = True) -> Path:
    d = model_dir / "rtmo"
    onnx = d / "rtmo-s" / "end2end.onnx"
    zpath = d / "rtmo-s.zip"
    if onnx.is_file() and zpath.is_file():
        return onnx
    if not (zpath.is_file() and _sha256(zpath) == ZIP_SHA256):
        if not download:
            raise PoseUnavailable(f"RTMO weights are not in {d}")
        d.mkdir(parents=True, exist_ok=True)
        tmp = zpath.with_suffix(".part")
        try:
            with urllib.request.urlopen(ZIP_URL, timeout=120) as r, open(tmp, "wb") as fh:
                while chunk := r.read(1 << 20):
                    fh.write(chunk)
        except Exception as exc:  # network, disk
            tmp.unlink(missing_ok=True)
            raise PoseUnavailable(f"could not download RTMO ({exc}); connect once (36 MB)") from exc
        if _sha256(tmp) != ZIP_SHA256:
            tmp.unlink(missing_ok=True)
            raise PoseUnavailable("RTMO zip failed the checksum")
        tmp.replace(zpath)
    with zipfile.ZipFile(zpath) as z:
        z.extract("end2end.onnx", d / "rtmo-s")
    return onnx


class RTMO:
    def __init__(self, model_dir: Path, device: str = "cpu", min_score: float = 0.3) -> None:
        import onnxruntime as ort

        path = ensure_model(model_dir)
        providers = (
            ["CoreMLExecutionProvider", "CPUExecutionProvider"]
            if device == "coreml"
            else ["CPUExecutionProvider"]
        )
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.sess: Any = ort.InferenceSession(str(path), sess_options=opts, providers=providers)
        self.input = self.sess.get_inputs()[0].name
        self.min_score = min_score
        self.device = "coreml" if device == "coreml" else "cpu"
        self.name = "rtmo-s_body7_640"

    def __call__(self, rgb: np.ndarray) -> list[Person]:
        h, w = rgb.shape[:2]
        ratio = min(INPUT / h, INPUT / w)
        nh, nw = round(h * ratio), round(w * ratio)
        canvas = np.full((INPUT, INPUT, 3), 114, np.uint8)
        canvas[:nh, :nw] = cv2.resize(rgb[..., ::-1], (nw, nh), interpolation=cv2.INTER_LINEAR)
        x = canvas.transpose(2, 0, 1)[None].astype(np.float32)
        dets, kps = self.sess.run(None, {self.input: x})
        out: list[Person] = []
        for d, k in zip(dets[0], kps[0], strict=True):
            if float(d[4]) < self.min_score:
                continue
            box = np.array([d[0] / ratio / w, d[1] / ratio / h, d[2] / ratio / w, d[3] / ratio / h])
            kp = np.stack([k[:, 0] / ratio / w, k[:, 1] / ratio / h, k[:, 2]], axis=1)
            out.append(
                Person(np.clip(box, 0, 1).astype(np.float32), float(d[4]), kp.astype(np.float32))
            )
        return out

    def close(self) -> None:
        self.sess = None
