"""Per-frame image measurements for the `cinematography` stage (OpenCV + numpy, no models).

* Optical flow: dense Farnebäck between two consecutive decoded frames, then a least-squares
  similarity model (translation, zoom, rotation) fitted to it. What the camera does is the model;
  what the subjects do is the residual. Values are in frame widths per second, so they do not
  depend on the decode size or the pair spacing.
* Colour: mean sRGB (the movie barcode), a k-means palette in Lab, colourfulness
  (Hasler & Süsstrunk), a warm/cool temperature from McCamy's CCT, contrast.
* Lighting key inputs: mean luma, shadow and highlight fractions, p5-p95 range.
* Composition: a subject point (largest face, else spectral-residual saliency), its distance to
  the rule-of-thirds power points and to the centre, and left/right edge symmetry.
* Noise: Immerkær's fast noise estimate (sigma in 8-bit levels).

Every threshold that turns these into labels lives in the stage config, not here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

# --------------------------------------------------------------------------------------------
# optical flow
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowParams:
    pyr_scale: float = 0.5
    levels: int = 3
    winsize: int = 15
    iterations: int = 3
    poly_n: int = 5
    poly_sigma: float = 1.2
    grid: int = 8  # fit the camera model on every n-th pixel
    noise_px: float = 0.15  # flow below this (pixels per pair) is noise for `coverage`


@dataclass(frozen=True)
class FlowStats:
    mag: float  # mean |flow|, frame widths / s
    tx: float  # camera translation, widths / s (+ = content moves right: camera pans left)
    ty: float  # heights / s (+ = content moves down: camera tilts up)
    zoom: float  # relative scale change / s (+ = zoom in / dolly forward)
    rot: float  # radians / s
    resid: float  # mean |flow - camera model| (subject motion), widths / s
    coverage: float  # fraction of pixels moving more than the noise floor
    resid_p90: float = 0.0  # 90th percentile of subject motion: the fast parts (limbs, debris)


def farneback(prev: np.ndarray, cur: np.ndarray, p: FlowParams) -> np.ndarray:
    return cv2.calcOpticalFlowFarneback(
        prev,
        cur,
        None,
        p.pyr_scale,
        p.levels,
        p.winsize,
        p.iterations,
        p.poly_n,
        p.poly_sigma,
        0,
    )


def flow_stats(flow: np.ndarray, dt: float, p: FlowParams) -> FlowStats:
    """Camera model + subject motion of a dense flow field (pixels per pair, [h, w, 2])."""
    h, w = flow.shape[:2]
    g = max(1, p.grid)
    ys, xs = np.mgrid[g // 2 : h : g, g // 2 : w : g]
    u = flow[ys, xs, 0].ravel().astype(np.float64)
    v = flow[ys, xs, 1].ravel().astype(np.float64)
    # centred coordinates in widths: x' ∈ [-0.5, 0.5], y' ∈ [-h/2w, h/2w]
    x = (xs.ravel() - w / 2) / w
    y = (ys.ravel() - h / 2) / w
    # u = a·x - b·y + tx ; v = b·x + a·y + ty  (similarity: zoom a, rotation b), in pixels / w
    n = x.size
    A = np.zeros((2 * n, 4))
    A[:n, 0], A[:n, 1], A[:n, 2] = x, -y, 1.0
    A[n:, 0], A[n:, 1], A[n:, 3] = y, x, 1.0
    rhs = np.concatenate([u, v]) / w
    sol = _robust_lstsq(A, rhs)
    a, b, tx, ty = (float(s) for s in sol)
    res = (rhs - A @ sol).reshape(2, n)
    rmag = np.hypot(res[0], res[1])
    resid = float(rmag.mean())
    mag_px = np.hypot(flow[..., 0], flow[..., 1])
    return FlowStats(
        mag=float(mag_px.mean()) / w / dt,
        tx=tx / dt,
        ty=ty * w / h / dt,
        zoom=a / dt,
        rot=b / dt,
        resid=resid / dt,
        coverage=float((mag_px > p.noise_px).mean()),
        resid_p90=float(np.quantile(rmag, 0.9)) / dt,
    )


def native_motion(frames: np.ndarray, fps: float, p: FlowParams) -> tuple[float, float] | None:
    """(p90 subject speed in widths / s, relative jitter of it) over consecutive grey frames
    [n, h, w] at the film's own rate: the median over pairs of each pair's 90th-percentile
    subject motion, and the median frame-to-frame change of that, relative to it. None below
    four frames."""
    if len(frames) < 4:
        return None
    dt = 1.0 / fps
    r90 = np.array(
        [
            flow_stats(farneback(frames[k], frames[k + 1], p), dt, p).resid_p90
            for k in range(len(frames) - 1)
        ]
    )
    med = float(np.median(r90))
    jitter = float(np.median(np.abs(np.diff(r90))) / max(med, 1e-6))
    return med, jitter


def _robust_lstsq(A: np.ndarray, b: np.ndarray, iters: int = 2) -> np.ndarray:
    """Least squares, then refits without the worst residuals (moving subjects)."""
    sol = np.linalg.lstsq(A, b, rcond=None)[0]
    for _ in range(iters):
        r = np.abs(b - A @ sol)
        keep = r <= np.quantile(r, 0.7) + 1e-12
        if keep.sum() < 8:
            break
        sol = np.linalg.lstsq(A[keep], b[keep], rcond=None)[0]
    return np.asarray(sol)


# --------------------------------------------------------------------------------------------
# colour
# --------------------------------------------------------------------------------------------


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def mccamy_cct(rgb01: np.ndarray) -> float | None:
    """Correlated colour temperature (K) of a mean sRGB colour (0-1), McCamy's approximation.
    None for near-black or near-grey-zero input."""
    lin = srgb_to_linear(np.asarray(rgb01, dtype=np.float64).reshape(3))
    M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    X, Y, Z = M @ lin
    s = X + Y + Z
    if s < 1e-4:
        return None
    x, y = X / s, Y / s
    if abs(0.1858 - y) < 1e-6:
        return None
    nn = (x - 0.3320) / (0.1858 - y)
    cct = 449.0 * nn**3 + 3525.0 * nn**2 + 6823.3 * nn + 5520.33
    # the approximation only holds near the Planckian locus (≈ 1700-25000 K); a saturated
    # colour far from it (deep blue, green) has no meaningful CCT
    if not 1667.0 <= cct <= 25000.0:
        return None
    return float(cct)


def warmth(rgb01: np.ndarray, scale: float = 40.0) -> float:
    """-1 (cool / blue-cyan) … +1 (warm / orange) for a mean sRGB colour (0-1), from CIE Lab:
    (b* + a*/2) / scale. Monotonic for any colour, unlike a CCT (which only exists near white)."""
    px = np.clip(np.asarray(rgb01, np.float32).reshape(1, 1, 3), 0.0, 1.0)
    lab = cv2.cvtColor(px, cv2.COLOR_RGB2LAB)[0, 0]
    return float(np.clip((float(lab[2]) + 0.5 * float(lab[1])) / scale, -1.0, 1.0))


def colourfulness(rgb: np.ndarray) -> float:
    """Hasler & Süsstrunk (2003) on uint8 RGB, scaled so ~1 is "very colourful" (raw ≈ 109)."""
    f = rgb.astype(np.float32)
    rg = f[..., 0] - f[..., 1]
    yb = 0.5 * (f[..., 0] + f[..., 1]) - f[..., 2]
    raw = math.hypot(float(rg.std()), float(yb.std())) + 0.3 * math.hypot(
        float(rg.mean()), float(yb.mean())
    )
    return round(raw / 109.0, 4)


def palette(rgb: np.ndarray, k: int, seed: int = 0) -> list[tuple[str, float]]:
    """Dominant colours: k-means in Lab on a 96-px copy → [(hex, share)], largest first."""
    small = _resize_w(rgb, 96)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    k = max(1, min(k, len(lab)))
    cv2.setRNGSeed(seed)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, labels, centers = cv2.kmeans(lab, k, None, crit, 2, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.ravel(), minlength=k).astype(np.float64)
    rgbc = cv2.cvtColor(np.clip(centers, 0, 255).astype(np.uint8)[None], cv2.COLOR_LAB2RGB)[0]
    total = max(counts.sum(), 1.0)
    merged: dict[str, float] = {}  # a flat frame gives k identical centres
    for i in range(len(counts)):
        if counts[i] > 0:
            hx = "#{:02x}{:02x}{:02x}".format(*(int(c) for c in rgbc[i]))
            merged[hx] = merged.get(hx, 0.0) + float(counts[i] / total)
    return sorted(((h, round(v, 4)) for h, v in merged.items()), key=lambda x: -x[1])


def mean_lab(rgb: np.ndarray) -> tuple[float, float, float]:
    """Mean CIE Lab (L 0-100, a/b ≈ -128…127) of an RGB image."""
    lab = cv2.cvtColor(_resize_w(rgb, 160).astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    m = lab.reshape(-1, 3).mean(axis=0)
    return float(m[0]), float(m[1]), float(m[2])


@dataclass(frozen=True)
class ToneStats:
    luma: float  # mean, 0-1
    shadows: float  # fraction darker than shadow_luma
    highlights: float  # fraction brighter than highlight_luma
    range_: float  # p95 - p5 of luma
    rms_contrast: float  # luma std


def tone(rgb: np.ndarray, shadow_luma: float, highlight_luma: float) -> ToneStats:
    g = cv2.cvtColor(_resize_w(rgb, 320), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    p5, p95 = np.percentile(g, [5, 95])
    return ToneStats(
        luma=float(g.mean()),
        shadows=float((g < shadow_luma).mean()),
        highlights=float((g > highlight_luma).mean()),
        range_=float(p95 - p5),
        rms_contrast=float(g.std()),
    )


# --------------------------------------------------------------------------------------------
# composition, noise
# --------------------------------------------------------------------------------------------


def saliency_point(rgb: np.ndarray) -> tuple[float, float, float]:
    """Spectral-residual saliency (Hou & Zhang 2007) on a 64-px copy → (x, y, peakiness) as
    fractions of the frame. Peakiness ≈ how concentrated the saliency is (0 flat … 1 one spot)."""
    g = cv2.cvtColor(_resize_w(rgb, 64), cv2.COLOR_RGB2GRAY).astype(np.float32)
    F = np.fft.fft2(g)
    log_amp = np.log(np.abs(F) + 1e-6)
    resid = log_amp - cv2.blur(log_amp.astype(np.float32), (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(resid + 1j * np.angle(F)))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 2.5)
    h, w = sal.shape
    total = float(sal.sum())
    if total <= 0:
        return 0.5, 0.5, 0.0
    # centroid of the top 5 % (the salient blob), not of everything
    thr = np.quantile(sal, 0.95)
    m = np.where(sal >= thr, sal, 0)
    ys, xs = np.mgrid[0:h, 0:w]
    cx = float((m * xs).sum() / max(m.sum(), 1e-9)) / max(w - 1, 1)
    cy = float((m * ys).sum() / max(m.sum(), 1e-9)) / max(h - 1, 1)
    peak = float(np.clip((float(m.sum()) / total - 0.05) / 0.45, 0.0, 1.0))
    return cx, cy, peak


def thirds_score(x: float, y: float) -> float:
    """1 at a rule-of-thirds power point, falling to 0 at ≥ 1/6 of the frame away."""
    d = min(math.hypot(x - px, y - py) for px in (1 / 3, 2 / 3) for py in (1 / 3, 2 / 3))
    return float(max(0.0, 1.0 - d / (1 / 6)))


def centre_score(x: float, y: float) -> float:
    """1 on the centre, 0 at ≥ 1/6 of the frame away horizontally (vertical counts half)."""
    d = math.hypot(x - 0.5, (y - 0.45) / 2)
    return float(max(0.0, 1.0 - d / (1 / 6)))


def symmetry(rgb: np.ndarray) -> float:
    """Left/right mirror similarity of the edge map (0 none … 1 perfectly symmetric)."""
    g = cv2.cvtColor(_resize_w(rgb, 128), cv2.COLOR_RGB2GRAY).astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1)
    e = cv2.GaussianBlur(np.hypot(gx, gy), (0, 0), 2.0)
    f = e[:, ::-1]
    denom = float((e + f).sum())
    if denom <= 1e-6:
        return 0.0
    return float(np.clip(1.0 - np.abs(e - f).sum() / denom, 0.0, 1.0))


_NOISE_K = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)


def noise_sigma(rgb: np.ndarray) -> float:
    """Immerkær (1996) noise sigma in 8-bit levels, on a ≤ 640-px grey copy."""
    g = cv2.cvtColor(_resize_w(rgb, 640), cv2.COLOR_RGB2GRAY).astype(np.float32)
    h, w = g.shape
    if h < 3 or w < 3:
        return 0.0
    conv = cv2.filter2D(g, -1, _NOISE_K)[1:-1, 1:-1]
    return float(math.sqrt(math.pi / 2) * np.abs(conv).sum() / (6.0 * (w - 2) * (h - 2)))


def _resize_w(img: np.ndarray, width: int) -> np.ndarray:
    h, w = img.shape[:2]
    if w <= width:
        return img
    return cv2.resize(img, (width, max(2, round(h * width / w))), interpolation=cv2.INTER_AREA)
