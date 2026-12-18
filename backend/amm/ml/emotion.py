"""Emotion models (P11): faces (HSEmotion), voices (emotion2vec+), text (GoEmotions) and prosody.

* **Faces:** HSEmotion `enet_b2_8` (EfficientNet-B2, AffectNet 8 classes, 260² input) for the
  class probabilities and `enet_b0_8_va_mtl` (EfficientNet-B0 multi-task, 224²) for valence and
  arousal, both as ONNX (Savchenko's releases, pinned by commit + sha256) on ONNX Runtime with
  the CoreML provider. Input = the face box crop, RGB, ImageNet-normalised (the authors' recipe).
* **Voices:** emotion2vec+ large (`emotion2vec/emotion2vec_plus_large`, 9 classes) through FunASR
  on 16 kHz mono clips of the dialogue stem.
* **Text:** GoEmotions (28 labels, multi-label sigmoid) as Hugging Face sequence classifiers: an
  English RoBERTa for `text_en` and a multilingual BERT for the original line.
* **Prosody:** Praat via parselmouth: pitch, intensity, voiced share, pauses, jitter, shimmer, HNR.

Every model downloads once into `$AMM_MODEL_DIR` and raises `EmotionModelUnavailable` when it
cannot load (the stages decide whether that is fatal).
"""

from __future__ import annotations

import hashlib
import logging
import math
import urllib.request
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------------------------
# faces (HSEmotion)
# --------------------------------------------------------------------------------------------
HSE_COMMIT = "c018fcf96c79c3bd9184f1c9438fe2095c9f1943"
HSE_URL = (
    "https://github.com/av-savchenko/face-emotion-recognition/raw/"
    f"{HSE_COMMIT}/models/affectnet_emotions/onnx/{{name}}.onnx"
)
HSE_MODELS: dict[str, tuple[str, int]] = {  # name -> (sha256, input size)
    "enet_b2_8": ("180a9d4845b59393de4511598a0d1d34b705034691ea32959ce5009db7cf52b7", 260),
    "enet_b0_8_va_mtl": ("c43e056ad388d4a8dc911832b8291435b2af537f967e5870ebd731574ec7e812", 224),
}
# AffectNet-8 class order of both models
FACE_LABELS = ("anger", "contempt", "disgust", "fear", "happiness", "neutral", "sadness",
               "surprise")  # fmt: skip
_MEAN = np.asarray([0.485, 0.456, 0.406], np.float32)
_STD = np.asarray([0.229, 0.224, 0.225], np.float32)


class EmotionModelUnavailable(RuntimeError):
    """An emotion model cannot be loaded (no weights and no network, a bad file, a missing
    package)."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_hse_weights(model_dir: Path, name: str, *, download: bool = True) -> Path:
    sha, _ = HSE_MODELS[name]
    path = model_dir / "hsemotion" / f"{name}.onnx"
    if path.is_file() and _sha256(path) == sha:
        return path
    if not download:
        raise EmotionModelUnavailable(f"HSEmotion weights are not in {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(HSE_URL.format(name=name), timeout=120) as r, \
                open(tmp, "wb") as fh:  # fmt: skip
            fh.write(r.read())
    except Exception as exc:  # network, disk
        tmp.unlink(missing_ok=True)
        raise EmotionModelUnavailable(
            f"HSEmotion {name} could not be downloaded ({type(exc).__name__}: {exc})"
        ) from exc
    if _sha256(tmp) != sha:
        tmp.unlink(missing_ok=True)
        raise EmotionModelUnavailable(f"HSEmotion {name} failed the checksum")
    tmp.replace(path)
    return path


def face_box_crop(rgb: np.ndarray, box_px: Sequence[float], scale: float = 1.0) -> np.ndarray:
    """The face box (scaled about its centre), clipped to the frame. HSEmotion was trained on
    tight detector boxes resized to a square, so the crop keeps the box's aspect."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = (float(v) for v in box_px[:4])
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    bw, bh = (x1 - x0) * scale, (y1 - y0) * scale
    a0, b0 = max(0, round(cx - bw / 2)), max(0, round(cy - bh / 2))
    a1, b1 = min(w, round(cx + bw / 2)), min(h, round(cy + bh / 2))
    if a1 - a0 < 2 or b1 - b0 < 2:
        return np.zeros((2, 2, 3), np.uint8)
    return rgb[b0:b1, a0:a1]


def _prep(crops: Sequence[np.ndarray], size: int) -> np.ndarray:
    out = np.empty((len(crops), 3, size, size), np.float32)
    for i, c in enumerate(crops):
        x = cv2.resize(c, (size, size), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        out[i] = ((x - _MEAN) / _STD).transpose(2, 0, 1)
    return out


def softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    z = x - x.max(axis=axis, keepdims=True)
    e = np.exp(z)
    out: np.ndarray = e / e.sum(axis=axis, keepdims=True)
    return out


class FaceEmotionModel:
    """HSEmotion: `predict(crops)` → (probs [n, 8] in FACE_LABELS order, valence/arousal [n, 2]
    in -1..1)."""

    name = "hsemotion/enet_b2_8+enet_b0_8_va_mtl"

    def __init__(self, model_dir: Path, device: str = "auto", batch: int = 32) -> None:
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - a base dependency
            raise EmotionModelUnavailable("onnxruntime is not installed") from exc
        cls_path = ensure_hse_weights(model_dir, "enet_b2_8")
        va_path = ensure_hse_weights(model_dir, "enet_b0_8_va_mtl")
        avail = ort.get_available_providers()
        providers = ["CPUExecutionProvider"]
        if device in ("auto", "coreml") and "CoreMLExecutionProvider" in avail:
            providers = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        try:
            self._cls = ort.InferenceSession(str(cls_path), opts, providers=providers)
            self._va = ort.InferenceSession(str(va_path), opts, providers=providers)
        except Exception as exc:
            raise EmotionModelUnavailable(f"HSEmotion failed to load: {exc}") from exc
        self.device = "coreml" if providers[0].startswith("CoreML") else "cpu"
        self.batch = batch

    def predict(self, crops: Sequence[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        n = len(crops)
        probs = np.zeros((n, len(FACE_LABELS)), np.float32)
        va = np.zeros((n, 2), np.float32)
        for k in range(0, n, self.batch):
            part = crops[k : k + self.batch]
            x2 = _prep(part, HSE_MODELS["enet_b2_8"][1])
            x0 = _prep(part, HSE_MODELS["enet_b0_8_va_mtl"][1])
            logits = self._cls.run(None, {"input": x2})[0]
            out = self._va.run(None, {"input": x0})[0]
            probs[k : k + len(part)] = softmax(logits)
            va[k : k + len(part)] = np.clip(out[:, -2:], -1.0, 1.0)
        return probs, va

    def close(self) -> None:
        self._cls = self._va = None


# --------------------------------------------------------------------------------------------
# voices (emotion2vec+)
# --------------------------------------------------------------------------------------------
E2V_LABELS = ("angry", "disgusted", "fearful", "happy", "neutral", "other", "sad", "surprised",
              "unk")  # fmt: skip


@contextmanager
def _quiet_logs(level: int = logging.WARNING) -> Any:
    """FunASR logs every parameter it loads at INFO on the root logger."""
    root = logging.getLogger()
    old = root.level
    root.setLevel(max(old, level))
    try:
        yield
    finally:
        root.setLevel(old)


def _label_id(raw: str) -> str:
    """'生气/angry' → 'angry', '<unk>' → 'unk'."""
    s = raw.split("/")[-1].strip().strip("<>").lower()
    return s or "unk"


class SpeechEmotionModel:
    """emotion2vec+ via FunASR: `predict(clips)` → probs [n, 9] in E2V_LABELS order."""

    def __init__(self, model_dir: Path, repo: str, device: str = "cpu") -> None:
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:  # pragma: no cover
            raise EmotionModelUnavailable("huggingface_hub is not installed") from exc
        try:
            with _quiet_logs():
                from funasr import AutoModel
        except ImportError as exc:
            raise EmotionModelUnavailable("funasr is not installed (uv sync)") from exc
        try:
            path = snapshot_download(
                repo, cache_dir=str(model_dir / "hf"),
                allow_patterns=["config.yaml", "configuration.json", "model.pt", "tokens.txt"],
            )  # fmt: skip
        except Exception as exc:
            raise EmotionModelUnavailable(f"{repo} could not be downloaded: {exc}") from exc
        try:
            with _quiet_logs():
                self._m = AutoModel(model=path, device=device, disable_update=True,
                                    disable_pbar=True, disable_log=True)  # fmt: skip
        except Exception as exc:
            raise EmotionModelUnavailable(f"{repo} failed to load: {exc}") from exc
        self.name = repo
        self.device = device

    def predict(self, clips: Sequence[np.ndarray]) -> np.ndarray:
        out = np.zeros((len(clips), len(E2V_LABELS)), np.float32)
        for i, c in enumerate(clips):
            if len(c) < 1600:  # < 0.1 s: nothing to hear
                out[i, E2V_LABELS.index("neutral")] = 1.0
                continue
            with _quiet_logs():
                r = self._m.generate([np.asarray(c, np.float32)], granularity="utterance",
                                     extract_embedding=False, disable_pbar=True)[0]  # fmt: skip
            for lab, sc in zip(r["labels"], r["scores"], strict=True):
                lid = _label_id(lab)
                if lid in E2V_LABELS:
                    out[i, E2V_LABELS.index(lid)] = float(sc)
            s = out[i].sum()
            if s > 0:
                out[i] /= s
        return out

    def close(self) -> None:
        self._m = None


# --------------------------------------------------------------------------------------------
# text (GoEmotions)
# --------------------------------------------------------------------------------------------
class TextEmotionModel:
    """A GoEmotions-style multi-label classifier: `predict(texts)` → (labels, sigmoid [n, k])."""

    def __init__(self, model_dir: Path, repo: str, device: str = "cpu", batch: int = 32,
                 max_tokens: int = 128) -> None:  # fmt: skip
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
        except ImportError as exc:  # pragma: no cover
            raise EmotionModelUnavailable("transformers is not installed") from exc
        cache = str(model_dir / "hf")
        try:
            self._tok: Any = AutoTokenizer.from_pretrained(repo, cache_dir=cache)
            self._m = AutoModelForSequenceClassification.from_pretrained(repo, cache_dir=cache)
        except Exception as exc:
            raise EmotionModelUnavailable(f"{repo} failed to load: {exc}") from exc
        self._m.eval().to(device)
        self._torch = torch
        cfg = self._m.config
        self.labels = tuple(str(cfg.id2label[i]).lower() for i in range(cfg.num_labels))
        self.name, self.device, self.batch, self.max_tokens = repo, device, batch, max_tokens

    def predict(self, texts: Sequence[str]) -> np.ndarray:
        torch = self._torch
        out = np.zeros((len(texts), len(self.labels)), np.float32)
        for k in range(0, len(texts), self.batch):
            part = [t or "" for t in texts[k : k + self.batch]]
            enc = self._tok(part, padding=True, truncation=True, max_length=self.max_tokens,
                            return_tensors="pt").to(self.device)  # fmt: skip
            with torch.inference_mode():
                logits = self._m(**enc).logits.float()
            out[k : k + len(part)] = torch.sigmoid(logits).cpu().numpy()
        return out

    def close(self) -> None:
        self._m = None
        self._tok = None


# --------------------------------------------------------------------------------------------
# prosody (parselmouth / Praat)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ProsodyParams:
    pitch_floor_hz: float = 75.0
    pitch_ceiling_hz: float = 500.0
    pause_db: float = 25.0  # a 10 ms frame this far below the line's p95 intensity is a pause
    min_pause_s: float = 0.2


def _semitones(hz: np.ndarray, ref: float = 100.0) -> np.ndarray:
    out: np.ndarray = 12.0 * np.log2(np.maximum(hz, 1e-6) / ref)
    return out


def prosody(
    wave: np.ndarray, sr: int, n_words: int, p: ProsodyParams = ProsodyParams()
) -> dict[str, Any]:
    """Per-line prosody. Pitch in Hz and semitones (re 100 Hz), range = p90 - p10 semitones;
    energy = intensity dB (mean, p90 - p10); voiced share; pauses inside the line; speech rate in
    words per second of the line; jitter (local), shimmer (local) and HNR where Praat can measure
    them. None where a measure is undefined (e.g. no voiced frames)."""
    import parselmouth
    from parselmouth.praat import call

    dur = len(wave) / sr
    out: dict[str, Any] = {"duration_s": round(dur, 3)}
    if dur < 0.15 or not np.isfinite(wave).all() or float(np.abs(wave).max(initial=0)) < 1e-5:
        return {**out, "voiced": False}
    snd = parselmouth.Sound(np.asarray(wave, np.float64), sampling_frequency=sr)
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=p.pitch_floor_hz,
                         pitch_ceiling=p.pitch_ceiling_hz)  # fmt: skip
    f0 = pitch.selected_array["frequency"]
    voiced = f0[f0 > 0]
    out["voiced_share"] = round(float(len(voiced) / max(1, len(f0))), 3)
    if len(voiced) >= 5:
        st = _semitones(voiced)
        out.update(
            pitch_mean_hz=round(float(np.mean(voiced)), 1),
            pitch_median_st=round(float(np.median(st)), 2),
            pitch_range_st=round(float(np.percentile(st, 90) - np.percentile(st, 10)), 2),
            pitch_sd_st=round(float(np.std(st)), 2),
        )
    inten = snd.to_intensity(minimum_pitch=p.pitch_floor_hz, time_step=0.01)
    db = inten.values[0]
    db = db[np.isfinite(db)]
    if len(db):
        p95 = float(np.percentile(db, 95))
        out.update(
            energy_db=round(float(np.mean(db)), 2),
            energy_range_db=round(float(np.percentile(db, 90) - np.percentile(db, 10)), 2),
        )
        quiet = db < p95 - p.pause_db
        pauses, run = [], 0
        for q in quiet:
            if q:
                run += 1
            else:
                if run * 0.01 >= p.min_pause_s:
                    pauses.append(run * 0.01)
                run = 0
        # trailing/leading quiet is the line's padding, not a pause
        out.update(pauses=len(pauses), pause_s=round(float(sum(pauses)), 2))
    out["rate_wps"] = round(n_words / dur, 2) if n_words else None
    if len(voiced) >= 10:
        try:
            pp = call(snd, "To PointProcess (periodic, cc)", p.pitch_floor_hz, p.pitch_ceiling_hz)
            jit = call(pp, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3)
            shim = call([snd, pp], "Get shimmer (local)", 0, 0, 0.0001, 0.02, 1.3, 1.6)
            harm = snd.to_harmonicity_cc(time_step=0.01, minimum_pitch=p.pitch_floor_hz)
            hv = harm.values[harm.values != -200]
            out.update(
                jitter=_finite(jit, 4),
                shimmer=_finite(shim, 4),
                hnr_db=_finite(float(np.mean(hv)) if len(hv) else float("nan"), 2),
            )
        except Exception:  # Praat refuses some signals (too few periods): leave them out
            pass
    out["voiced"] = len(voiced) >= 5
    return out


def _finite(x: float, nd: int) -> float | None:
    return round(float(x), nd) if x is not None and math.isfinite(float(x)) else None
