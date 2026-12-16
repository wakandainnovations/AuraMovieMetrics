"""Face detection + recognition: InsightFace `buffalo_l` through ONNX Runtime.

* **Detector:** SCRFD-10GF (`det_10g.onnx`, the RetinaFace-style detector of buffalo_l): boxes,
  5 landmarks (eyes, nose, mouth corners) and a score per face. One frame per call (the model's
  input is fixed at batch 1), letterboxed to `det_size`.
* **Recognition:** ArcFace R50 (`w600k_r50.onnx`, WebFace600K) on 112x112 crops aligned by the 5
  landmarks: a 512-d embedding. Batched.
* **Providers:** CoreML (Apple Neural Engine / GPU) first, then the CPU. Measured on the M3 Pro:
  detection 88 fps at 640², recognition ~570 faces/s with CoreML, against 13 fps / 25 faces/s on
  the CPU.

The weights (≈ 330 MB zip) are downloaded once by InsightFace into `$AMM_MODEL_DIR/insightface`.
**Licence:** InsightFace's pretrained models are for non-commercial research use only. Fine for
this internal analysis tool; a commercial deployment needs other weights (see PROGRESS).

Also here: per-face quality (size, blur, pose from the 5 landmarks, detector score), which the
tracker, clustering and thumbnails use. All thresholds come from the stage config.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

MODEL_PACK = "buffalo_l"
DET_FILE = "det_10g.onnx"
REC_FILE = "w600k_r50.onnx"
EMB_DIM = 512


class FaceModelError(RuntimeError):
    """The face models could not be loaded (no weights and no network, broken install…)."""


@dataclass(frozen=True)
class QualityParams:
    """Ramps that map raw measurements to 0-1 factors (see `face_quality`)."""

    size_lo_px: float = 24.0  # face height in source pixels: 0 at this…
    size_hi_px: float = 96.0  # …1 at this
    blur_lo: float = 15.0  # Laplacian variance of the aligned 112 px crop: 0 here…
    blur_hi: float = 120.0  # …1 here
    yaw_max_deg: float = 75.0  # pose factor 1 - |yaw| / this (profiles embed poorly)
    pitch_max_deg: float = 60.0


@dataclass
class Face:
    box: np.ndarray  # x0, y0, x1, y1 in source pixels
    kps: np.ndarray  # [5, 2] source pixels
    score: float


def model_root(model_dir: Path) -> Path:
    return model_dir / "insightface"


def weights_present(model_dir: Path) -> bool:
    d = model_root(model_dir) / "models" / MODEL_PACK
    return (d / DET_FILE).is_file() and (d / REC_FILE).is_file()


def _providers(device: str) -> list[str]:
    import onnxruntime as ort

    ort.set_default_logger_severity(3)  # CoreML logs a shape warning on every batched call
    avail = set(ort.get_available_providers())
    if device != "cpu" and "CoreMLExecutionProvider" in avail:
        return ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


def _ensure_weights(model_dir: Path) -> Path:
    """The buffalo_l directory, downloading the pack on first use."""
    root = model_root(model_dir)
    d = root / "models" / MODEL_PACK
    if (d / DET_FILE).is_file() and (d / REC_FILE).is_file():
        return d
    try:
        from insightface.utils.storage import ensure_available

        ensure_available("models", MODEL_PACK, root=str(root))
    except Exception as exc:  # network, disk…
        raise FaceModelError(
            f"InsightFace {MODEL_PACK} weights are not in {d} and could not be downloaded "
            f"({type(exc).__name__}: {exc}). Connect once to fetch them (≈ 330 MB)."
        ) from exc
    if not (d / DET_FILE).is_file():
        raise FaceModelError(f"{MODEL_PACK} downloaded but {DET_FILE} is missing in {d}")
    return d


class FaceEngine:
    """SCRFD detection + ArcFace embeddings. Images are RGB uint8 arrays."""

    name = f"insightface_{MODEL_PACK}"
    dim = EMB_DIM

    def __init__(
        self,
        model_dir: Path,
        *,
        device: str = "auto",
        det_size: tuple[int, int] = (640, 640),
        det_thresh: float = 0.5,
    ) -> None:
        try:
            from insightface.model_zoo import model_zoo
        except ImportError as exc:  # pragma: no cover - dependency of the project
            raise FaceModelError(f"insightface is not installed ({exc})") from exc
        d = _ensure_weights(model_dir)
        providers = _providers(device)
        try:
            self._det: Any = model_zoo.get_model(str(d / DET_FILE), providers=providers)
            self._det.prepare(0, input_size=det_size, det_thresh=det_thresh)
            self._rec: Any = model_zoo.get_model(str(d / REC_FILE), providers=providers)
            self._rec.prepare(0)
        except Exception as exc:
            raise FaceModelError(f"could not load {MODEL_PACK}: {exc}") from exc
        self.det_size = det_size
        self.det_thresh = det_thresh
        self.providers = list(self._det.session.get_providers())
        self.device = "coreml" if self.providers[0].startswith("CoreML") else "cpu"

    # -- detection ----------------------------------------------------------------------------
    def detect(self, rgb: np.ndarray, *, min_score: float | None = None) -> list[Face]:
        bgr = np.ascontiguousarray(rgb[..., ::-1])
        boxes, kpss = self._det.detect(bgr, input_size=self.det_size, det_thresh=min_score)
        out: list[Face] = []
        for i in range(boxes.shape[0]):
            kps = kpss[i] if kpss is not None else _kps_from_box(boxes[i, :4])
            out.append(Face(boxes[i, :4].astype(np.float32), kps.astype(np.float32),
                            float(boxes[i, 4])))  # fmt: skip
        return out

    # -- recognition --------------------------------------------------------------------------
    def embed_aligned(self, crops_rgb: list[np.ndarray], batch: int = 64) -> np.ndarray:
        """L2-normalised embeddings [n, 512] of aligned 112x112 RGB crops."""
        if not crops_rgb:
            return np.zeros((0, self.dim), np.float32)
        parts = []
        for i in range(0, len(crops_rgb), batch):
            bgr = [np.ascontiguousarray(c[..., ::-1]) for c in crops_rgb[i : i + batch]]
            parts.append(np.asarray(self._rec.get_feat(bgr), dtype=np.float32))
        return l2n(np.concatenate(parts))

    def close(self) -> None:
        self._det = None
        self._rec = None


def load_engine(
    model_dir: Path,
    *,
    device: str = "auto",
    det_size: tuple[int, int] = (640, 640),
    det_thresh: float = 0.5,
) -> FaceEngine:
    return FaceEngine(model_dir, device=device, det_size=det_size, det_thresh=det_thresh)


# --------------------------------------------------------------------------------------------
# Geometry + quality
# --------------------------------------------------------------------------------------------
def l2n(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    if x.ndim == 1:
        return np.asarray(x / max(float(np.linalg.norm(x)), 1e-12), dtype=np.float32)
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return np.asarray(x / np.maximum(n, 1e-12), dtype=np.float32)


def _kps_from_box(box: np.ndarray) -> np.ndarray:
    """Rough landmarks for a box (a detector without landmarks): frontal-face proportions."""
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    w, h = x1 - x0, y1 - y0
    rel = np.array([[0.34, 0.42], [0.66, 0.42], [0.5, 0.6], [0.38, 0.78], [0.62, 0.78]])
    return np.stack([x0 + rel[:, 0] * w, y0 + rel[:, 1] * h], axis=1).astype(np.float32)


def align(rgb: np.ndarray, kps: np.ndarray, size: int = 112) -> np.ndarray:
    """ArcFace alignment: similarity transform of the 5 landmarks onto the canonical template."""
    import warnings

    from insightface.utils import face_align

    with warnings.catch_warnings():  # scikit-image deprecates the estimate() InsightFace calls
        warnings.simplefilter("ignore", FutureWarning)
        out: np.ndarray = face_align.norm_crop(rgb, landmark=np.asarray(kps, np.float32),
                                               image_size=size)  # fmt: skip
    return out


def head_pose(kps: np.ndarray) -> tuple[float, float, float]:
    """(yaw, pitch, roll) in degrees, *approximated* from the 5 landmarks (no 3-D model).

    Roll is the eye line's angle. After de-rolling, yaw comes from the nose's offset from the
    eyes-mouth midline (in half inter-ocular distances, through asin), and pitch from where the
    nose sits between the eye line and the mouth line (≈ 0.55 when frontal). Good enough to rank
    faces for embedding quality, not a measurement."""
    k = np.asarray(kps, dtype=np.float64).reshape(5, 2)
    le, re, nose, lm, rm = k
    dx, dy = re - le
    roll = math.degrees(math.atan2(dy, dx))
    c, s = math.cos(-math.radians(roll)), math.sin(-math.radians(roll))
    rot = np.array([[c, -s], [s, c]])
    p = (k - k.mean(axis=0)) @ rot.T
    le, re, nose, lm, rm = p
    eye_mid, mouth_mid = (le + re) / 2, (lm + rm) / 2
    half_iod = max(abs(re[0] - le[0]) / 2, 1e-6)
    mid_x = (eye_mid[0] + mouth_mid[0]) / 2
    yaw = math.degrees(math.asin(max(-1.0, min(1.0, (nose[0] - mid_x) / half_iod))))
    span = mouth_mid[1] - eye_mid[1]
    ratio = (nose[1] - eye_mid[1]) / span if abs(span) > 1e-6 else 0.55
    pitch = max(-90.0, min(90.0, (ratio - 0.55) * 150.0))
    return yaw, pitch, roll


def blur_score(aligned_rgb: np.ndarray) -> float:
    gray = cv2.cvtColor(aligned_rgb, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


def ramp(x: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 1.0 if x >= hi else 0.0
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


def face_quality(
    score: float, height_px: float, blur: float, yaw: float, pitch: float, q: QualityParams
) -> float:
    """0-1: how useful this face is for identity (embedding, thumbnail). A product of factors so
    any one bad property (tiny, blurred, in profile, doubtful detection) pulls it down."""
    size_f = ramp(height_px, q.size_lo_px, q.size_hi_px)
    blur_f = ramp(blur, q.blur_lo, q.blur_hi)
    pose_f = max(0.0, 1.0 - abs(yaw) / q.yaw_max_deg) * max(0.0, 1.0 - abs(pitch) / q.pitch_max_deg)
    det_f = math.sqrt(max(0.0, min(1.0, score)))
    return float(det_f * (0.15 + 0.85 * size_f) * (0.2 + 0.8 * blur_f) * (0.1 + 0.9 * pose_f))


def square_crop(rgb: np.ndarray, box: np.ndarray, scale: float, out_px: int) -> np.ndarray:
    """A square crop centred on the box, `scale`x its larger side, padded (dark) at frame
    edges."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    side = max(x1 - x0, y1 - y0) * scale
    ax0, ay0 = round(cx - side / 2), round(cy - side / 2)
    s = max(2, round(side))
    pad = max(0, -ax0, -ay0, ax0 + s - w, ay0 + s - h)
    # a flat dark border: replicating edge pixels smears streaks across faces at the frame edge
    src = (cv2.copyMakeBorder(rgb, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(16, 16, 20))
           if pad else rgb)  # fmt: skip
    crop = src[ay0 + pad : ay0 + pad + s, ax0 + pad : ax0 + pad + s]
    return cv2.resize(crop, (out_px, out_px), interpolation=cv2.INTER_AREA)
