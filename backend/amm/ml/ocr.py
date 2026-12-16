"""OCR backends for credits: Apple Vision (via pyobjc, as `ocrmac` does) and EasyOCR for Indic
scripts that Vision does not read.

`read(rgb)` → lines with text, confidence and a box (x, y, w, h) normalised to the frame, origin
top-left. Backends load lazily; `OcrUnavailable` says why one cannot run (not macOS, package
missing), so the stage can record it and carry on with what it has.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np


class OcrUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class OcrLine:
    text: str
    conf: float
    x: float
    y: float
    w: float
    h: float
    engine: str = "vision"

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def cx(self) -> float:
        return self.x + self.w / 2


class OcrBackend(Protocol):
    name: str

    def read(self, rgb: np.ndarray) -> list[OcrLine]: ...


class VisionOcr:
    """VNRecognizeTextRequest. `languages` must be ones Vision supports (it has no Indic
    scripts on macOS 14). Language correction is off by default: it "fixes" names into words."""

    name = "vision"

    def __init__(
        self,
        languages: list[str] | None = None,
        *,
        accurate: bool = True,
        language_correction: bool = False,
        min_text_height: float = 0.0,
    ) -> None:
        if sys.platform != "darwin":
            raise OcrUnavailable("Apple Vision needs macOS")
        try:
            import objc
            import Vision
            from ocrmac.ocrmac import pil2buf
        except ImportError as exc:  # pragma: no cover - installed on macOS
            raise OcrUnavailable(f"ocrmac / pyobjc not installed: {exc}") from exc
        self._objc, self._vision, self._pil2buf = objc, Vision, pil2buf
        self.languages = languages or ["en-US"]
        self.accurate = accurate
        self.language_correction = language_correction
        self.min_text_height = min_text_height
        req = Vision.VNRecognizeTextRequest.alloc().init()
        supported = set(req.supportedRecognitionLanguagesAndReturnError_(None)[0])
        bad = [x for x in self.languages if x not in supported]
        if bad:
            raise OcrUnavailable(f"Vision does not support {bad}")

    def read(self, rgb: np.ndarray) -> list[OcrLine]:
        from PIL import Image

        V = self._vision
        img = Image.fromarray(np.ascontiguousarray(rgb))
        out: list[OcrLine] = []
        with self._objc.autorelease_pool():
            req = V.VNRecognizeTextRequest.alloc().init()
            req.setRecognitionLevel_(0 if self.accurate else 1)
            req.setUsesLanguageCorrection_(self.language_correction)
            req.setRecognitionLanguages_(self.languages)
            if self.min_text_height > 0:
                req.setMinimumTextHeight_(self.min_text_height)
            handler = V.VNImageRequestHandler.alloc().initWithData_options_(
                self._pil2buf(img), None
            )
            ret = handler.performRequests_error_([req], None)
            ok, err = ret if isinstance(ret, tuple) else (bool(ret), None)
            if not ok or err is not None:
                return []
            for r in req.results() or []:
                cand = r.topCandidates_(1)
                if not cand:
                    continue
                text = str(cand[0].string()).strip()
                if not text:
                    continue
                bb = r.boundingBox()
                x, y = float(bb.origin.x), float(bb.origin.y)
                w, h = float(bb.size.width), float(bb.size.height)
                out.append(
                    OcrLine(text, float(cand[0].confidence()), x, 1.0 - y - h, w, h, self.name)
                )
        return out


class EasyOcrBackend:
    """EasyOCR (optional extra `indic`) for Tamil, Telugu, Kannada, Hindi… cards. One reader per
    language (EasyOCR pairs each Indic model with English only)."""

    name = "easyocr"

    def __init__(self, languages: list[str], *, gpu: bool = False) -> None:
        try:
            import easyocr
        except ImportError as exc:
            raise OcrUnavailable(
                "EasyOCR not installed (uv sync --extra indic) — Indic-script cards are not read"
            ) from exc
        self._readers: list[Any] = [easyocr.Reader([lang, "en"], gpu=gpu) for lang in languages]
        self.languages = languages

    def read(self, rgb: np.ndarray) -> list[OcrLine]:
        h, w = rgb.shape[:2]
        out: list[OcrLine] = []
        for reader in self._readers:
            for box, text, conf in reader.readtext(rgb, paragraph=False):
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                x0, y0 = max(0.0, min(xs) / w), max(0.0, min(ys) / h)
                out.append(
                    OcrLine(
                        str(text).strip(),
                        float(conf),
                        x0,
                        y0,
                        min(1.0, max(xs) / w) - x0,
                        min(1.0, max(ys) / h) - y0,
                        self.name,
                    )
                )
        return [x for x in out if x.text]


# EasyOCR language codes for our Whisper-style language codes
EASYOCR_LANG = {"ta": "ta", "te": "te", "kn": "kn", "hi": "hi", "mr": "mr", "bn": "bn"}


def vision_available() -> bool:
    try:
        VisionOcr()
    except OcrUnavailable:
        return False
    return True
