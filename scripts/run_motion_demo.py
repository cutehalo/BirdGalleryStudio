"""Bird Gallery Studio — Interactive PySide6 Motion UI Lab (动效 UI 控件测试工坊).

A standalone, real PySide6 interactive sandbox demonstrating 8 high-craft, Song-dynasty-calibrated
UI motion widgets built purely with Qt6 `QPainter`, damped spring physics, and `QVariantAnimation`:
  1. Spring Sliding Segmented Capsule (弹性阻尼滑块胶囊)
  2. Tactile Spring Button + Ceramic Specular Sweep + Ink Ripple (回弹流光涟漪按钮)
  3. Photo Card Micro-Lift + Cursor Specular Glint + Pop Badge (画廊卡片浮起微光)
  4. Burst Stack Hover Fan-Out & Smooth Expand (连拍堆叠扇形微张与展开)
  5. Fluid Sidebar Navigation Pill + Stretch Indicator (侧栏导航液态滑移胶囊)
  6. Dynamic Morphing Pill Toast & Shimmer Progress (灵动形变悬浮通知与流光进度)
  7. Smooth Collapsible Inspector Card (检视栏卡片丝滑展开收起)
  8. Lifer Unlock Celebration Micro-Animation (新种点亮宋韵金印涟漪仪式感)

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\run_motion_demo.py
    .\\.venv\\Scripts\\python.exe scripts\\run_motion_demo.py --screenshot preview.png
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import (  # noqa: E402
    QEasingCurve,
    QElapsedTimer,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.theme import (  # noqa: E402
    THEME_CYCLE_ORDER,
    apply_theme_to_app,
    apply_window_theme_chrome,
    get_active_theme,
    get_theme_display_name,
    render_brand_logo_pixmap,
)

# Global playback speed multiplier controlled from the Motion Lab top bar
_MOTION_TIME_SCALE: float = 1.0


def set_motion_time_scale(scale: float) -> None:
    global _MOTION_TIME_SCALE
    _MOTION_TIME_SCALE = max(0.2, min(2.0, float(scale)))


def get_motion_time_scale() -> float:
    return _MOTION_TIME_SCALE


# ==============================================================================
# Core Damped Harmonic Spring Physics (60fps smooth Apple-like spring motion)
# ==============================================================================

class SpringValue:
    """Critically/under-damped spring integrator for natural UI motion with subtle organic overshoot."""

    def __init__(self, initial: float = 0.0, *, stiffness: float = 280.0, damping: float = 24.0) -> None:
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = float(stiffness)
        self.damping = float(damping)

    def set_target(self, target: float) -> None:
        self.target = float(target)

    def snap(self, value: float) -> None:
        self.value = float(value)
        self.target = float(value)
        self.velocity = 0.0

    @property
    def is_settled(self) -> bool:
        return abs(self.target - self.value) < 0.002 and abs(self.velocity) < 0.01

    def step(self, dt: float) -> bool:
        if self.is_settled:
            self.value = self.target
            self.velocity = 0.0
            return False
        scaled_dt = min(0.04, dt * _MOTION_TIME_SCALE)
        # Sub-step twice for rock-solid numerical stability at high stiffness
        sub = scaled_dt * 0.5
        for _ in range(2):
            force = self.stiffness * (self.target - self.value)
            drag = -self.damping * self.velocity
            self.velocity += (force + drag) * sub
            self.value += self.velocity * sub
        if self.is_settled:
            self.value = self.target
            self.velocity = 0.0
        return True


def _blend(c1: QColor, c2: QColor, t: float) -> QColor:
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * k)),
    )


def _make_sample_bird_pixmap(w: int, h: int, bg_top: str, bg_bot: str, wing_col: str, breast_col: str) -> QPixmap:
    """Render an artistic Song-dynasty bird photography placeholder pixmap for demo cards."""
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    grad = QLinearGradient(0, 0, w, h)
    grad.setColorAt(0.0, QColor(bg_top))
    grad.setColorAt(1.0, QColor(bg_bot))
    p.fillRect(0, 0, w, h, grad)

    # Soft bokeh sunlight discs
    for bx, by, br, ba in ((0.22, 0.28, 0.24, 34), (0.76, 0.22, 0.18, 28), (0.84, 0.72, 0.26, 22)):
        rg = QRadialGradient(QPointF(w * bx, h * by), w * br)
        rg.setColorAt(0.0, QColor(255, 248, 224, ba))
        rg.setColorAt(1.0, QColor(255, 248, 224, 0))
        p.fillRect(0, 0, w, h, rg)

    # Slender twig
    p.setPen(QPen(QColor(255, 255, 255, 85), max(1.6, h * 0.018), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    twig = QPainterPath()
    twig.moveTo(w * 0.08, h * 0.84)
    twig.quadTo(w * 0.45, h * 0.68, w * 0.90, h * 0.72)
    p.drawPath(twig)

    # Graceful stylized bird silhouette (kingfisher / flycatcher)
    p.setPen(Qt.PenStyle.NoPen)
    body = QPainterPath()
    body.moveTo(w * 0.34, h * 0.62)
    body.quadTo(w * 0.46, h * 0.34, w * 0.63, h * 0.42)
    body.quadTo(w * 0.66, h * 0.60, w * 0.48, h * 0.68)
    body.quadTo(w * 0.36, h * 0.72, w * 0.23, h * 0.80)
    body.closeSubpath()
    p.fillPath(body, QColor(breast_col))

    wing = QPainterPath()
    wing.moveTo(w * 0.36, h * 0.56)
    wing.quadTo(w * 0.50, h * 0.30, w * 0.64, h * 0.41)
    wing.quadTo(w * 0.53, h * 0.56, w * 0.36, h * 0.56)
    p.fillPath(wing, QColor(wing_col))

    beak = QPainterPath()
    beak.moveTo(w * 0.61, h * 0.39)
    beak.lineTo(w * 0.75, h * 0.37)
    beak.lineTo(w * 0.62, h * 0.44)
    beak.closeSubpath()
    p.fillPath(beak, QColor("#1F2524"))

    p.setBrush(QColor("#111413"))
    p.drawEllipse(QPointF(w * 0.585, h * 0.41), max(2.2, w * 0.016), max(2.2, w * 0.016))
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(w * 0.59, h * 0.404), max(0.8, w * 0.006), max(0.8, w * 0.006))
    p.end()
    return pm


# ==============================================================================
# Widget 1: Spring Sliding Segmented Capsule (弹性阻尼滑块胶囊)
# ==============================================================================

class SpringSegmentedCapsule(QWidget):
    """Mode switcher with a physically sprung sliding pill + subtle cursor hover glow."""

    currentIndexChanged = Signal(int)

    def __init__(self, labels: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels = list(labels)
        self._index = 0
        self._hover_idx = -1
        self._hover_pos: QPointF | None = None
        self._pill_x = SpringValue(0.0, stiffness=320.0, damping=24.0)
        self._pill_stretch = SpringValue(0.0, stiffness=260.0, damping=20.0)
        self.setFixedHeight(40)
        self.setMinimumWidth(280)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def current_index(self) -> int:
        return self._index

    def set_current_index(self, idx: int) -> None:
        idx = max(0, min(len(self._labels) - 1, int(idx)))
        if idx == self._index:
            return
        dist = abs(idx - self._index)
        self._index = idx
        self._pill_x.set_target(float(idx))
        self._pill_stretch.velocity = 4.2 * min(2.0, float(dist))
        if not self._timer.isActive():
            self._timer.start()
        self.currentIndexChanged.emit(idx)
        self.update()

    def _tick(self) -> None:
        a = self._pill_x.step(0.016)
        b = self._pill_stretch.step(0.016)
        if not (a or b):
            self._timer.stop()
        self.update()

    def _seg_width(self) -> float:
        return max(1.0, (self.width() - 8.0) / max(1, len(self._labels)))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover_pos = event.position()
        idx = int((event.position().x() - 4.0) // self._seg_width())
        self._hover_idx = idx if 0 <= idx < len(self._labels) else -1
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_idx = -1
        self._hover_pos = None
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = int((event.position().x() - 4.0) // self._seg_width())
            if 0 <= idx < len(self._labels):
                self.set_current_index(idx)

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        r = rect.height() / 2.0

        # Capsule track
        track_bg = QColor(tok.stage_bg) if tok.is_dark else _blend(QColor(tok.chrome_bg), QColor(tok.primary), 0.06)
        p.setBrush(track_bg)
        p.setPen(QPen(QColor(tok.border_control), 1.0))
        p.drawRoundedRect(rect, r, r)

        # Subtle cursor hover glow on track
        if self._hover_pos is not None:
            clip = QPainterPath()
            clip.addRoundedRect(rect, r, r)
            p.save()
            p.setClipPath(clip)
            rg = QRadialGradient(self._hover_pos, 64.0)
            glow = QColor(tok.primary)
            glow.setAlpha(38 if tok.is_dark else 26)
            rg.setColorAt(0.0, glow)
            rg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(rect, rg)
            p.restore()

        # Sprung sliding indicator pill (stretches slightly mid-flight for fluid feel!)
        seg_w = self._seg_width()
        stretch_px = min(14.0, abs(self._pill_x.velocity) * 1.4 + abs(self._pill_stretch.value) * 3.0)
        px = 4.0 + self._pill_x.value * seg_w - stretch_px * 0.5
        pw = seg_w + stretch_px
        px = max(4.0, min(self.width() - 4.0 - pw, px))
        pill_rect = QRectF(px, 4.0, pw, self.height() - 8.0)
        pr = pill_rect.height() / 2.0

        # Soft elevation shadow under active pill
        sh_col = QColor(0, 0, 0, 62 if tok.is_dark else 26)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sh_col)
        p.drawRoundedRect(pill_rect.translated(0, 1.5), pr, pr)

        pill_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
        if tok.is_dark:
            pill_grad.setColorAt(0.0, _blend(QColor(tok.card_hero_bg), QColor("#FFFFFF"), 0.14))
            pill_grad.setColorAt(1.0, _blend(QColor(tok.card_bg), QColor(tok.primary), 0.12))
        else:
            pill_grad.setColorAt(0.0, QColor("#FFFFFF"))
            pill_grad.setColorAt(1.0, _blend(QColor(tok.card_bg), QColor(tok.primary), 0.04))
        p.setBrush(pill_grad)
        p.setPen(QPen(QColor(255, 255, 255, 70 if tok.is_dark else 210), 1.0))
        p.drawRoundedRect(pill_rect, pr, pr)

        # Segment labels
        f = QFont(self.font())
        f.setPointSizeF(9.5)
        for i, label in enumerate(self._labels):
            sr = QRectF(4.0 + i * seg_w, 0.0, seg_w, float(self.height()))
            closeness = max(0.0, 1.0 - abs(self._pill_x.value - i))
            f.setWeight(QFont.Weight.Bold if closeness > 0.5 else QFont.Weight.Medium)
            p.setFont(f)
            fg = _blend(QColor(tok.text_secondary), QColor(tok.text_primary), closeness)
            p.setPen(fg)
            p.drawText(sr, int(Qt.AlignmentFlag.AlignCenter), label)
        p.end()


# ==============================================================================
# Widget 2: Tactile Spring Button + Ceramic Sweep + Ink Ripple
# ==============================================================================

class TactileMotionButton(QPushButton):
    """Tactile button with spring press scale, diagonal porcelain sheen sweep on hover, and ink ripple on click."""

    def __init__(self, text: str, *, primary: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._primary = primary
        self._scale = SpringValue(1.0, stiffness=420.0, damping=22.0)
        self._hover_t = SpringValue(0.0, stiffness=240.0, damping=24.0)
        self._sweep_pos = -0.6
        self._sweeping = False
        self._ripples: list[list[float]] = []  # [x, y, radius_norm, alpha]
        self.setFixedHeight(38)
        self.setMinimumWidth(124)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _start_loop(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover_t.set_target(1.0)
        self._sweep_pos = -0.55
        self._sweeping = True
        self._start_loop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_t.set_target(0.0)
        self._scale.set_target(1.0)
        self._start_loop()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._scale.set_target(0.955)
            pt = event.position()
            self._ripples.append([pt.x(), pt.y(), 0.0, 1.0])
            self._start_loop()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._scale.set_target(1.0)
        self._scale.velocity += 0.65  # Subtle tactile bounce back
        self._start_loop()
        super().mouseReleaseEvent(event)

    def _tick(self) -> None:
        active = False
        active |= self._scale.step(0.016)
        active |= self._hover_t.step(0.016)
        if self._sweeping:
            self._sweep_pos += 0.048 * _MOTION_TIME_SCALE
            if self._sweep_pos > 1.65:
                self._sweeping = False
            else:
                active = True
        alive: list[list[float]] = []
        for rp in self._ripples:
            rp[2] += 0.052 * _MOTION_TIME_SCALE
            rp[3] = max(0.0, 1.0 - rp[2])
            if rp[3] > 0.01:
                alive.append(rp)
                active = True
        self._ripples = alive
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        s = self._scale.value
        cx, cy = self.width() / 2.0, self.height() / 2.0
        p.translate(cx, cy)
        p.scale(s, s)
        p.translate(-cx, -cy)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        rad = rect.height() / 2.0
        clip = QPainterPath()
        clip.addRoundedRect(rect, rad, rad)

        if self._primary:
            c_top = _blend(QColor(tok.primary), QColor("#FFFFFF"), 0.14 + 0.08 * self._hover_t.value)
            c_bot = _blend(QColor(tok.primary), QColor("#000000"), 0.10 - 0.04 * self._hover_t.value)
            fg = QColor(tok.on_primary)
            border_c = _blend(QColor(tok.primary), QColor("#FFFFFF"), 0.25)
        else:
            c_top = _blend(QColor(tok.control_bg), QColor("#FFFFFF"), 0.18 if not tok.is_dark else 0.08)
            c_bot = _blend(QColor(tok.control_bg), QColor(tok.primary), 0.06 * self._hover_t.value)
            fg = QColor(tok.text_primary)
            border_c = _blend(QColor(tok.border_control), QColor(tok.primary), 0.55 * self._hover_t.value)

        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(1.0, c_bot)
        p.fillPath(clip, grad)

        # Diagonal porcelain specular sheen sweep
        if self._sweeping:
            p.save()
            p.setClipPath(clip)
            sx = rect.width() * self._sweep_pos
            sw = rect.width() * 0.36
            sg = QLinearGradient(sx - sw, 0, sx + sw, rect.height())
            peak = 95 if self._primary else (75 if not tok.is_dark else 52)
            sg.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, peak))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(rect, sg)
            p.restore()

        # Click ink/light ripples
        if self._ripples:
            p.save()
            p.setClipPath(clip)
            max_r = math.hypot(rect.width(), rect.height()) * 0.85
            for rx, ry, r_norm, alpha in self._ripples:
                rc = QColor("#FFFFFF") if self._primary else QColor(tok.primary)
                rc.setAlpha(int(alpha * (85 if self._primary else 62)))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rc)
                rad_cur = max(4.0, r_norm * max_r)
                p.drawEllipse(QPointF(rx, ry), rad_cur, rad_cur)
            p.restore()

        p.setPen(QPen(border_c, 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(clip)

        f = QFont(self.font())
        f.setPointSizeF(9.5)
        f.setWeight(QFont.Weight.DemiBold if self._primary else QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self.text())
        p.end()


# ==============================================================================
# Widget 4 (REDESIGNED): Burst Stack Horizontal Live-Scrub Peek & Flat Slide Expand
# ==============================================================================

def _make_flight_sequence_pixmaps(samples: int = 16, w: int = 216, h: int = 168) -> list[QPixmap]:
    """Synthesize a smooth 16-keyframe kingfisher takeoff & flight burst (simulating 128-frame 30fps sampling)."""
    frames: list[QPixmap] = []
    for k in range(samples):
        t = k / max(1, samples - 1)  # 0.0 -> 1.0 across the 128-frame burst
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor(int(20 + 18 * t), int(58 + 26 * t), int(76 + 24 * t)))
        bg.setColorAt(1.0, QColor(int(14 + 12 * t), int(36 + 18 * t), int(48 + 18 * t)))
        p.fillRect(0, 0, w, h, bg)

        # Soft sunrise/bokeh orb drifting subtly as camera pans with the bird
        orb = QRadialGradient(w * (0.78 - 0.32 * t), h * (0.28 + 0.08 * math.sin(t * math.pi)), w * 0.45)
        orb.setColorAt(0.0, QColor(245, 198, 118, 86))
        orb.setColorAt(1.0, QColor(245, 198, 118, 0))
        p.fillRect(0, 0, w, h, orb)

        # Distant reed / water horizon line
        p.setPen(QPen(QColor(210, 232, 238, 65), 2.0))
        p.drawLine(QPointF(0.0, h * 0.80), QPointF(float(w), h * 0.80))

        # Bird position glides smoothly from left-low perch takeoff to right-high flight
        bx = w * (0.26 + 0.48 * t)
        by = h * (0.64 - 0.24 * math.sin(t * math.pi * 0.85))
        wing_phase = math.sin(t * math.tau * 2.2)  # ~2.2 wingbeats across the 128 frames

        # Far wing
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0E7490"))
        far_wing = QPainterPath()
        far_wing.moveTo(bx - 4, by - 4)
        far_wing.quadTo(bx - 22, by - 36 * wing_phase - 14, bx - 36, by - 26 * wing_phase - 4)
        far_wing.quadTo(bx - 16, by - 6, bx - 4, by - 4)
        p.drawPath(far_wing)

        # Body (amber belly + kingfisher teal back)
        p.setBrush(QColor("#D97706"))
        p.drawEllipse(QPointF(bx, by + 2), 18.0, 10.5)
        p.setBrush(QColor("#06B6D4"))
        p.drawEllipse(QPointF(bx - 3, by - 2), 16.0, 8.5)

        # Near wing flapping dynamically
        p.setBrush(QColor("#22D3EE"))
        near_wing = QPainterPath()
        near_wing.moveTo(bx + 2, by - 2)
        near_wing.quadTo(bx - 14, by - 42 * wing_phase - 10, bx - 34, by - 32 * wing_phase + 2)
        near_wing.quadTo(bx - 14, by + 2, bx + 2, by - 2)
        p.drawPath(near_wing)

        # Head + crisp long beak + eye catchlight
        p.setBrush(QColor("#0891B2"))
        p.drawEllipse(QPointF(bx + 15, by - 5), 7.5, 6.8)
        p.setBrush(QColor("#1F2937"))
        beak = QPainterPath()
        beak.moveTo(bx + 21, by - 7)
        beak.lineTo(bx + 36, by - 4)
        beak.lineTo(bx + 21, by - 2)
        beak.closeSubpath()
        p.drawPath(beak)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(bx + 17.5, by - 6.5), 1.6, 1.6)

        p.end()
        frames.append(pm)
    return frames


class BurstFanStackWidget(QWidget):
    """Redesigned Burst Stack supporting both Short Bursts (3 frames, segmented bar) and
    Mega Bursts (128 frames, O(1) 16-keyframe sampling + continuous scrub rail + mouse-wheel ±1 fine step)."""

    def __init__(self, pixmaps: list[QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmaps = pixmaps[:3]
        self._mega_pixmaps = _make_flight_sequence_pixmaps(16)
        self._mega_mode = True
        self._mega_total = 128
        self._mega_frame = 0  # 0 .. 127
        self._expanded = False
        self._scrub_idx = 0
        self._hover_t = SpringValue(0.0, stiffness=170.0, damping=22.0)
        self._expand_t = SpringValue(0.0, stiffness=165.0, damping=22.0)
        self.setFixedSize(370, 162)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_mega_mode(self, enabled: bool) -> None:
        self._mega_mode = bool(enabled)
        self._expanded = False
        self._expand_t.snap(0.0)
        self._scrub_idx = 0
        self._mega_frame = 0
        self.update()

    def _start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover_t.set_target(1.0)
        self._start()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_t.set_target(0.0)
        if not self._expanded:
            self._scrub_idx = 0
            self._mega_frame = 0
        self._start()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._expanded:
            card_left = 131.0
            card_w = 108.0
            rel = (event.position().x() - card_left) / card_w
            if 0.0 <= rel <= 1.0:
                if self._mega_mode:
                    frame = min(self._mega_total - 1, max(0, int(rel * self._mega_total)))
                    if frame != self._mega_frame:
                        self._mega_frame = frame
                        self.update()
                else:
                    idx = min(2, max(0, int(rel * 3)))
                    if idx != self._scrub_idx:
                        self._scrub_idx = idx
                        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._mega_mode and not self._expanded and self._hover_t.target > 0.5:
            dy = event.angleDelta().y()
            if dy != 0:
                step = 1 if dy > 0 else -1
                self._mega_frame = max(0, min(self._mega_total - 1, self._mega_frame + step))
                self.update()
                event.accept()
                return
        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._expanded:
                px = event.position().x()
                if not (126.0 <= px <= 244.0):
                    return
            self._expanded = not self._expanded
            self._expand_t.set_target(1.0 if self._expanded else 0.0)
            self._start()

    def _tick(self) -> None:
        a = self._hover_t.step(0.016)
        b = self._expand_t.step(0.016)
        if not (a or b):
            self._timer.stop()
        self.update()

    def _mega_sample_index(self, frame_0based: int) -> int:
        return min(
            len(self._mega_pixmaps) - 1,
            max(0, int(round(frame_0based * (len(self._mega_pixmaps) - 1) / max(1, self._mega_total - 1)))),
        )

    def _draw_ref_single_card(self, p: QPainter, tok, x: float, y: float, w: float, h: float, pix: QPixmap, name: str, opacity: float) -> None:
        if opacity <= 0.02:
            return
        p.save()
        p.setOpacity(opacity)
        cr = QRectF(x, y, w, h)
        cp = QPainterPath()
        cp.addRoundedRect(cr, 11.0, 11.0)
        p.fillPath(cp, QColor(tok.card_bg))
        ir = QRectF(x + 4.0, y + 4.0, w - 8.0, h - 30.0)
        ic = QPainterPath()
        ic.addRoundedRect(ir, 8.0, 8.0)
        p.save()
        p.setClipPath(ic)
        p.drawPixmap(ir.toRect(), pix)
        p.restore()
        lf = QFont(self.font())
        lf.setPointSizeF(7.4)
        p.setFont(lf)
        p.setPen(QColor(tok.text_muted))
        p.drawText(
            QRectF(x + 4.0, ir.bottom() + 3.0, w - 8.0, 18.0),
            int(Qt.AlignmentFlag.AlignCenter),
            name,
        )
        p.setPen(QPen(QColor(tok.border_card), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(cp)
        p.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        e = max(0.0, min(1.0, self._expand_t.value))
        ht = max(0.0, min(1.0, self._hover_t.value))
        card_w, card_h = 108.0, 118.0
        y = 22.0
        center_x = 131.0

        # Subtle top & bottom grid alignment hairlines proving 100% flush row height
        guide_c = QColor(tok.border_card)
        guide_c.setAlpha(95)
        p.setPen(QPen(guide_c, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(6.0, y), QPointF(self.width() - 6.0, y))
        p.drawLine(QPointF(6.0, y + card_h), QPointF(self.width() - 6.0, y + card_h))

        # Neighboring single-photo reference cards (fade smoothly as burst expands)
        ref_opacity = max(0.0, (1.0 - e * 2.4) * 0.62)
        if ref_opacity > 0.02:
            self._draw_ref_single_card(p, tok, 12.0, y, card_w, card_h, self._pixmaps[1], "邻格单图(等高)", ref_opacity)
            self._draw_ref_single_card(p, tok, 250.0, y, card_w, card_h, self._pixmaps[2], "邻格单图(等高)", ref_opacity)

        if e < 0.05:
            # Strict flush-height inset stacked edges: 3 thin layers for mega burst (128), 2 for short burst (3)
            if self._mega_mode:
                inset_top = 7.5 + 0.5 * ht
                ledges = (
                    (3, 15.0, 0.0, 95),
                    (2, 10.0, 2.5, 140),
                    (1, 5.0, 5.0, 190),
                )
            else:
                inset_top = 6.0 + 1.0 * ht
                ledges = (
                    (2, 12.0, 0.0, 115),
                    (1, 6.0, 3.0 + 0.5 * ht, 175),
                )
            for ledge_i, inset_x, top_off, alpha in ledges:
                lr = QRectF(center_x + inset_x, y + top_off, card_w - inset_x * 2.0, 11.0)
                lc = _blend(QColor(tok.card_bg), QColor(tok.primary), 0.12 + 0.05 * ledge_i)
                lc.setAlpha(alpha)
                p.setBrush(lc)
                p.setPen(QPen(QColor(tok.border_card), 1.0))
                p.drawRoundedRect(lr, 4.5, 4.5)
            p.setBrush(Qt.BrushStyle.NoBrush)

            # Front card starts at y + inset_top and ends at y + card_h (strict bottom flush!)
            front_h = card_h - inset_top
            cr = QRectF(center_x, y + inset_top, card_w, front_h)
            cp = QPainterPath()
            cp.addRoundedRect(cr, 10.0, 10.0)
            p.fillPath(cp, QColor(tok.card_bg))

            ir = QRectF(center_x + 4.0, cr.top() + 4.0, card_w - 8.0, front_h - 28.0)
            ic = QPainterPath()
            ic.addRoundedRect(ir, 7.5, 7.5)
            p.save()
            p.setClipPath(ic)
            if self._mega_mode:
                cur_pm = self._mega_pixmaps[self._mega_sample_index(self._mega_frame)]
            else:
                cur_pm = self._pixmaps[self._scrub_idx]
            p.drawPixmap(ir.toRect(), cur_pm)

            # Live-scrub progress indicator at bottom of thumbnail on hover
            if ht > 0.05:
                scrim = QLinearGradient(0.0, ir.bottom() - 18.0, 0.0, ir.bottom())
                scrim.setColorAt(0.0, QColor(8, 11, 16, 0))
                scrim.setColorAt(1.0, QColor(8, 11, 16, int(170 * ht)))
                p.fillRect(QRectF(ir.left(), ir.bottom() - 18.0, ir.width(), 18.0), scrim)
                p.setPen(Qt.PenStyle.NoPen)
                if self._mega_mode:
                    # Continuous rail + subtle 16-keyframe sample ticks + glowing amber cursor knob
                    rail_x = ir.left() + 8.0
                    rail_w = ir.width() - 16.0
                    rail_y = ir.bottom() - 7.0
                    p.setBrush(QColor(255, 255, 255, int(90 * ht)))
                    p.drawRoundedRect(QRectF(rail_x, rail_y, rail_w, 2.6), 1.3, 1.3)
                    frac = self._mega_frame / max(1.0, float(self._mega_total - 1))
                    fill_w = max(3.0, rail_w * frac)
                    p.setBrush(QColor(253, 230, 138, int(235 * ht)))
                    p.drawRoundedRect(QRectF(rail_x, rail_y, fill_w, 2.6), 1.3, 1.3)
                    # Glowing cursor dot
                    kx = rail_x + rail_w * frac
                    p.setBrush(QColor(253, 230, 138, int(255 * ht)))
                    p.drawEllipse(QPointF(kx, rail_y + 1.3), 3.6, 3.6)
                else:
                    # Discrete 3-segment bar for short bursts
                    seg_gap = 3.0
                    seg_w = (ir.width() - 12.0 - seg_gap * 2.0) / 3.0
                    for s_i in range(3):
                        sx = ir.left() + 6.0 + s_i * (seg_w + seg_gap)
                        sr = QRectF(sx, ir.bottom() - 6.0, seg_w, 3.0)
                        sc = QColor("#FDE68A") if s_i == self._scrub_idx else QColor(255, 255, 255, 115)
                        sc.setAlpha(int(sc.alpha() * ht))
                        p.setBrush(sc)
                        p.drawRoundedRect(sr, 1.5, 1.5)
            p.restore()

            # Top-right badge
            if self._mega_mode:
                badge_txt = f"预览 {self._mega_frame + 1}/128" if ht > 0.35 else "展开 128"
                bw = 68.0 if ht > 0.35 else 54.0
            else:
                badge_txt = f"预览 {self._scrub_idx + 1}/3" if ht > 0.35 else "展开 3"
                bw = 54.0 if ht > 0.35 else 46.0
            bf = QFont(self.font())
            bf.setPointSizeF(7.1)
            bf.setWeight(QFont.Weight.Bold)
            p.setFont(bf)
            br = QRectF(cr.right() - bw - 5.0, cr.top() + 5.0, bw, 18.0)
            bp = QPainterPath()
            bp.addRoundedRect(br, 9.0, 9.0)
            p.fillPath(bp, QColor(42, 30, 10, 238))
            p.setPen(QPen(QColor(245, 158, 11, 220), 1.0))
            p.drawPath(bp)
            p.setPen(QColor("#FDE68A"))
            p.drawText(br, int(Qt.AlignmentFlag.AlignCenter), badge_txt)

            lf = QFont(self.font())
            lf.setPointSizeF(7.4)
            p.setFont(lf)
            p.setPen(QColor(tok.text_secondary))
            fname = f"DSC{8400 + self._mega_frame + 1:04d}.JPG" if self._mega_mode else f"DSC084{self._scrub_idx + 1}.JPG"
            p.drawText(
                QRectF(center_x + 4.0, ir.bottom() + 2.0, card_w - 8.0, 18.0),
                int(Qt.AlignmentFlag.AlignCenter),
                fname,
            )
            p.setPen(QPen(_blend(QColor(tok.border_card), QColor(tok.primary), ht * 0.75), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(cp)

            # Subtle status line under the row when in 128-frame mode
            if self._mega_mode:
                sf = QFont(self.font())
                sf.setPointSizeF(7.2)
                p.setFont(sf)
                p.setPen(QColor(tok.primary if ht > 0.3 else tok.text_muted))
                s_idx = self._mega_sample_index(self._mega_frame) + 1
                info_txt = (
                    f"百张模式：连续滑轨 · 仅预热 16 关键帧 (当前采样 #{s_idx}/16 · 支持滚轮 ±1 微调)"
                    if ht > 0.3
                    else "百张连拍保护：固定 16 帧采样上限 (<2MB) · 连续轨道替代百格刻度"
                )
                p.drawText(QRectF(6.0, y + card_h + 4.0, self.width() - 12.0, 16.0), int(Qt.AlignmentFlag.AlignCenter), info_txt)
        else:
            # Smooth flat horizontal drawer expansion (100% upright & flush height!)
            if self._mega_mode:
                mid_f = max(1, min(self._mega_total - 2, self._mega_frame if self._mega_frame > 0 else 63))
                exp_specs = [
                    (0, self._mega_pixmaps[0], "收起 #1", "DSC8401.JPG"),
                    (1, self._mega_pixmaps[self._mega_sample_index(mid_f)], f"锁定 #{mid_f + 1}", f"DSC{8401 + mid_f:04d}.JPG"),
                    (2, self._mega_pixmaps[-1], "+125 更多", "DSC8528.JPG"),
                ]
            else:
                exp_specs = [
                    (0, self._pixmaps[0], "收起 1/3", "DSC0841.JPG"),
                    (1, self._pixmaps[1], "收起 2/3", "DSC0842.JPG"),
                    (2, self._pixmaps[2], "收起 3/3", "DSC0843.JPG"),
                ]
            for idx in (2, 1, 0):
                _i, pm, b_label, f_name = exp_specs[idx]
                target_x = 12.0 + idx * (card_w + 11.0)
                x = center_x * (1.0 - e) + target_x * e
                cr = QRectF(x, y, card_w, card_h)
                cp = QPainterPath()
                cp.addRoundedRect(cr, 11.0, 11.0)
                p.save()
                p.setOpacity(1.0 if idx == 0 else min(1.0, e * 1.4))
                p.fillPath(cp, QColor(tok.card_bg))
                ir = QRectF(x + 4.0, y + 4.0, card_w - 8.0, card_h - 30.0)
                ic = QPainterPath()
                ic.addRoundedRect(ir, 8.0, 8.0)
                p.save()
                p.setClipPath(ic)
                p.drawPixmap(ir.toRect(), pm)
                p.restore()
                bf = QFont(self.font())
                bf.setPointSizeF(7.1)
                bf.setWeight(QFont.Weight.Bold)
                p.setFont(bf)
                bw = 56.0 if self._mega_mode else 48.0
                br = QRectF(cr.right() - bw - 5.0, cr.top() + 6.0, bw, 18.0)
                bp = QPainterPath()
                bp.addRoundedRect(br, 9.0, 9.0)
                p.fillPath(bp, QColor(10, 34, 52, 234))
                p.setPen(QPen(QColor(56, 189, 248, 205), 1.0))
                p.drawPath(bp)
                p.setPen(QColor("#BAE6FD"))
                p.drawText(br, int(Qt.AlignmentFlag.AlignCenter), b_label)
                lf = QFont(self.font())
                lf.setPointSizeF(7.5)
                p.setFont(lf)
                p.setPen(QColor(tok.text_secondary))
                p.drawText(
                    QRectF(x + 4.0, ir.bottom() + 3.0, card_w - 8.0, 18.0),
                    int(Qt.AlignmentFlag.AlignCenter),
                    f_name,
                )
                p.setPen(QPen(QColor("#38BDF8"), 1.3))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(cp)
                p.restore()
            if self._mega_mode:
                sf = QFont(self.font())
                sf.setPointSizeF(7.2)
                p.setFont(sf)
                p.setPen(QColor("#38BDF8"))
                p.drawText(
                    QRectF(6.0, y + card_h + 4.0, self.width() - 12.0, 16.0),
                    int(Qt.AlignmentFlag.AlignCenter),
                    "展开态由本体 O(1) 虚拟化网格按视口懒加载，128 张同样零卡顿（点击收起）",
                )
        p.end()


# ==============================================================================
# Widget 5 (REDESIGNED): Self-Contained Row Ink-Wash Bloom & Icon Micro-Spring
# ==============================================================================

class FluidSidebarNav(QWidget):
    """Redesigned Sidebar Nav: zero cross-row floating overlay (never glitches on scroll/expand!).
    Each row blooms softly with a Song celadon ink-wash gradient from click point + gentle icon pop."""

    def __init__(self, items: list[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items = items
        self._active = 0
        self._hover = -1
        self._row_h = 36.0
        self._bloom_t = 1.0
        self._bloom_x = 30.0
        self._icon_scale = SpringValue(1.0, stiffness=220.0, damping=18.0)
        self.setFixedHeight(int(len(items) * self._row_h + 12))
        self.setMinimumWidth(220)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _select(self, idx: int, click_x: float) -> None:
        if not (0 <= idx < len(self._items)):
            return
        self._active = idx
        self._bloom_t = 0.0
        self._bloom_x = click_x
        self._icon_scale.snap(1.0)
        self._icon_scale.velocity = 4.5
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _tick(self) -> None:
        active = self._icon_scale.step(0.016)
        if self._bloom_t < 1.0:
            self._bloom_t = min(1.0, self._bloom_t + 0.048 * _MOTION_TIME_SCALE)
            active = True
        if not active:
            self._timer.stop()
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        idx = int((event.position().y() - 6.0) // self._row_h)
        new_h = idx if 0 <= idx < len(self._items) else -1
        if new_h != self._hover:
            self._hover = new_h
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = int((event.position().y() - 6.0) // self._row_h)
            self._select(idx, float(event.position().x()))

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        f = QFont(self.font())
        f.setPointSizeF(9.3)
        fb = QFont(self.font())
        fb.setPointSizeF(8.0)

        for i, (title, cnt) in enumerate(self._items):
            row_r = QRectF(4.0, 6.0 + i * self._row_h + 2.0, self.width() - 8.0, self._row_h - 4.0)
            is_act = i == self._active
            is_hov = i == self._hover

            if is_act:
                clip = QPainterPath()
                clip.addRoundedRect(row_r, 11.0, 11.0)
                p.fillPath(clip, QColor(tok.card_bg if not tok.is_dark else tok.primary_container))

                # Soft Song celadon ink-wash radial bloom expanding gently inside ONLY this row
                if self._bloom_t < 1.0:
                    p.save()
                    p.setClipPath(clip)
                    eased = 1.0 - (1.0 - self._bloom_t) ** 3
                    rad = 24.0 + eased * row_r.width() * 1.15
                    rg = QRadialGradient(QPointF(self._bloom_x, row_r.center().y()), rad)
                    wash = QColor(tok.primary)
                    wash.setAlpha(int((1.0 - eased) * (62 if tok.is_dark else 46)))
                    rg.setColorAt(0.0, wash)
                    rg.setColorAt(1.0, QColor(0, 0, 0, 0))
                    p.fillRect(row_r, rg)
                    p.restore()

                p.setPen(QPen(QColor(tok.border_card), 1.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(clip)
            elif is_hov:
                hc = QColor(tok.control_hover_bg)
                hc.setAlpha(155)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(hc)
                p.drawRoundedRect(row_r, 11.0, 11.0)

            # Row dot/icon with crisp self-contained micro-spring pop on select
            icon_cx = row_r.left() + 14.0
            icon_cy = row_r.center().y()
            sc = self._icon_scale.value if is_act else 1.0
            p.save()
            p.translate(icon_cx, icon_cy)
            p.scale(sc, sc)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(tok.primary if is_act else tok.text_muted))
            p.drawEllipse(QPointF(0.0, 0.0), 3.6 if is_act else 2.6, 3.6 if is_act else 2.6)
            p.restore()

            # Title
            tr = QRectF(row_r.left() + 26.0, row_r.top(), row_r.width() - 80.0, row_r.height())
            f.setWeight(QFont.Weight.DemiBold if is_act else QFont.Weight.Normal)
            p.setFont(f)
            p.setPen(QColor(tok.text_primary if is_act else tok.text_secondary))
            p.drawText(tr, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), title)

            # Count pill
            br = QRectF(row_r.right() - 46.0, row_r.center().y() - 10.0, 38.0, 20.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(tok.primary_container if is_act else tok.control_bg))
            p.drawRoundedRect(br, 10.0, 10.0)
            p.setFont(fb)
            p.setPen(QColor(tok.on_primary_container if is_act else tok.text_muted))
            p.drawText(br, int(Qt.AlignmentFlag.AlignCenter), cnt)
        p.end()


# ==============================================================================
# Widget 6: Dynamic Morphing Toast & Shimmer Progress (灵动形变通知胶囊)
# ==============================================================================

class DynamicMorphToastDemo(QWidget):
    """Dynamic Island-inspired morphing pill that transitions smoothly across idle -> scanning -> success."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = "idle"  # "idle" | "scanning" | "done"
        self._pill_w = SpringValue(168.0, stiffness=240.0, damping=22.0)
        self._pill_h = SpringValue(38.0, stiffness=260.0, damping=22.0)
        self._progress = 0.0
        self._phase = 0.0
        self.setFixedHeight(74)
        self.setMinimumWidth(340)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def trigger_workflow(self) -> None:
        self._state = "scanning"
        self._progress = 0.0
        self._pill_w.set_target(308.0)
        self._pill_h.set_target(52.0)
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def reset_idle(self) -> None:
        self._state = "idle"
        self._pill_w.set_target(168.0)
        self._pill_h.set_target(38.0)
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _tick(self) -> None:
        active = False
        active |= self._pill_w.step(0.016)
        active |= self._pill_h.step(0.016)
        self._phase = (self._phase + 0.05 * _MOTION_TIME_SCALE) % (math.tau)
        if self._state == "scanning":
            self._progress = min(1.0, self._progress + 0.011 * _MOTION_TIME_SCALE)
            active = True
            if self._progress >= 1.0:
                self._state = "done"
                self._pill_w.set_target(242.0)
                self._pill_h.set_target(40.0)
                QTimer.singleShot(2600, self._maybe_return_idle)
        elif self._state == "done":
            active = True
        if not active:
            self._timer.stop()
        self.update()

    def _maybe_return_idle(self) -> None:
        if self._state == "done":
            self.reset_idle()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pw = max(120.0, min(self.width() - 16.0, self._pill_w.value))
        ph = max(32.0, min(self.height() - 12.0, self._pill_h.value))
        rect = QRectF((self.width() - pw) / 2.0, (self.height() - ph) / 2.0, pw, ph)
        rad = ph / 2.0

        # Shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 75 if tok.is_dark else 34))
        p.drawRoundedRect(rect.translated(0, 3.0), rad, rad)

        bg = QColor("#18201E") if tok.is_dark else QColor("#1D2926")
        p.setBrush(bg)
        bd = QColor("#10B981") if self._state == "done" else QColor(255, 255, 255, 55)
        p.setPen(QPen(bd, 1.2))
        p.drawRoundedRect(rect, rad, rad)

        # Breathing dot
        dot_x = rect.left() + 20.0
        dot_y = rect.top() + (18.0 if self._state == "scanning" else ph / 2.0)
        dot_c = QColor("#10B981") if self._state == "done" else (
            QColor("#38BDF8") if self._state == "scanning" else QColor("#94A3B8")
        )
        pulse = 0.5 + 0.5 * math.sin(self._phase * 2.0)
        if self._state != "idle":
            halo = QColor(dot_c)
            halo.setAlpha(int(95 * (1.0 - pulse)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(dot_x, dot_y), 4.5 + 4.5 * pulse, 4.5 + 4.5 * pulse)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_c)
        p.drawEllipse(QPointF(dot_x, dot_y), 4.0, 4.0)

        # Text
        f = QFont(self.font())
        f.setPointSizeF(9.0)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor("#F1F5F2"))
        if self._state == "idle":
            txt = "待命 · 点击下方触发"
            tr = QRectF(rect.left() + 34.0, rect.top(), rect.width() - 44.0, ph)
        elif self._state == "scanning":
            txt = f"离线 AI 识鸟分析中… {int(self._progress * 100)}%"
            tr = QRectF(rect.left() + 34.0, rect.top() + 5.0, rect.width() - 46.0, 24.0)
        else:
            txt = "✓ 识别完成：仙八色鸫 96.4%"
            tr = QRectF(rect.left() + 34.0, rect.top(), rect.width() - 44.0, ph)
        p.drawText(tr, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), txt)

        # Shimmer progress bar inside morphing pill during scanning
        if self._state == "scanning":
            bar_r = QRectF(rect.left() + 18.0, rect.bottom() - 13.0, rect.width() - 36.0, 5.0)
            p.setBrush(QColor(255, 255, 255, 36))
            p.drawRoundedRect(bar_r, 2.5, 2.5)
            fill_w = max(8.0, bar_r.width() * self._progress)
            fill_r = QRectF(bar_r.left(), bar_r.top(), fill_w, bar_r.height())
            fg = QLinearGradient(fill_r.left(), 0, fill_r.right(), 0)
            fg.setColorAt(0.0, QColor("#10B981"))
            fg.setColorAt(1.0, QColor("#38BDF8"))
            p.setBrush(fg)
            p.drawRoundedRect(fill_r, 2.5, 2.5)
        p.end()



# ==============================================================================
# High-Detail Feather Scene Generator (2.5x Hi-Res for Real Optical Magnification)
# ==============================================================================

def _make_hires_feather_bird_pixmap(
    w: int = 800,
    h: int = 520,
    bg_top: str = "#112B2B",
    bg_bot: str = "#1F4B47",
    wing_main: str = "#0EA5C6",
    wing_hi: str = "#38BDF8",
    belly_col: str = "#E08232",
    soft_defocus: bool = False,
) -> QPixmap:
    """Synthesize a crisp hi-res kingfisher with micro-feather barbs & eye catchlight for optical loupe/compare."""
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    grad = QLinearGradient(0, 0, w, h)
    grad.setColorAt(0.0, QColor(bg_top))
    grad.setColorAt(1.0, QColor(bg_bot))
    p.fillRect(0, 0, w, h, grad)

    # Creamy telephoto bokeh orbs
    for bx, by, br, col in (
        (w * 0.18, h * 0.24, w * 0.26, QColor(246, 206, 126, 46)),
        (w * 0.80, h * 0.22, w * 0.30, QColor(125, 211, 252, 34)),
        (w * 0.72, h * 0.74, w * 0.24, QColor(52, 211, 153, 28)),
    ):
        rg = QRadialGradient(bx, by, br)
        rg.setColorAt(0.0, col)
        rg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, rg)

    # Natural mossy branch with fine bark grain
    branch = QPainterPath()
    branch.moveTo(w * 0.05, h * 0.82)
    branch.cubicTo(w * 0.32, h * 0.72, w * 0.65, h * 0.76, w * 0.94, h * 0.70)
    p.setPen(QPen(QColor("#3E342A"), w * 0.032, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(branch)
    p.setPen(QPen(QColor("#6E5D4B"), w * 0.010, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(branch.translated(0.0, -w * 0.008))

    # Bird silhouette coordinates
    cx, cy = w * 0.48, h * 0.50

    # Tail feathers
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0C667E"))
    tail = QPainterPath()
    tail.moveTo(cx - w * 0.11, cy + h * 0.08)
    tail.lineTo(cx - w * 0.25, cy + h * 0.25)
    tail.lineTo(cx - w * 0.19, cy + h * 0.28)
    tail.lineTo(cx - w * 0.06, cy + h * 0.14)
    tail.closeSubpath()
    p.drawPath(tail)

    # Warm rufous belly with soft directional lighting
    belly_g = QLinearGradient(cx - w * 0.05, cy - h * 0.05, cx + w * 0.12, cy + h * 0.22)
    belly_g.setColorAt(0.0, QColor("#F59E42"))
    belly_g.setColorAt(1.0, QColor(belly_col))
    p.setBrush(belly_g)
    p.drawEllipse(QPointF(cx + w * 0.02, cy + h * 0.06), w * 0.135, h * 0.175)

    # White throat patch
    p.setBrush(QColor(246, 243, 235, 235))
    p.drawEllipse(QPointF(cx + w * 0.095, cy - h * 0.025), w * 0.048, h * 0.055)

    # Folded wing cloak with layered feather scallops & micro-barbs (great for 3.5x loupe!)
    wing_path = QPainterPath()
    wing_path.moveTo(cx - w * 0.13, cy + h * 0.11)
    wing_path.cubicTo(cx - w * 0.14, cy - h * 0.12, cx + w * 0.04, cy - h * 0.16, cx + w * 0.10, cy - h * 0.04)
    wing_path.cubicTo(cx + w * 0.08, cy + h * 0.10, cx - w * 0.02, cy + h * 0.17, cx - w * 0.13, cy + h * 0.11)
    wing_g = QLinearGradient(cx - w * 0.12, cy - h * 0.14, cx + w * 0.10, cy + h * 0.16)
    wing_g.setColorAt(0.0, QColor(wing_hi))
    wing_g.setColorAt(0.55, QColor(wing_main))
    wing_g.setColorAt(1.0, QColor("#0B5B70"))
    p.setBrush(wing_g)
    p.drawPath(wing_path)

    # Individual feather barbules & iridescent turquoise spots (razor-sharp detail under magnifier!)
    p.save()
    p.setClipPath(wing_path)
    for row in range(6):
        fy = cy - h * 0.09 + row * (h * 0.042)
        for col_i in range(7):
            fx = cx - w * 0.11 + col_i * (w * 0.032) + (row % 2) * (w * 0.015)
            # Fine feather vane edge
            p.setPen(QPen(QColor(186, 238, 252, 130), max(1.2, w * 0.0022)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(fx - 14, fy - 10, 28, 20), 200 * 16, 140 * 16)
            # Iridescent feather tip highlight
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(165, 243, 252, 145))
            p.drawEllipse(QPointF(fx, fy + 3), max(1.8, w * 0.0036), max(1.1, w * 0.0022))
    # Fine diagonal feather rachis lines
    p.setPen(QPen(QColor(8, 47, 62, 90), max(1.0, w * 0.0016)))
    for k in range(14):
        sx = cx - w * 0.12 + k * (w * 0.016)
        p.drawLine(QPointF(sx, cy - h * 0.14), QPointF(sx - w * 0.05, cy + h * 0.18))
    p.restore()

    # Head & crown with fine barred crown markings
    head_cx, head_cy = cx + w * 0.075, cy - h * 0.135
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(wing_main))
    p.drawEllipse(QPointF(head_cx, head_cy), w * 0.078, h * 0.098)
    for k in range(5):
        p.setBrush(QColor(125, 232, 248, 170))
        p.drawRoundedRect(QRectF(head_cx - w * 0.045 + k * w * 0.016, head_cy - h * 0.072 + k * 2.5, w * 0.010, h * 0.016), 2.0, 2.0)

    # Rufous cheek patch
    p.setBrush(QColor("#E68635"))
    p.drawEllipse(QPointF(head_cx + w * 0.012, head_cy + h * 0.025), w * 0.036, h * 0.028)

    # Sharp dagger beak
    beak = QPainterPath()
    beak.moveTo(head_cx + w * 0.064, head_cy - h * 0.028)
    beak.lineTo(head_cx + w * 0.245, head_cy + h * 0.012)
    beak.lineTo(head_cx + w * 0.062, head_cy + h * 0.032)
    beak.closeSubpath()
    beak_g = QLinearGradient(head_cx + w * 0.06, head_cy - h * 0.03, head_cx + w * 0.24, head_cy + h * 0.03)
    beak_g.setColorAt(0.0, QColor("#1E293B"))
    beak_g.setColorAt(0.55, QColor("#334155"))
    beak_g.setColorAt(1.0, QColor("#0F172A"))
    p.setBrush(beak_g)
    p.drawPath(beak)
    p.setPen(QPen(QColor(255, 255, 255, 95), max(1.2, w * 0.0022)))
    p.drawLine(QPointF(head_cx + w * 0.070, head_cy - h * 0.016), QPointF(head_cx + w * 0.210, head_cy + h * 0.008))

    # Razor-sharp bird eye + iris ring + dual sky catchlights (the ultimate focus test!)
    ex, ey = head_cx + w * 0.036, head_cy - h * 0.012
    er = w * 0.019
    p.setPen(QPen(QColor("#94D8E8"), max(1.4, w * 0.0026)))
    p.setBrush(QColor("#0B0F14"))
    p.drawEllipse(QPointF(ex, ey), er, er)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(ex + er * 0.30, ey - er * 0.30), er * 0.32, er * 0.32)
    p.setBrush(QColor(186, 230, 253, 185))
    p.drawEllipse(QPointF(ex - er * 0.26, ey + er * 0.26), er * 0.14, er * 0.14)

    # Small water droplets sparkling on the branch
    for dx, dy, dr in ((w * 0.28, h * 0.74, 5.0), (w * 0.66, h * 0.73, 4.2), (w * 0.76, h * 0.71, 3.6)):
        p.setBrush(QColor(224, 242, 254, 150))
        p.drawEllipse(QPointF(dx, dy), dr, dr * 0.85)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(dx + dr * 0.25, dy - dr * 0.25), dr * 0.28, dr * 0.28)

    p.end()

    if soft_defocus:
        # Simulate slight front/back focus miss cleanly via fast downscale -> smooth upscale
        small = pm.scaled(w // 6, h // 6, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return small.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pm


# ==============================================================================
# Proposal 1 (NEW): Loupe Physics Canvas (Cursor-Anchored Smooth Zoom + Rubber-Band Pan + 14px Slide Flip)
# ==============================================================================

class LoupePhysicsCanvasDemo(QWidget):
    """Interactive miniature Loupe preview demonstrating:
    - Cursor-anchored spring zoom (1.0x -> 4.0x via mouse wheel, zero stepped jumpiness)
    - Apple Photos-style rubber-band overscroll resistance at photo edges + spring snap-back
    - Subtle 14px horizontal glide + cross-fade (~180ms) on prev/next photo flip
    - 0% idle CPU (timer stops immediately once all springs settle)."""

    def __init__(self, slides: list[tuple[str, str, QPixmap]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slides = slides
        self._idx = 0
        self._prev_idx = -1
        self._flip_t = 1.0  # 0..1 cross-fade + 14px slide
        self._flip_dir = 1  # +1 next (slides from right), -1 prev (slides from left)

        self._zoom = SpringValue(1.0, stiffness=190.0, damping=22.0)
        self._pan_x = SpringValue(0.0, stiffness=200.0, damping=23.0)
        self._pan_y = SpringValue(0.0, stiffness=200.0, damping=23.0)
        self._dragging = False
        self._last_pt = QPointF()
        self._hover_zone = 0  # -1 left edge, +1 right edge, 0 center
        self._clock = QElapsedTimer()
        self.setFixedSize(440, 214)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(14)
        self._timer.timeout.connect(self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def _stage_rect(self) -> QRectF:
        return QRectF(6.0, 6.0, self.width() - 12.0, self.height() - 12.0)

    def _max_pan(self, z: float) -> tuple[float, float]:
        r = self._stage_rect()
        return (max(0.0, (r.width() * (z - 1.0)) / 2.0), max(0.0, (r.height() * (z - 1.0)) / 2.0))

    def step_photo(self, delta: int) -> None:
        self._prev_idx = self._idx
        self._idx = (self._idx + delta) % len(self._slides)
        self._flip_dir = 1 if delta >= 0 else -1
        self._flip_t = 0.0
        # Reset zoom/pan smoothly when switching photo
        self._zoom.set_target(1.0)
        self._pan_x.set_target(0.0)
        self._pan_y.set_target(0.0)
        self._start()

    def reset_view(self) -> None:
        self._zoom.set_target(1.0)
        self._pan_x.set_target(0.0)
        self._pan_y.set_target(0.0)
        self._start()

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        r = self._stage_rect()
        if anchor is None:
            anchor = r.center()
        old_t = self._zoom.target
        new_t = max(1.0, min(4.0, old_t * factor))
        if abs(new_t - old_t) < 0.002:
            return
        # Keep the point under cursor pinned smoothly as zoom changes!
        ratio = new_t / max(0.1, old_t)
        ax = anchor.x() - r.center().x()
        ay = anchor.y() - r.center().y()
        next_px = ax - (ax - self._pan_x.target) * ratio
        next_py = ay - (ay - self._pan_y.target) * ratio
        mx, my = self._max_pan(new_t)
        self._zoom.set_target(new_t)
        self._pan_x.set_target(max(-mx, min(mx, next_px)))
        self._pan_y.set_target(max(-my, min(my, next_py)))
        self._start()

    def wheelEvent(self, event) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy != 0:
            self.zoom_by(1.24 if dy > 0 else 1.0 / 1.24, event.position())
            event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self._zoom.target > 1.15:
            self.reset_view()
        else:
            self.zoom_by(2.4, event.position())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            r = self._stage_rect()
            px = float(event.position().x())
            # Click transparent left/right edge zone when unzoomed to flip photo smoothly
            if self._zoom.target <= 1.05:
                if px <= r.left() + 44.0:
                    self.step_photo(-1)
                    return
                if px >= r.right() - 44.0:
                    self.step_photo(1)
                    return
            self._dragging = True
            self._last_pt = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._start()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        r = self._stage_rect()
        pt = event.position()
        if self._dragging:
            dx = float(pt.x() - self._last_pt.x())
            dy = float(pt.y() - self._last_pt.y())
            self._last_pt = pt
            mx, my = self._max_pan(max(1.0, self._zoom.value))
            # Apple Photos rubber-band resistance beyond photo edges!
            cur_x = self._pan_x.value
            cur_y = self._pan_y.value
            res_x = 0.28 if (cur_x > mx and dx > 0) or (cur_x < -mx and dx < 0) else 1.0
            res_y = 0.28 if (cur_y > my and dy > 0) or (cur_y < -my and dy < 0) else 1.0
            self._pan_x.snap(cur_x + dx * res_x)
            self._pan_y.snap(cur_y + dy * res_y)
            self.update()
            return

        hz = 0
        if self._zoom.target <= 1.05:
            if pt.x() <= r.left() + 46.0:
                hz = -1
            elif pt.x() >= r.right() - 46.0:
                hz = 1
        if hz != self._hover_zone:
            self._hover_zone = hz
            self.setCursor(Qt.CursorShape.PointingHandCursor if hz != 0 else Qt.CursorShape.OpenHandCursor)
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            # Release rubber-band overscroll -> spring back softly to exact photo edge!
            mx, my = self._max_pan(max(1.0, self._zoom.target))
            self._pan_x.set_target(max(-mx, min(mx, self._pan_x.value)))
            self._pan_y.set_target(max(-my, min(my, self._pan_y.value)))
            self._start()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_zone != 0:
            self._hover_zone = 0
            self.update()

    def _tick(self) -> None:
        dt = min(0.025, max(0.004, self._clock.restart() / 1000.0)) * _MOTION_TIME_SCALE
        active = False
        active |= self._zoom.step(dt)
        if not self._dragging:
            active |= self._pan_x.step(dt)
            active |= self._pan_y.step(dt)
        if self._flip_t < 1.0:
            self._flip_t = min(1.0, self._flip_t + 5.4 * dt)  # ~185ms crisp glide
            active = True
        if not active and not self._dragging:
            self._timer.stop()
        self.update()

    def _draw_slide_pixmap(self, p: QPainter, r: QRectF, pix: QPixmap, z: float, px: float, py: float) -> None:
        w = r.width() * z
        h = r.height() * z
        cx = r.center().x() + px
        cy = r.center().y() + py
        dst = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        p.drawPixmap(dst, pix, QRectF(0.0, 0.0, float(pix.width()), float(pix.height())))

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        r = self._stage_rect()
        clip = QPainterPath()
        clip.addRoundedRect(r, 12.0, 12.0)

        p.save()
        p.setClipPath(clip)
        p.fillRect(r, QColor("#0E1418" if tok.is_dark else "#1B2326"))

        z = max(1.0, self._zoom.value)
        px = self._pan_x.value
        py = self._pan_y.value

        # Subtle 14px horizontal glide + cross-fade when switching photos
        if self._flip_t < 1.0 and 0 <= self._prev_idx < len(self._slides):
            eased = 1.0 - (1.0 - self._flip_t) ** 3
            prev_pix = self._slides[self._prev_idx][2]
            cur_pix = self._slides[self._idx][2]
            p.setOpacity(1.0 - eased)
            self._draw_slide_pixmap(p, r, prev_pix, 1.0, -self._flip_dir * 14.0 * eased, 0.0)
            p.setOpacity(eased)
            self._draw_slide_pixmap(p, r, cur_pix, z, px + self._flip_dir * 14.0 * (1.0 - eased), py)
            p.setOpacity(1.0)
        else:
            cur_pix = self._slides[self._idx][2]
            self._draw_slide_pixmap(p, r, cur_pix, z, px, py)

        # Hover edge arrows (matching Windows Photos style already in BirdGalleryStudio)
        if self._hover_zone != 0 and self._zoom.target <= 1.05:
            ax = r.left() + 14.0 if self._hover_zone < 0 else r.right() - 34.0
            ar = QRectF(ax, r.center().y() - 16.0, 20.0, 32.0)
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
            p.setBrush(QColor(12, 18, 20, 185))
            p.drawRoundedRect(ar, 7.0, 7.0)
            p.setPen(QPen(QColor("#F8FAFC"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            cx, cy = ar.center().x(), ar.center().y()
            d = -1.0 if self._hover_zone < 0 else 1.0
            ch = QPainterPath()
            ch.moveTo(cx - d * 2.5, cy - 4.5)
            ch.lineTo(cx + d * 2.5, cy)
            ch.lineTo(cx - d * 2.5, cy + 4.5)
            p.drawPath(ch)

        # Crisp bottom status pill (species + live zoom readout)
        sp_name, exif_str, _pm = self._slides[self._idx]
        badge = QRectF(r.left() + 10.0, r.bottom() - 30.0, r.width() - 20.0, 22.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(10, 16, 18, 178))
        p.drawRoundedRect(badge, 11.0, 11.0)
        bf = QFont(self.font())
        bf.setPointSizeF(7.8)
        bf.setWeight(QFont.Weight.DemiBold)
        p.setFont(bf)
        p.setPen(QColor("#F1F5F9"))
        p.drawText(badge.adjusted(10, 0, -90, 0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), f"{sp_name} · {exif_str}")
        p.setPen(QColor("#6EE7B7" if z > 1.05 else "#CBD5E1"))
        p.drawText(badge.adjusted(0, 0, -10, 0), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), f"{z:.2f}×")
        p.restore()

        p.setPen(QPen(QColor(tok.border_card), 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(clip)
        p.end()


# ==============================================================================
# Proposal 2 (NEW): FLIP Spatial Grid Reflow (删片 / 连拍展开丝滑补位重排)
# ==============================================================================

class FlipGridReflowDemo(QWidget):
    """4x2 miniature photo grid demonstrating true FLIP (First-Last-Invert-Play) spatial reflow:
    - Deleting any card smoothly fades it out while remaining cards glide cleanly into their new slots (~240ms)
    - Expanding/collapsing the burst stack smoothly pushes/pulls neighboring cards without jarring jumps
    - 0% idle CPU after the 240ms OutCubic settle."""

    def __init__(self, pixmaps: list[QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pix_pool = pixmaps
        self._burst_expanded = False
        self._items: list[dict] = []
        self._exiting: list[dict] = []  # fading-out deleted/collapsed cards
        self._hover_id: str = ""
        self._hover_close_id: str = ""
        self._anim_t = 1.0
        self._clock = QElapsedTimer()
        self.setFixedSize(440, 214)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(14)
        self._timer.timeout.connect(self._tick)

        self.reset_grid(animate=False)

    def _slot_rect(self, slot_idx: int) -> QRectF:
        cols = 4
        pad_x, pad_y = 10.0, 10.0
        gap_x, gap_y = 10.0, 10.0
        cw = (self.width() - pad_x * 2.0 - gap_x * (cols - 1)) / cols
        ch = (self.height() - pad_y * 2.0 - gap_y) / 2.0
        row = slot_idx // cols
        col = slot_idx % cols
        return QRectF(pad_x + col * (cw + gap_x), pad_y + row * (ch + gap_y), cw, ch)

    def _build_initial_items(self) -> list[dict]:
        specs = [
            ("p1", "DSC0101", 0, False),
            ("b1", "连拍 3 张", 1, True),
            ("p3", "DSC0105", 2, False),
            ("p4", "DSC0106", 0, False),
            ("p5", "DSC0107", 2, False),
            ("p6", "DSC0108", 1, False),
            ("p7", "DSC0109", 0, False),
            ("p8", "DSC0110", 2, False),
        ]
        out: list[dict] = []
        for idx, (cid, lbl, pi, is_burst) in enumerate(specs):
            r = self._slot_rect(idx)
            out.append({
                "id": cid,
                "label": lbl,
                "pix": self._pix_pool[pi % len(self._pix_pool)],
                "is_burst_head": is_burst,
                "is_burst_child": False,
                "from_r": QRectF(r),
                "to_r": QRectF(r),
                "cur_r": QRectF(r),
                "from_op": 1.0,
                "to_op": 1.0,
            })
        return out

    def _begin_flip(self, old_rects: dict[str, QRectF], spawn_origin: QRectF | None = None) -> None:
        for idx, it in enumerate(self._items):
            target = self._slot_rect(idx)
            it["to_r"] = QRectF(target)
            if it["id"] in old_rects:
                it["from_r"] = QRectF(old_rects[it["id"]])
                it["from_op"] = 1.0
                it["to_op"] = 1.0
            else:
                it["from_r"] = QRectF(spawn_origin if spawn_origin is not None else target.adjusted(10, 10, -10, -10))
                it["from_op"] = 0.0
                it["to_op"] = 1.0
        self._anim_t = 0.0
        self._clock.start()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def reset_grid(self, animate: bool = True) -> None:
        old_rects = {it["id"]: QRectF(it["cur_r"]) for it in self._items} if animate else {}
        self._burst_expanded = False
        self._exiting = []
        self._items = self._build_initial_items()
        if animate:
            self._begin_flip(old_rects)
        else:
            self._anim_t = 1.0
            self.update()

    def delete_item(self, item_id: str) -> None:
        if len(self._items) <= 2:
            return
        old_rects = {it["id"]: QRectF(it["cur_r"]) for it in self._items}
        kept: list[dict] = []
        self._exiting = []
        for it in self._items:
            if it["id"] == item_id:
                ex = dict(it)
                ex["from_r"] = QRectF(it["cur_r"])
                ex["to_r"] = QRectF(it["cur_r"]).adjusted(14, 14, -14, -14)
                self._exiting.append(ex)
            else:
                kept.append(it)
        self._items = kept
        self._begin_flip(old_rects)

    def toggle_burst_expand(self) -> None:
        old_rects = {it["id"]: QRectF(it["cur_r"]) for it in self._items}
        head_idx = next((i for i, it in enumerate(self._items) if it["id"] == "b1"), -1)
        if head_idx < 0:
            self.reset_grid(animate=True)
            return
        head_r = QRectF(self._items[head_idx]["cur_r"])
        self._exiting = []
        if not self._burst_expanded:
            self._burst_expanded = True
            self._items[head_idx]["label"] = "收起 1/3"
            c2 = {
                "id": "b2",
                "label": "连拍 2/3",
                "pix": self._pix_pool[0],
                "is_burst_head": False,
                "is_burst_child": True,
                "from_r": QRectF(head_r),
                "to_r": QRectF(head_r),
                "cur_r": QRectF(head_r),
                "from_op": 0.0,
                "to_op": 1.0,
            }
            c3 = {
                "id": "b3",
                "label": "连拍 3/3",
                "pix": self._pix_pool[2],
                "is_burst_head": False,
                "is_burst_child": True,
                "from_r": QRectF(head_r),
                "to_r": QRectF(head_r),
                "cur_r": QRectF(head_r),
                "from_op": 0.0,
                "to_op": 1.0,
            }
            # Insert burst frames right after head and cap visible demo grid at 8 slots
            self._items[head_idx + 1 : head_idx + 1] = [c2, c3]
            self._items = self._items[:8]
            self._begin_flip(old_rects, spawn_origin=head_r)
        else:
            self._burst_expanded = False
            self._items[head_idx]["label"] = "连拍 3 张"
            kept: list[dict] = []
            for it in self._items:
                if it["id"] in ("b2", "b3"):
                    ex = dict(it)
                    ex["from_r"] = QRectF(it["cur_r"])
                    ex["to_r"] = QRectF(head_r)
                    self._exiting.append(ex)
                else:
                    kept.append(it)
            self._items = kept
            self._begin_flip(old_rects)

    def _close_btn_rect(self, r: QRectF) -> QRectF:
        return QRectF(r.right() - 20.0, r.top() + 4.0, 16.0, 16.0)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pt = event.position()
        hid, hcid = "", ""
        for it in self._items:
            if it["cur_r"].contains(pt):
                hid = it["id"]
                if not it["is_burst_head"] and not it["is_burst_child"] and self._close_btn_rect(it["cur_r"]).contains(pt):
                    hcid = it["id"]
                break
        if hid != self._hover_id or hcid != self._hover_close_id:
            self._hover_id = hid
            self._hover_close_id = hcid
            self.setCursor(Qt.CursorShape.PointingHandCursor if (hcid or hid == "b1") else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_id or self._hover_close_id:
            self._hover_id = ""
            self._hover_close_id = ""
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position()
            for it in self._items:
                if it["cur_r"].contains(pt):
                    if it["id"] == "b1":
                        self.toggle_burst_expand()
                        return
                    if not it["is_burst_child"] and self._close_btn_rect(it["cur_r"]).contains(pt):
                        self.delete_item(it["id"])
                        return
                    # Clicking any normal card also deletes it smoothly if user clicks directly on card in demo
                    if not it["is_burst_child"]:
                        self.delete_item(it["id"])
                        return

    def _tick(self) -> None:
        dt = min(0.025, max(0.004, self._clock.restart() / 1000.0)) * _MOTION_TIME_SCALE
        self._anim_t = min(1.0, self._anim_t + 4.1 * dt)  # ~245ms crisp FLIP reflow
        e = 1.0 - (1.0 - self._anim_t) ** 3
        for it in self._items:
            fr, tr = it["from_r"], it["to_r"]
            it["cur_r"] = QRectF(
                fr.x() + (tr.x() - fr.x()) * e,
                fr.y() + (tr.y() - fr.y()) * e,
                fr.width() + (tr.width() - fr.width()) * e,
                fr.height() + (tr.height() - fr.height()) * e,
            )
        if self._anim_t >= 1.0:
            self._exiting = []
            self._timer.stop()
        self.update()

    def _draw_card(self, p: QPainter, tok, it: dict, r: QRectF, opacity: float) -> None:
        if opacity <= 0.02 or r.width() < 8 or r.height() < 8:
            return
        p.save()
        p.setOpacity(opacity)
        is_burst_col = it["is_burst_head"] and not self._burst_expanded
        is_burst_exp = (it["is_burst_head"] and self._burst_expanded) or it["is_burst_child"]

        top_off = 5.0 if is_burst_col else 0.0
        if is_burst_col:
            for inset, ty, al in ((10.0, 0.0, 115), (5.0, 2.5, 175)):
                lc = _blend(QColor(tok.card_bg), QColor(tok.primary), 0.18)
                lc.setAlpha(al)
                p.setBrush(lc)
                p.setPen(QPen(QColor(tok.border_card), 0.9))
                p.drawRoundedRect(QRectF(r.left() + inset, r.top() + ty, r.width() - inset * 2.0, 8.0), 3.5, 3.5)
            p.setBrush(Qt.BrushStyle.NoBrush)

        cr = QRectF(r.left(), r.top() + top_off, r.width(), r.height() - top_off)
        cp = QPainterPath()
        cp.addRoundedRect(cr, 9.0, 9.0)
        p.fillPath(cp, QColor(tok.card_bg))

        ir = QRectF(cr.left() + 3.0, cr.top() + 3.0, cr.width() - 6.0, cr.height() - 22.0)
        ic = QPainterPath()
        ic.addRoundedRect(ir, 6.5, 6.5)
        p.save()
        p.setClipPath(ic)
        p.drawPixmap(ir.toRect(), it["pix"])
        p.restore()

        lf = QFont(self.font())
        lf.setPointSizeF(7.2)
        p.setFont(lf)
        p.setPen(QColor("#0284C7" if is_burst_exp else tok.text_secondary))
        p.drawText(QRectF(cr.left() + 3.0, ir.bottom() + 1.0, cr.width() - 6.0, 16.0), int(Qt.AlignmentFlag.AlignCenter), it["label"])

        if is_burst_col or is_burst_exp:
            br = QRectF(cr.right() - 40.0, cr.top() + 5.0, 35.0, 15.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(42, 30, 10, 232) if is_burst_col else QColor(10, 34, 52, 232))
            p.drawRoundedRect(br, 7.5, 7.5)
            bf = QFont(self.font())
            bf.setPointSizeF(6.5)
            bf.setWeight(QFont.Weight.Bold)
            p.setFont(bf)
            p.setPen(QColor("#FDE68A" if is_burst_col else "#BAE6FD"))
            p.drawText(br, int(Qt.AlignmentFlag.AlignCenter), "展开 3" if is_burst_col else "连拍")
        elif it["id"] == self._hover_id:
            cbr = self._close_btn_rect(r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(220, 38, 38, 225) if it["id"] == self._hover_close_id else QColor(15, 23, 42, 185))
            p.drawEllipse(cbr)
            p.setPen(QPen(QColor("#FFFFFF"), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cbr.center().x() - 3.0, cbr.center().y() - 3.0), QPointF(cbr.center().x() + 3.0, cbr.center().y() + 3.0))
            p.drawLine(QPointF(cbr.center().x() + 3.0, cbr.center().y() - 3.0), QPointF(cbr.center().x() - 3.0, cbr.center().y() + 3.0))

        rim = QColor("#38BDF8") if is_burst_exp else _blend(QColor(tok.border_card), QColor(tok.primary), 0.7 if it["id"] == self._hover_id else 0.0)
        p.setPen(QPen(rim, 1.4 if is_burst_exp else 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(cp)
        p.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        e = 1.0 - (1.0 - self._anim_t) ** 3
        for ex in self._exiting:
            fr, tr = ex["from_r"], ex["to_r"]
            rr = QRectF(
                fr.x() + (tr.x() - fr.x()) * e,
                fr.y() + (tr.y() - fr.y()) * e,
                fr.width() + (tr.width() - fr.width()) * e,
                fr.height() + (tr.height() - fr.height()) * e,
            )
            self._draw_card(p, tok, ex, rr, 1.0 - e)

        for it in self._items:
            op = it["from_op"] + (it["to_op"] - it["from_op"]) * e
            self._draw_card(p, tok, it, it["cur_r"], op)
        p.end()


# ==============================================================================
# Proposal 3 (NEW): Field Guide Diagonal Ripple Entrance (图鉴切换省份波纹错峰入场)
# ==============================================================================

class FieldGuideRippleDemo(QWidget):
    """4x2 miniature Field Guide grid demonstrating restrained diagonal ripple entrance:
    switching province/filter fades & lifts visible cards by 7px with 18ms per-diagonal stagger (<260ms total),
    plus smooth cross-faded region seal header; 0% idle CPU."""

    def __init__(self, pixmaps: list[QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pix_pool = pixmaps
        self._regions = {
            "全国图鉴": ("全国中国鸟种 · 已点亮 328 / 1508", [
                ("普通翠鸟", True, 0), ("仙八色鸫", True, 1), ("红胁蓝尾鸲", True, 2), ("栗喉蜂虎", True, 0),
                ("北长尾山雀", True, 2), ("夜鹭", True, 1), ("黑脸琵鹭", False, 0), ("朱鹮", False, 1),
            ]),
            "福建": ("福建省地区图鉴 · 已点亮 142 / 592", [
                ("黑脸琵鹭", True, 0), ("仙八色鸫", True, 1), ("蓝喉蜂虎", True, 2), ("黄腹角雉", True, 1),
                ("普通翠鸟", True, 0), ("白腹凤鹛", True, 2), ("勺嘴鹬", False, 0), ("中华凤头燕鸥", False, 2),
            ]),
            "云南": ("云南省地区图鉴 · 已点亮 216 / 945", [
                ("双角犀鸟", True, 1), ("绿孔雀", True, 0), ("火尾太阳鸟", True, 2), ("蓝喉拟啄木鸟", True, 1),
                ("红嘴相思鸟", True, 0), ("白腹锦鸡", True, 2), ("红胸角雉", False, 1), ("灰孔雀雉", False, 0),
            ]),
        }
        self._cur_key = "全国图鉴"
        self._elapsed_s = 1.0  # >= 0.45 -> fully settled
        self._clock = QElapsedTimer()
        self.setFixedSize(440, 210)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(14)
        self._timer.timeout.connect(self._tick)

    def switch_region(self, key: str) -> None:
        if key not in self._regions:
            return
        self._cur_key = key
        self._elapsed_s = 0.0
        self._clock.start()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _tick(self) -> None:
        dt = min(0.025, max(0.004, self._clock.restart() / 1000.0)) * _MOTION_TIME_SCALE
        self._elapsed_s += dt
        # Max stagger = (3 + 1) * 0.022 = 0.088s + 0.19s fade/lift = ~0.28s total!
        if self._elapsed_s >= 0.30:
            self._elapsed_s = 1.0
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        hdr_txt, cards = self._regions[self._cur_key]

        # Subtle cross-fading region header bar
        hdr_t = min(1.0, self._elapsed_s / 0.16)
        hdr_e = 1.0 - (1.0 - hdr_t) ** 3
        p.save()
        p.setOpacity(0.25 + 0.75 * hdr_e)
        hf = QFont(self.font())
        hf.setPointSizeF(8.4)
        hf.setWeight(QFont.Weight.DemiBold)
        p.setFont(hf)
        p.setPen(QColor(tok.primary))
        p.drawText(
            QRectF(10.0, 2.0 + (1.0 - hdr_e) * 4.0, self.width() - 20.0, 20.0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            hdr_txt,
        )
        p.restore()

        cols = 4
        pad_x, top_y = 10.0, 26.0
        gap_x, gap_y = 9.0, 9.0
        cw = (self.width() - pad_x * 2.0 - gap_x * (cols - 1)) / cols
        ch = (self.height() - top_y - 8.0 - gap_y) / 2.0

        nf = QFont(self.font())
        nf.setPointSizeF(7.3)
        for idx, (sp_name, is_lit, pi) in enumerate(cards):
            row = idx // cols
            col = idx % cols
            # Diagonal wave delay: 18ms per (col + row) step -> max 72ms stagger, total < 260ms!
            delay_s = (col + row) * 0.018
            local_t = max(0.0, min(1.0, (self._elapsed_s - delay_s) / 0.185))
            eased = 1.0 - (1.0 - local_t) ** 3

            if eased <= 0.01:
                continue

            dy = (1.0 - eased) * 7.0
            r = QRectF(pad_x + col * (cw + gap_x), top_y + row * (ch + gap_y) + dy, cw, ch)
            cp = QPainterPath()
            cp.addRoundedRect(r, 9.0, 9.0)

            p.save()
            p.setOpacity(eased)
            p.fillPath(cp, QColor(tok.card_bg))

            ir = QRectF(r.left() + 3.0, r.top() + 3.0, r.width() - 6.0, r.height() - 21.0)
            ic = QPainterPath()
            ic.addRoundedRect(ir, 6.5, 6.5)
            p.save()
            p.setClipPath(ic)
            if not is_lit:
                p.setOpacity(eased * 0.28)
            p.drawPixmap(ir.toRect(), self._pix_pool[pi % len(self._pix_pool)])
            p.restore()

            p.setFont(nf)
            p.setPen(QColor(tok.text_primary if is_lit else tok.text_muted))
            p.drawText(QRectF(r.left() + 3.0, ir.bottom() + 1.0, r.width() - 6.0, 16.0), int(Qt.AlignmentFlag.AlignCenter), sp_name)

            p.setPen(QPen(QColor(tok.primary if is_lit else tok.border_card), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(cp)
            p.restore()
        p.end()


# ==============================================================================
# Main Motion Lab Showcase Window (3 New Practical Proposals + 5 Kept Favorites)
# ==============================================================================

class MotionLabWindow(QMainWindow):
    """Curated PySide6 Motion UI Sandbox: 3 new practical workflow effects + 5 proven installed favorites."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("鸟羽集 · 动效 UI 控件测试工坊（实用流畅精选版）")
        self.resize(1260, 840)
        self.setMinimumSize(1040, 700)

        self._skin = "nordic"
        self._mode = "light"
        self._favorite_checks: list[tuple[str, QCheckBox]] = []

        self._pix_kingfisher = _make_sample_bird_pixmap(320, 220, "#173D38", "#2E6A60", "#22B8CF", "#E08B3C")
        self._pix_pitta = _make_sample_bird_pixmap(320, 220, "#1B3F2E", "#2F6B4E", "#38BDF8", "#D97736")
        self._pix_bluetail = _make_sample_bird_pixmap(320, 220, "#1D2C48", "#35537A", "#60A5FA", "#E07A38")

        self._hires_kf = _make_hires_feather_bird_pixmap(800, 420, soft_defocus=False)
        self._hires_pitta = _make_hires_feather_bird_pixmap(
            800, 420, bg_top="#163024", bg_bot="#285840", wing_main="#10B981", wing_hi="#34D399", belly_col="#E09F3E"
        )
        self._hires_bluetail = _make_hires_feather_bird_pixmap(
            800, 420, bg_top="#162238", bg_bot="#294066", wing_main="#3B82F6", wing_hi="#60A5FA", belly_col="#EA7A38"
        )

        self._build_ui()
        self._apply_theme(self._skin, self._mode)

    def _build_ui(self) -> None:
        root = QWidget()
        root_lay = QVBoxLayout(root)
        root_lay.setContentsMargins(16, 14, 16, 12)
        root_lay.setSpacing(12)
        self.setCentralWidget(root)

        # ---- Top Control Bar ----
        header = QFrame()
        header.setObjectName("GuideHeroBanner")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(12)

        self._lbl_logo = QLabel()
        self._lbl_logo.setFixedSize(36, 36)
        self._lbl_logo.setPixmap(render_brand_logo_pixmap(36))
        hl.addWidget(self._lbl_logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t_lbl = QLabel("鸟羽集 · 动效 UI 控件测试工坊")
        t_lbl.setStyleSheet("font-size: 16px; font-weight: 700; background: transparent;")
        s_lbl = QLabel("顶部 3 个为全新实用交互提案（看图物理变焦 · 网格 FLIP 补位 · 图鉴波纹入场）· 下方为已实装 5 项动效")
        s_lbl.setObjectName("MutedHintLabel")
        title_col.addWidget(t_lbl)
        title_col.addWidget(s_lbl)
        hl.addLayout(title_col, 1)

        spd_lbl = QLabel("动效节奏:")
        spd_lbl.setObjectName("MutedHintLabel")
        hl.addWidget(spd_lbl)
        self._spd_btns: dict[float, QPushButton] = {}
        for scale, label in ((1.25, "干脆"), (1.0, "标准"), (0.45, "慢镜细品")):
            b = QPushButton(label)
            b.setObjectName("ThemeChoiceBtn")
            b.setCheckable(True)
            b.setChecked(scale == 1.0)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, sc=scale: self._set_speed(sc))
            self._spd_btns[scale] = b
            hl.addWidget(b)

        pal_lbl = QLabel("配色:")
        pal_lbl.setObjectName("MutedHintLabel")
        hl.addWidget(pal_lbl)
        self._theme_btns: dict[tuple[str, str], QPushButton] = {}
        for sk, md in THEME_CYCLE_ORDER:
            tb = QPushButton(get_theme_display_name(sk, md).split("·")[0].strip())
            tb.setObjectName("ThemeChoiceBtn")
            tb.setCheckable(True)
            tb.setChecked((sk, md) == (self._skin, self._mode))
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _c=False, s=sk, m=md: self._apply_theme(s, m))
            self._theme_btns[(sk, md)] = tb
            hl.addWidget(tb)

        root_lay.addWidget(header)

        # ---- Scrollable 2-Column Symmetrical 8-Card Grid ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(2, 2, 6, 8)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)

        # ---- Proposal 1: Loupe Physics Canvas ----
        p1_body = QVBoxLayout()
        p1_body.setSpacing(6)
        self._loupe_phys_demo = LoupePhysicsCanvasDemo([
            ("普通翠鸟", "600mm · f/6.3 · 1/2500s", self._hires_kf),
            ("仙八色鸫", "600mm · f/5.6 · 1/1600s", self._hires_pitta),
            ("红胁蓝尾鸲", "600mm · f/6.3 · 1/2000s", self._hires_bluetail),
        ])
        p1_body.addWidget(self._loupe_phys_demo, 0, Qt.AlignmentFlag.AlignCenter)
        p1_ctrl = QHBoxLayout()
        p1_ctrl.setSpacing(6)
        p1_ctrl.addStretch(1)
        for lbl, fn in (
            ("← 上一张", lambda: self._loupe_phys_demo.step_photo(-1)),
            ("下一张 →", lambda: self._loupe_phys_demo.step_photo(1)),
            ("放大 2.4×", lambda: self._loupe_phys_demo.zoom_by(2.4)),
            ("复位 1.0×", self._loupe_phys_demo.reset_view),
        ):
            pb = QPushButton(lbl)
            pb.setObjectName("SubtlePillButton")
            pb.setFixedHeight(25)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.clicked.connect(fn)
            p1_ctrl.addWidget(pb)
        p1_ctrl.addStretch(1)
        p1_body.addLayout(p1_ctrl)
        p1_hint = QLabel("滚轮以光标为锚点平滑变焦；放大后拖到边缘感受橡皮筋阻尼回弹；点左右边微滑翻片")
        p1_hint.setObjectName("MutedHintLabel")
        p1_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        p1_body.addWidget(p1_hint)
        grid.addWidget(
            self._wrap_demo_card("✨ 方案 1 · 看图画布：阻尼变焦 + 橡皮筋回弹 + 微滑翻片", "对应单图看图主画布；纯坐标变换零重解码，丝滑跟手且静止 0% CPU", p1_body),
            0,
            0,
        )

        # ---- Proposal 2: FLIP Grid Spatial Reflow ----
        p2_body = QVBoxLayout()
        p2_body.setSpacing(6)
        self._flip_demo = FlipGridReflowDemo([self._pix_kingfisher, self._pix_pitta, self._pix_bluetail])
        p2_body.addWidget(self._flip_demo, 0, Qt.AlignmentFlag.AlignCenter)
        p2_ctrl = QHBoxLayout()
        p2_ctrl.setSpacing(6)
        p2_ctrl.addStretch(1)
        b_exp = QPushButton("展开 / 收起连拍（看补位）")
        b_exp.setObjectName("SubtlePillButton")
        b_exp.setFixedHeight(25)
        b_exp.setCursor(Qt.CursorShape.PointingHandCursor)
        b_exp.clicked.connect(self._flip_demo.toggle_burst_expand)
        b_rst_g = QPushButton("重置 8 张照片")
        b_rst_g.setObjectName("SubtlePillButton")
        b_rst_g.setFixedHeight(25)
        b_rst_g.setCursor(Qt.CursorShape.PointingHandCursor)
        b_rst_g.clicked.connect(lambda: self._flip_demo.reset_grid(animate=True))
        p2_ctrl.addWidget(b_exp)
        p2_ctrl.addWidget(b_rst_g)
        p2_ctrl.addStretch(1)
        p2_body.addLayout(p2_ctrl)
        p2_hint = QLabel("直接点击任意普通照片模拟删片，或点击「连拍 3 张」感受其余卡片 240ms 丝滑补位不迷路")
        p2_hint.setObjectName("MutedHintLabel")
        p2_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        p2_body.addWidget(p2_hint)
        grid.addWidget(
            self._wrap_demo_card("✨ 方案 2 · 网格：删片与连拍展开 FLIP 丝滑补位", "对应照片网格删除/收展连拍；只算当前视口可见格，播完即交还原生虚拟列表", p2_body),
            0,
            1,
        )

        # ---- Proposal 3: Field Guide Diagonal Ripple Entrance ----
        p3_body = QVBoxLayout()
        p3_body.setSpacing(6)
        p3_sw = QHBoxLayout()
        p3_sw.setSpacing(6)
        p3_sw.addStretch(1)
        self._guide_demo = FieldGuideRippleDemo([self._pix_kingfisher, self._pix_pitta, self._pix_bluetail])
        guide_btns: list[QPushButton] = []

        def _pick_region(k: str) -> None:
            for gb in guide_btns:
                gb.setChecked(gb.property("rkey") == k)
            self._guide_demo.switch_region(k)

        for rk, rlbl in (("全国图鉴", "全国 · 1508种"), ("福建", "福建 · 592种"), ("云南", "云南 · 945种")):
            gb = QPushButton(rlbl)
            gb.setObjectName("SubtlePillButton")
            gb.setCheckable(True)
            gb.setChecked(rk == "全国图鉴")
            gb.setProperty("rkey", rk)
            gb.setFixedHeight(25)
            gb.setCursor(Qt.CursorShape.PointingHandCursor)
            gb.clicked.connect(lambda _c=False, key=rk: _pick_region(key))
            guide_btns.append(gb)
            p3_sw.addWidget(gb)
        p3_sw.addStretch(1)
        p3_body.addLayout(p3_sw)
        p3_body.addWidget(self._guide_demo, 0, Qt.AlignmentFlag.AlignCenter)
        p3_hint = QLabel("点击上方切换地区，体验从左上到右下 18ms 轻柔错峰波纹入场（总时长 <260ms，绝不拖沓）")
        p3_hint.setObjectName("MutedHintLabel")
        p3_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        p3_body.addWidget(p3_hint)
        grid.addWidget(
            self._wrap_demo_card("✨ 方案 3 · 鸟种图鉴：切换省份/分类波纹错峰入场", "对应鸟种图鉴筛选与地图点省进入；仅作用于当前屏可见卡片，静止 0% CPU", p3_body),
            1,
            0,
        )

        # ---- Kept Favorite ④: Mega Burst Stack ----
        c4_body = QVBoxLayout()
        c4_body.setSpacing(4)
        c4_sw = QHBoxLayout()
        c4_sw.setSpacing(6)
        c4_sw.addStretch(1)
        b_short = QPushButton("3 张短连拍（分段刻度）")
        b_short.setCheckable(True)
        b_short.setObjectName("SubtlePillButton")
        b_short.setFixedHeight(24)
        b_mega = QPushButton("128 张超长连拍（连续滑轨 + 滚轮微调）")
        b_mega.setCheckable(True)
        b_mega.setChecked(True)
        b_mega.setObjectName("SubtlePillButton")
        b_mega.setFixedHeight(24)
        c4_sw.addWidget(b_short)
        c4_sw.addWidget(b_mega)
        c4_sw.addStretch(1)
        c4_body.addLayout(c4_sw)

        self._burst_demo = BurstFanStackWidget([self._pix_kingfisher, self._pix_pitta, self._pix_bluetail])
        c4_body.addWidget(self._burst_demo, 0, Qt.AlignmentFlag.AlignCenter)

        def _set_burst_demo_mode(mega: bool) -> None:
            b_mega.setChecked(mega)
            b_short.setChecked(not mega)
            self._burst_demo.set_mega_mode(mega)

        b_short.clicked.connect(lambda: _set_burst_demo_mode(False))
        b_mega.clicked.connect(lambda: _set_burst_demo_mode(True))

        grid.addWidget(
            self._wrap_demo_card("④ 百张超长连拍 + 等高内嵌叠边（已实装）", "短连拍用分段刻度；超过 12 张自动切换连续滑轨、16 帧恒定采样与滚轮微调", c4_body),
            1,
            1,
        )

        # ---- Kept Favorite ⑤: Sidebar Row Ink-Wash Bloom ----
        c5_body = QVBoxLayout()
        self._nav_demo = FluidSidebarNav([
            ("全部照片", "1,248"),
            ("待入仓照片", "36"),
            ("按鸟种查看 · 翠鸟科", "84"),
            ("观鸟足迹 · 福州森林公园", "129"),
        ])
        c5_body.addWidget(self._nav_demo)
        grid.addWidget(
            self._wrap_demo_card("⑤ 侧栏行内淡墨晕染 + 图标轻弹（已实装）", "零跨行浮层零滚动错位；点击从落点柔和晕开青瓷淡墨", c5_body),
            2,
            0,
        )

        # ---- Kept Favorite ①: Spring Sliding Segmented Capsule ----
        c1_body = QVBoxLayout()
        c1_body.setSpacing(10)
        self._seg_demo = SpringSegmentedCapsule(["网格照片墙", "单图看图", "鸟种图鉴"])
        self._seg_status = QLabel("当前选中：网格照片墙（点击任意页签体验弹簧滑块与微拉伸惯性）")
        self._seg_status.setObjectName("MutedHintLabel")
        self._seg_demo.currentIndexChanged.connect(
            lambda i: self._seg_status.setText(f"当前选中：{['网格照片墙', '单图看图', '鸟种图鉴'][i]}（阻尼回弹已触发）")
        )
        c1_body.addWidget(self._seg_demo)
        c1_body.addWidget(self._seg_status)
        grid.addWidget(
            self._wrap_demo_card("① 弹性滑块分段胶囊（已实装）", "对应顶栏「网格 / 看图 / 图鉴」与设置切换", c1_body),
            2,
            1,
        )

        # ---- Kept Favorite ②: Tactile Spring Buttons + Sweep + Ripple ----
        c2_body = QVBoxLayout()
        c2_body.setSpacing(10)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        b_pri = TactileMotionButton("导入照片目录", primary=True)
        b_ai = TactileMotionButton("离线 AI 识鸟", primary=True)
        b_sec = TactileMotionButton("导出观鸟记录", primary=False)
        btn_row.addWidget(b_pri)
        btn_row.addWidget(b_ai)
        btn_row.addWidget(b_sec)
        c2_body.addLayout(btn_row)
        c2_hint = QLabel("悬停触发宋瓷斜向流光扫过，按下有 0.955× 弹性压感与点击点墨晕涟漪")
        c2_hint.setObjectName("MutedHintLabel")
        c2_body.addWidget(c2_hint)
        grid.addWidget(
            self._wrap_demo_card("② 压感回弹 + 流光涟漪按钮（已实装）", "对应全局主操作按钮与工具栏次级按钮", c2_body),
            3,
            0,
        )

        # ---- Kept Favorite ⑥: Dynamic Morphing Toast ----
        c6_body = QVBoxLayout()
        c6_body.setSpacing(8)
        self._toast_demo = DynamicMorphToastDemo()
        c6_body.addWidget(self._toast_demo)
        t_row = QHBoxLayout()
        t_row.addStretch(1)
        b_run = TactileMotionButton("模拟 AI 识鸟通知", primary=True)
        b_run.setFixedHeight(32)
        b_run.clicked.connect(self._toast_demo.trigger_workflow)
        b_rst = TactileMotionButton("重置待命", primary=False)
        b_rst.setFixedHeight(32)
        b_rst.setMinimumWidth(92)
        b_rst.clicked.connect(self._toast_demo.reset_idle)
        t_row.addWidget(b_run)
        t_row.addWidget(b_rst)
        t_row.addStretch(1)
        c6_body.addLayout(t_row)
        grid.addWidget(
            self._wrap_demo_card("⑥ 灵动形变悬浮通知与流光进度（已实装）", "对应底部 FloatingToast（入仓、识别、导入进度实时形变）", c6_body),
            3,
            1,
        )

        scroll.setWidget(body)
        root_lay.addWidget(scroll, 1)

        # ---- Bottom Selection Summary Footer ----
        footer = QFrame()
        footer.setObjectName("InspectorCard")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 8, 14, 8)
        self._lbl_summary = QLabel("已勾选想要接入鸟羽集的动效：暂未勾选（勾选卡片右上角复选框即可汇总）")
        self._lbl_summary.setObjectName("SecondaryBodyLabel")
        fl.addWidget(self._lbl_summary, 1)

        self._lbl_perf = QLabel("性能护栏：全控件静止即停表（0% Idle CPU）")
        self._lbl_perf.setObjectName("MutedHintLabel")
        fl.addWidget(self._lbl_perf)
        root_lay.addWidget(footer)

    def _wrap_demo_card(self, title: str, subtitle: str, content_layout) -> QFrame:
        card = QFrame()
        card.setObjectName("InspectorCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        vl = QVBoxLayout(card)
        vl.setContentsMargins(14, 12, 14, 14)
        vl.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        t_box = QVBoxLayout()
        t_box.setSpacing(1)
        lt = QLabel(title)
        lt.setStyleSheet("font-size: 13px; font-weight: 700; background: transparent;")
        ls = QLabel(subtitle)
        ls.setObjectName("MutedHintLabel")
        t_box.addWidget(lt)
        t_box.addWidget(ls)
        hdr.addLayout(t_box, 1)

        chk = QCheckBox("想接入本体")
        chk.setCursor(Qt.CursorShape.PointingHandCursor)
        chk.stateChanged.connect(self._refresh_summary)
        self._favorite_checks.append((title, chk))
        hdr.addWidget(chk, 0, Qt.AlignmentFlag.AlignTop)
        vl.addLayout(hdr)

        vl.addLayout(content_layout, 1)
        return card

    def _refresh_summary(self) -> None:
        picked = [name for name, cb in self._favorite_checks if cb.isChecked()]
        if picked:
            self._lbl_summary.setText(f"已勾选想要接入鸟羽集的动效（{len(picked)} 项）：{'  |  '.join(picked)}")
        else:
            self._lbl_summary.setText("已勾选想要接入鸟羽集的动效：暂未勾选（勾选卡片右上角复选框即可汇总）")

    def _set_speed(self, scale: float) -> None:
        set_motion_time_scale(scale)
        for sc, btn in self._spd_btns.items():
            btn.setChecked(abs(sc - scale) < 1e-6)

    def _apply_theme(self, skin: str, mode: str) -> None:
        self._skin = skin
        self._mode = mode
        apply_theme_to_app(QApplication.instance(), skin=skin, mode=mode)
        apply_window_theme_chrome(self)
        for key, btn in self._theme_btns.items():
            btn.setChecked(key == (skin, mode))
        self._lbl_logo.setPixmap(render_brand_logo_pixmap(36))
        self.update()
        for child in self.findChildren(QWidget):
            child.update()


def main() -> int:
    parser = argparse.ArgumentParser(description="Bird Gallery Studio — Interactive Motion UI Demo")
    parser.add_argument("--screenshot", type=Path, default=None, help="Render window to PNG and exit cleanly")
    args = parser.parse_args()

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("鸟羽集 · 动效控件测试工坊")
    win = MotionLabWindow()
    win.show()

    if args.screenshot is not None:
        def _snap() -> None:
            win._toast_demo.trigger_workflow()
            QTimer.singleShot(260, _save_and_quit)

        def _save_and_quit() -> None:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            win.grab().save(str(args.screenshot), "PNG")
            win.close()
            app.quit()

        QTimer.singleShot(160, _snap)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
