"""Cheap per-frame measurements (OpenCV + numpy, no models).

Used by the `shots` stage on every analysis sample (default 4 per second):

* luma / saturation / dark fraction: basic exposure and colour stats,
* sharpness: variance of the Laplacian (focus; picks the "sharpest" keyframe),
* text: a classic gradient + morphology text-line detector. It finds the bright, high-contrast,
  horizontally elongated blobs that credits and title cards are made of. `density` is the fraction
  of the frame covered by text-line boxes,
* scroll: phase correlation between consecutive samples, which gives the vertical shift of rolling
  credits.

Every threshold comes from the stage config (`profiles.yaml`), never from here.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class TextParams:
    work_width: int = 640
    min_h_frac: float = 0.012
    max_h_frac: float = 0.12
    min_aspect: float = 1.6
    min_fill: float = 0.35


@dataclass
class FrameFeatures:
    luma: float  # mean, 0-1
    luma_std: float
    saturation: float  # mean HSV saturation, 0-1
    sharpness: float  # Laplacian variance on a 320-px-wide grey image
    dark_frac: float  # fraction of pixels darker than dark_luma
    text_density: float  # text-line box area / frame area
    text_lines: int
    scroll_dy: float = 0.0  # vertical shift from the previous sample, frame heights (+ = up)
    scroll_dx: float = 0.0
    scroll_response: float = 0.0  # phase-correlation peak (0-1); low = unreliable shift


def resize_w(img: np.ndarray, width: int) -> np.ndarray:
    h, w = img.shape[:2]
    if w <= width:
        return img
    return cv2.resize(img, (width, max(2, round(h * width / w))), interpolation=cv2.INTER_AREA)


def to_gray(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def basic_stats(rgb: np.ndarray, dark_luma: float) -> tuple[float, float, float, float, float]:
    """(luma, luma_std, saturation, sharpness, dark_frac) on a ≤320-px-wide copy."""
    small = resize_w(rgb, 320)
    gray = to_gray(small)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    luma = float(gray.mean()) / 255.0
    luma_std = float(gray.std()) / 255.0
    sat = float(hsv[..., 1].mean()) / 255.0
    sharp = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    dark = float((gray < dark_luma * 255.0).mean())
    return luma, luma_std, sat, sharp, dark


def text_lines(gray: np.ndarray, p: TextParams) -> tuple[float, int]:
    """(density, line count) of text-like boxes in a grey frame."""
    g = resize_w(gray, p.work_width)
    h, w = g.shape[:2]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    grad = cv2.morphologyEx(g, cv2.MORPH_GRADIENT, kernel)
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    # Otsu on a flat (e.g. black) frame picks a tiny threshold and lights up noise: require real
    # edges as well.
    bw[grad < 40] = 0
    # join the letters of a line, not the lines of a paragraph
    join = max(3, round(w * 0.012))
    closed = cv2.morphologyEx(
        bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (join, 1))
    )
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
    min_h, max_h = p.min_h_frac * h, p.max_h_frac * h
    area = 0
    lines = 0
    for i in range(1, n):
        _x, _y, bw_, bh, fg = stats[i]
        if bh < min_h or bh > max_h or bw_ < p.min_aspect * bh:
            continue
        if fg < p.min_fill * bw_ * bh:
            continue
        if bw_ > 0.98 * w:  # full-width bars (letterbox edges, wipes) are not text
            continue
        area += int(bw_) * int(bh)
        lines += 1
    return area / float(h * w), lines


class ScrollTracker:
    """Vertical shift between consecutive samples via phase correlation."""

    def __init__(self, work_width: int, min_response: float) -> None:
        self.work_width = work_width
        self.min_response = min_response
        self._prev: np.ndarray | None = None
        self._win: np.ndarray | None = None

    def reset(self) -> None:
        self._prev = None

    def update(self, gray: np.ndarray) -> tuple[float, float, float]:
        """(dy, dx, response) in frame heights / widths. dy > 0: content moved up."""
        g = resize_w(gray, self.work_width).astype(np.float32)
        if self._win is None or self._win.shape != g.shape:
            self._win = cv2.createHanningWindow((g.shape[1], g.shape[0]), cv2.CV_32F)
            self._prev = None
        prev, self._prev = self._prev, g
        if prev is None or float(g.std()) < 2.0 or float(prev.std()) < 2.0:
            return 0.0, 0.0, 0.0
        (sx, sy), resp = cv2.phaseCorrelate(prev, g, self._win)
        if resp < self.min_response:
            return 0.0, 0.0, float(resp)
        h, w = g.shape
        return float(-sy / h), float(sx / w), float(resp)


def analyse(
    rgb: np.ndarray, dark_luma: float, text: TextParams, scroll: ScrollTracker | None
) -> FrameFeatures:
    luma, luma_std, sat, sharp, dark = basic_stats(rgb, dark_luma)
    gray = to_gray(resize_w(rgb, max(text.work_width, scroll.work_width if scroll else 0)))
    density, lines = text_lines(gray, text)
    f = FrameFeatures(luma, luma_std, sat, sharp, dark, density, lines)
    if scroll is not None:
        f.scroll_dy, f.scroll_dx, f.scroll_response = scroll.update(gray)
    return f
