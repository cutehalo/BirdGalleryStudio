"""Non-destructive real-time exposure & shadow-lift engine for dark-subject bird identification.

Pure NumPy / Pillow implementation (strictly zero OpenCV/cv2 dependency):
- 256-entry cached tone-curve LUT combining exposure EV (-2.0 .. +4.0) with soft highlight
  roll-off and dark-weighted shadow recovery (0 .. 100), keeping plumage colors readable
  without blowing out backlit sky backgrounds.
- Fast stride-safe QImage application for 60 fps Loupe preview dragging.
- Fast C-level PIL.Image.point() application for feeding lifted images into BirdTrace AI.
- Automatic dark-subject luminance estimator supporting optional user crop boxes.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image

MIN_EXPOSURE_EV = -2.0
MAX_EXPOSURE_EV = 4.0
MIN_SHADOWS = 0
MAX_SHADOWS = 100


@dataclass(frozen=True, slots=True)
class ExposureBoostParams:
    """Non-destructive preview exposure and shadow lift parameters."""

    exposure_ev: float = 0.0
    shadows: int = 0

    def clamped(self) -> ExposureBoostParams:
        ev = max(MIN_EXPOSURE_EV, min(MAX_EXPOSURE_EV, round(float(self.exposure_ev), 2)))
        if abs(ev) < 1e-3:
            ev = 0.0
        sh = max(MIN_SHADOWS, min(MAX_SHADOWS, int(round(self.shadows))))
        return ExposureBoostParams(exposure_ev=ev, shadows=sh)

    @property
    def is_identity(self) -> bool:
        return abs(self.exposure_ev) < 1e-3 and int(self.shadows) == 0

    def short_label(self) -> str:
        c = self.clamped()
        if c.is_identity:
            return "原图"
        parts: list[str] = []
        if abs(c.exposure_ev) >= 1e-3:
            parts.append(f"{c.exposure_ev:+.1f}EV")
        if c.shadows > 0:
            parts.append(f"暗部+{c.shadows}")
        return " · ".join(parts)


IDENTITY_EXPOSURE = ExposureBoostParams(0.0, 0)


@lru_cache(maxsize=512)
def _build_lut_cached(ev_centi: int, shadows: int) -> np.ndarray:
    """Build a strictly monotonic 256-entry uint8 tone LUT."""
    ev = ev_centi / 100.0
    sh = max(MIN_SHADOWS, min(MAX_SHADOWS, int(shadows)))

    u = np.arange(256, dtype=np.float64) / 255.0
    if abs(ev) < 1e-4 and sh == 0:
        return np.arange(256, dtype=np.uint8)

    # 1. Exposure gain in approximate linear light (gamma 2.2) with gentle highlight shoulder
    if abs(ev) >= 1e-4:
        lin = np.power(u, 2.2)
        gain = math.pow(2.0, ev)
        y = lin * gain
        if ev > 0.0:
            # Soft shoulder above knee=0.82 so backlit skies roll off smoothly instead of clipping harshly
            knee = 0.82
            headroom = 1.0 - knee
            above = y > knee
            if np.any(above):
                y = y.copy()
                y[above] = knee + headroom * np.tanh((y[above] - knee) / headroom)
        else:
            y = np.clip(y, 0.0, 1.0)
        s = np.power(np.clip(y, 0.0, 1.0), 1.0 / 2.2)
    else:
        s = u

    # 2. Shadow recovery: dark-weighted concave lift anchoring black (0) and white (1)
    if sh > 0:
        alpha = sh / 100.0
        # Gamma < 1 strongly lifts dark plumage (s in 0.02..0.35) while barely moving highlights (>0.8)
        shadow_gamma = 1.0 / (1.0 + 1.95 * alpha)
        s = np.power(np.clip(s, 0.0, 1.0), shadow_gamma)

    out = np.rint(np.clip(s, 0.0, 1.0) * 255.0).astype(np.uint8)
    # Guarantee strict monotonicity to prevent tonal inversion or banding
    out = np.maximum.accumulate(out)
    out.setflags(write=False)
    return out


def build_exposure_lut(params: ExposureBoostParams) -> np.ndarray:
    """Return a cached read-only 256-entry uint8 LUT for the given exposure/shadow settings."""
    c = params.clamped()
    return _build_lut_cached(int(round(c.exposure_ev * 100)), c.shadows)


def apply_exposure_boost_pil(image: Image.Image, params: ExposureBoostParams) -> Image.Image:
    """Apply exposure/shadow LUT to a PIL Image non-destructively (returns original if identity)."""
    c = params.clamped()
    if c.is_identity:
        return image

    lut_list = build_exposure_lut(c).tolist()
    mode = image.mode
    if mode == "RGB":
        return image.point(lut_list * 3)
    if mode == "RGBA":
        return image.point(lut_list * 3 + list(range(256)))
    if mode == "L":
        return image.point(lut_list)
    if mode == "LA":
        return image.point(lut_list + list(range(256)))

    rgb = image.convert("RGB")
    return rgb.point(lut_list * 3)


def apply_exposure_boost_qimage(qimg, params: ExposureBoostParams):
    """Apply exposure/shadow LUT to a Qt QImage in-memory with stride safety.

    Returns the original QImage when `params.is_identity` or `qimg.isNull()`.
    """
    from PySide6.QtGui import QImage

    c = params.clamped()
    if c.is_identity or qimg is None or qimg.isNull():
        return qimg

    lut = build_exposure_lut(c)
    src = qimg
    fmt = src.format()
    supported_4byte = (
        QImage.Format.Format_RGBA8888,
        QImage.Format.Format_RGBX8888,
        QImage.Format.Format_RGB32,
        QImage.Format.Format_ARGB32,
    )
    if fmt != QImage.Format.Format_RGB888 and fmt not in supported_4byte:
        src = src.convertToFormat(QImage.Format.Format_RGB888)
        fmt = src.format()

    out = src.copy()
    h = out.height()
    w = out.width()
    bpl = out.bytesPerLine()
    if w <= 0 or h <= 0 or bpl <= 0:
        return out

    ptr = out.bits()
    buf = np.frombuffer(ptr, dtype=np.uint8, count=h * bpl).reshape((h, bpl))

    if fmt == QImage.Format.Format_RGB888:
        row_bytes = w * 3
        buf[:, :row_bytes] = lut[buf[:, :row_bytes]]
    elif fmt in (QImage.Format.Format_RGBA8888, QImage.Format.Format_RGBX8888):
        pixels = buf[:, : w * 4].reshape((h, w, 4))
        pixels[:, :, :3] = lut[pixels[:, :, :3]]
    else:
        # Format_RGB32 / Format_ARGB32: 0xAARRGGBB -> bytes B, G, R, A on little-endian
        pixels = buf[:, : w * 4].reshape((h, w, 4))
        if sys.byteorder == "little":
            pixels[:, :, :3] = lut[pixels[:, :, :3]]
        else:
            pixels[:, :, 1:4] = lut[pixels[:, :, 1:4]]

    return out


def _estimate_from_rgb_array(rgb: np.ndarray) -> ExposureBoostParams:
    """Compute recommended EV & shadow boost from an (H, W, 3) uint8 RGB sample."""
    if rgb.size == 0 or rgb.ndim != 3 or rgb.shape[2] < 3:
        return ExposureBoostParams(exposure_ev=1.5, shadows=50)

    r = rgb[:, :, 0].astype(np.float32)
    g = rgb[:, :, 1].astype(np.float32)
    b = rgb[:, :, 2].astype(np.float32)
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0

    p15, p35, p50, p90 = np.percentile(luma, [15, 35, 50, 90])

    # Case 1: Strong backlit silhouette (bright sky/background + dark bird subject)
    if p90 >= 0.68 and p35 <= 0.30:
        darkness = max(0.0, 0.32 - float(p15))
        shadows = int(round(max(55.0, min(100.0, 58.0 + darkness * 155.0))))
        ev = round(max(0.6, min(2.6, 0.7 + max(0.0, 0.28 - float(p35)) * 7.0)), 1)
        return ExposureBoostParams(exposure_ev=ev, shadows=shadows).clamped()

    # Case 2: Overall dark / underexposed forest canopy shot
    if p50 < 0.38:
        eff_mid = max(0.035, float(p50))
        target_mid = 0.48
        raw_ev = math.log2(math.pow(target_mid / eff_mid, 2.2)) * 0.72
        ev = round(max(0.6, min(3.4, raw_ev)), 1)
        shadows = int(round(max(25.0, min(85.0, 28.0 + max(0.0, 0.24 - float(p15)) * 220.0))))
        return ExposureBoostParams(exposure_ev=ev, shadows=shadows).clamped()

    # Case 3: Moderately exposed frame, still offer a gentle detail-inspection boost
    shadows = int(round(max(25.0, min(65.0, 25.0 + max(0.0, 0.22 - float(p15)) * 180.0))))
    ev = 0.8 if p50 < 0.55 else 0.5
    return ExposureBoostParams(exposure_ev=ev, shadows=shadows).clamped()


def estimate_dark_subject_boost_from_qimage(
    qimg,
    crop_box_norm: tuple[float, float, float, float] | None = None,
) -> ExposureBoostParams:
    """Estimate optimal dark-subject lift parameters from a QImage (and optional normalized crop box)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    if qimg is None or qimg.isNull():
        return ExposureBoostParams(exposure_ev=1.8, shadows=60)

    w = qimg.width()
    h = qimg.height()
    if w <= 0 or h <= 0:
        return ExposureBoostParams(exposure_ev=1.8, shadows=60)

    if crop_box_norm is not None:
        nx1, ny1, nx2, ny2 = crop_box_norm
        x1 = max(0, min(w - 1, int(round(min(nx1, nx2) * w))))
        y1 = max(0, min(h - 1, int(round(min(ny1, ny2) * h))))
        x2 = max(x1 + 1, min(w, int(round(max(nx1, nx2) * w))))
        y2 = max(y1 + 1, min(h, int(round(max(ny1, ny2) * h))))
        roi = qimg.copy(x1, y1, x2 - x1, y2 - y1)
    else:
        # Inspect central 60% subject region to reduce edge sky bias
        mx = int(w * 0.20)
        my = int(h * 0.20)
        roi = qimg.copy(mx, my, max(1, w - 2 * mx), max(1, h - 2 * my))

    if roi.width() > 180 or roi.height() > 180:
        roi = roi.scaled(180, 180, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
    if roi.format() != QImage.Format.Format_RGB888:
        roi = roi.convertToFormat(QImage.Format.Format_RGB888)

    rw, rh = roi.width(), roi.height()
    bpl = roi.bytesPerLine()
    raw = np.frombuffer(roi.constBits(), dtype=np.uint8, count=rh * bpl).reshape((rh, bpl))
    rgb = raw[:, : rw * 3].reshape((rh, rw, 3))
    return _estimate_from_rgb_array(rgb)


def estimate_dark_subject_boost_from_pil(
    image: Image.Image,
    crop_box_norm: tuple[float, float, float, float] | None = None,
) -> ExposureBoostParams:
    """Estimate optimal dark-subject lift parameters from a PIL Image."""
    w, h = image.size
    if w <= 0 or h <= 0:
        return ExposureBoostParams(exposure_ev=1.8, shadows=60)

    if crop_box_norm is not None:
        nx1, ny1, nx2, ny2 = crop_box_norm
        x1 = max(0, min(w - 1, int(round(min(nx1, nx2) * w))))
        y1 = max(0, min(h - 1, int(round(min(ny1, ny2) * h))))
        x2 = max(x1 + 1, min(w, int(round(max(nx1, nx2) * w))))
        y2 = max(y1 + 1, min(h, int(round(max(ny1, ny2) * h))))
        roi = image.crop((x1, y1, x2, y2))
    else:
        mx = int(w * 0.20)
        my = int(h * 0.20)
        roi = image.crop((mx, my, max(mx + 1, w - mx), max(my + 1, h - my)))

    if roi.width > 180 or roi.height > 180:
        roi = roi.copy()
        roi.thumbnail((180, 180), Image.Resampling.BILINEAR)
    rgb = np.asarray(roi.convert("RGB"), dtype=np.uint8)
    return _estimate_from_rgb_array(rgb)
