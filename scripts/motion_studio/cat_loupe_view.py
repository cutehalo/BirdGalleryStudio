"""Category 2: Loupe Darkroom & Photo Inspection Interactions (#09 - #15)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

from scripts.motion_studio.core import (
    BaseEffectStage,
    EffectSpec,
    SharedAssets,
    Spring,
    alpha_color,
    clamp,
    draw_badge,
    draw_pill_button,
    draw_rounded_pixmap,
    draw_soft_shadow,
    out_cubic,
    out_quart,
)


# ------------------------------------------------------------------------------
# #09 Darkroom Directional Cross-Dissolve Slide
# ------------------------------------------------------------------------------

class DarkroomCrossDissolveStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._idx = 0
        self._prev_idx = -1
        self._dir = 1
        self._t = 1.0
        self._caption_hint = "点击左/右半区或按 ←/→/Space 切图：18px 方向微滑 + 暗房无缝交叉淡入（零黑屏闪烁）"

    def _step_photo(self, delta: int) -> None:
        self._prev_idx = self._idx
        self._idx = (self._idx + delta) % len(self.assets.photos)
        self._dir = 1 if delta >= 0 else -1
        self._t = 0.0
        self.wake()

    def replay(self) -> None:
        self._step_photo(1)

    def mousePressEvent(self, e) -> None:
        delta = -1 if e.position().x() < self.width() * 0.5 else 1
        self._step_photo(delta)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Left:
            self._step_photo(-1)
        elif e.key() == Qt.Key.Key_Right:
            self._step_photo(1)
        else:
            super().keyPressEvent(e)

    def step(self, dt: float) -> bool:
        if self._t < 1.0:
            self._t = min(1.0, self._t + dt / 0.21)
            return True
        return False

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        frame = rect.adjusted(44, 24, -44, -48)
        painter.setBrush(QColor(tok.loupe_stage_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(frame, 14.0, 14.0)

        photo_box = frame.adjusted(26, 20, -26, -42)
        e = out_quart(self._t)
        if self._prev_idx >= 0 and self._t < 1.0:
            painter.save()
            painter.setOpacity(1.0 - e)
            prev_r = photo_box.translated(-self._dir * 22.0 * e, 0.0)
            draw_rounded_pixmap(painter, prev_r, self.assets.photos[self._prev_idx]["hero"], 8.0)
            painter.restore()

        painter.save()
        painter.setOpacity(e)
        cur_r = photo_box.translated(self._dir * 22.0 * (1.0 - e), 0.0)
        draw_rounded_pixmap(painter, cur_r, self.assets.photos[self._idx]["hero"], 8.0)
        painter.restore()

        ph = self.assets.photos[self._idx]
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor("#E8EEF2"))
        painter.drawText(QRectF(frame.left() + 26, frame.bottom() - 34, frame.width() - 52, 22), Qt.AlignmentFlag.AlignCenter, f"{ph['name']}  ({ph['latin']})  ·  {ph['exif']}   [{self._idx + 1}/{len(self.assets.photos)}]")


# ------------------------------------------------------------------------------
# #10 Cursor-Anchored Spring Zoom (100% <-> 220% Eye Check)
# ------------------------------------------------------------------------------

class CursorAnchoredZoomStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._zoom = Spring(1.0, stiffness=290.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._px = Spring(0.0, stiffness=290.0, damping=28.0)
        self._py = Spring(0.0, stiffness=290.0, damping=28.0)
        self._anchor = QPointF()
        self._pulse = 0.0
        self._caption_hint = "点击画面任意部位（如鸟眼）或滚轮缩放：以鼠标落点为锚心平滑弹簧缩放 100% ↔ 240% · Space 演示"

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(48, 26, -48, -50)

    def _zoom_to(self, target_z: float, click_pos: QPointF) -> None:
        box = self._box(QRectF(self.rect()))
        old_z = max(1.0, self._zoom.target)
        new_z = clamp(target_z, 1.0, 3.0)
        # Keep the point under click_pos stationary!
        rel_x = click_pos.x() - (box.center().x() + self._px.target)
        rel_y = click_pos.y() - (box.center().y() + self._py.target)
        ratio = new_z / old_z
        nx = self._px.target + rel_x * (1.0 - ratio)
        ny = self._py.target + rel_y * (1.0 - ratio)
        max_px = box.width() * (new_z - 1.0) * 0.5
        max_py = box.height() * (new_z - 1.0) * 0.5
        self._zoom.set_target(new_z)
        self._px.set_target(clamp(nx, -max_px, max_px))
        self._py.set_target(clamp(ny, -max_py, max_py))
        self._anchor = click_pos
        self._pulse = 1.0
        self.wake()

    def replay(self) -> None:
        box = self._box(QRectF(self.rect()))
        pt = QPointF(box.center().x() - box.width() * 0.12, box.center().y() - box.height() * 0.10)
        self._zoom_to(2.4 if self._zoom.target < 1.5 else 1.0, pt)

    def mousePressEvent(self, e) -> None:
        box = self._box(QRectF(self.rect()))
        if box.contains(e.position()):
            self._zoom_to(2.4 if self._zoom.target < 1.5 else 1.0, e.position())

    def wheelEvent(self, e) -> None:
        dy = e.angleDelta().y()
        if dy != 0:
            nxt = self._zoom.target * (1.28 if dy > 0 else 0.78)
            self._zoom_to(nxt, e.position())
            e.accept()

    def step(self, dt: float) -> bool:
        a = self._zoom.step(dt) | self._px.step(dt) | self._py.step(dt)
        if self._pulse > 0.0:
            self._pulse = max(0.0, self._pulse - dt * 2.8)
            a = True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        draw_soft_shadow(painter, box, 12.0, elevation=0.6, is_dark=tok.is_dark)
        draw_rounded_pixmap(painter, box, self.assets.photos[0]["hero"], 12.0, zoom=self._zoom.value, pan_x=self._px.value, pan_y=self._py.value)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 12.0, 12.0)

        if self._pulse > 0.02:
            rad = 10.0 + (1.0 - self._pulse) * 26.0
            c = QColor(tok.primary)
            c.setAlpha(int(round(self._pulse * 220)))
            painter.setPen(QPen(c, 2.0))
            painter.drawEllipse(self._anchor, rad, rad)
        draw_badge(painter, QRectF(box.right() - 88, box.top() + 12, 74, 24), f"{int(round(self._zoom.value * 100))}%", QColor(14, 18, 22, 200), QColor("#FFFFFF"), border=QColor(tok.primary))


# ------------------------------------------------------------------------------
# #11 Inertial Pan & Logarithmic Edge Rubber-Band
# ------------------------------------------------------------------------------

class InertialPanRubberBandStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._zoom = 2.0
        self._px = 0.0
        self._py = 0.0
        self._vx = 0.0
        self._vy = 0.0
        self._dragging = False
        self._last_pos = QPointF()
        self._caption_hint = "按住照片快速甩动拖拽：感受自然惯性滑行，触达画幅边缘时产生柔和橡皮筋张力并自动回弹 · Space 演示"

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(48, 26, -48, -50)

    def _limits(self, box: QRectF) -> tuple[float, float]:
        return box.width() * (self._zoom - 1.0) * 0.5, box.height() * (self._zoom - 1.0) * 0.5

    def replay(self) -> None:
        self._vx = 1850.0 if self._px <= 0.0 else -1850.0
        self._vy = -650.0
        self.wake()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last_pos = e.position()
            self._vx = 0.0
            self._vy = 0.0

    def mouseMoveEvent(self, e) -> None:
        if not self._dragging:
            return
        box = self._box(QRectF(self.rect()))
        lx, ly = self._limits(box)
        dx = e.position().x() - self._last_pos.x()
        dy = e.position().y() - self._last_pos.y()
        self._last_pos = e.position()
        # Apply rubber-band resistance beyond edge
        rx = 0.28 if abs(self._px) > lx else 1.0
        ry = 0.28 if abs(self._py) > ly else 1.0
        self._px += dx * rx
        self._py += dy * ry
        self._vx = self._vx * 0.45 + (dx / 0.012) * 0.55
        self._vy = self._vy * 0.45 + (dy / 0.012) * 0.55
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging:
            self._dragging = False
            self._vx = clamp(self._vx, -2600.0, 2600.0)
            self._vy = clamp(self._vy, -2600.0, 2600.0)
            self.wake()

    def step(self, dt: float) -> bool:
        if self._dragging:
            return False
        box = self._box(QRectF(self.rect()))
        lx, ly = self._limits(box)
        active = False
        # X axis inertia + edge spring return
        if abs(self._px) > lx:
            target = lx if self._px > 0 else -lx
            force = 240.0 * (target - self._px) - 26.0 * self._vx
            self._vx += force * dt
            self._px += self._vx * dt
            if abs(self._px - target) < 0.4 and abs(self._vx) < 4.0:
                self._px, self._vx = target, 0.0
            else:
                active = True
        elif abs(self._vx) > 6.0:
            self._px += self._vx * dt
            self._vx *= math.exp(-5.4 * dt)
            active = True
        else:
            self._vx = 0.0

        if abs(self._py) > ly:
            target = ly if self._py > 0 else -ly
            force = 240.0 * (target - self._py) - 26.0 * self._vy
            self._vy += force * dt
            self._py += self._vy * dt
            if abs(self._py - target) < 0.4 and abs(self._vy) < 4.0:
                self._py, self._vy = target, 0.0
            else:
                active = True
        elif abs(self._vy) > 6.0:
            self._py += self._vy * dt
            self._vy *= math.exp(-5.4 * dt)
            active = True
        else:
            self._vy = 0.0
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        painter.setBrush(QColor(tok.loupe_stage_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 12.0, 12.0)
        draw_rounded_pixmap(painter, box, self.assets.photos[1]["hero"], 12.0, zoom=self._zoom, pan_x=self._px, pan_y=self._py)
        # Mini viewport navigator map at bottom-right
        lx, ly = self._limits(box)
        nw, nh = 86.0, 56.0
        nr = QRectF(box.right() - nw - 14, box.bottom() - nh - 14, nw, nh)
        painter.setBrush(QColor(12, 16, 20, 185))
        painter.setPen(QPen(QColor(255, 255, 255, 65), 1.0))
        painter.drawRoundedRect(nr, 6.0, 6.0)
        fx = clamp(-self._px / max(1.0, lx), -1.2, 1.2)
        fy = clamp(-self._py / max(1.0, ly), -1.2, 1.2)
        vw, vh = nw / self._zoom, nh / self._zoom
        vr = QRectF(nr.center().x() - vw * 0.5 + fx * (nw - vw) * 0.5, nr.center().y() - vh * 0.5 + fy * (nh - vh) * 0.5, vw, vh)
        painter.setBrush(alpha_color(tok.primary, 55))
        painter.setPen(QPen(QColor(tok.primary), 1.5))
        painter.drawRoundedRect(vr, 3.0, 3.0)


# ------------------------------------------------------------------------------
# #12 Precision Optical Bird-Eye Loupe Magnifier
# ------------------------------------------------------------------------------

class PrecisionOpticalLoupeStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._lx = Spring(320.0, stiffness=320.0, damping=28.0)
        self._ly = Spring(220.0, stiffness=320.0, damping=28.0)
        self._open = Spring(0.0, stiffness=360.0, damping=26.0, eps_x=0.01, eps_v=0.04)
        self._pinned = False
        self._demo_t = -1.0
        self._caption_hint = "按住左键或点击开启 2.6× 圆形数毛放大镜并拖动检视鸟眼锐度（紧致弹簧跟手） · Space 演示"

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(48, 26, -48, -50)

    def replay(self) -> None:
        box = self._box(QRectF(self.rect()))
        self._lx.snap(box.center().x() - 70.0)
        self._ly.snap(box.center().y())
        self._open.set_target(1.0)
        self._demo_t = 0.0
        self.wake()

    def mousePressEvent(self, e) -> None:
        box = self._box(QRectF(self.rect()))
        if box.contains(e.position()):
            self._demo_t = -1.0
            self._pinned = True
            if self._open.value < 0.05:
                self._lx.snap(e.position().x())
                self._ly.snap(e.position().y())
            else:
                self._lx.set_target(e.position().x())
                self._ly.set_target(e.position().y())
            self._open.set_target(1.0)
            self.wake()

    def mouseMoveEvent(self, e) -> None:
        if self._pinned and self._demo_t < 0.0:
            self._lx.set_target(e.position().x())
            self._ly.set_target(e.position().y())
            self.wake()

    def mouseReleaseEvent(self, e) -> None:
        if self._pinned:
            self._pinned = False
            self._open.set_target(0.0)
            self.wake()

    def step(self, dt: float) -> bool:
        active = False
        if self._demo_t >= 0.0:
            self._demo_t += dt
            box = self._box(QRectF(self.rect()))
            if self._demo_t > 1.35:
                self._demo_t = -1.0
                self._open.set_target(0.0)
            else:
                ang = self._demo_t * math.pi * 1.4
                self._lx.set_target(box.center().x() + math.cos(ang) * 95.0)
                self._ly.set_target(box.center().y() + math.sin(ang * 1.3) * 52.0)
                active = True
        active |= self._lx.step(dt)
        active |= self._ly.step(dt)
        active |= self._open.step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        pm = self.assets.photos[2]["hero"]
        draw_rounded_pixmap(painter, box, pm, 12.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 12.0, 12.0)

        op = clamp(self._open.value, 0.0, 1.2)
        if op > 0.02:
            rad = 68.0 * op
            cx = clamp(self._lx.value, box.left() + 10, box.right() - 10)
            cy = clamp(self._ly.value, box.top() + 10, box.bottom() - 10)
            lens_r = QRectF(cx - rad, cy - rad, rad * 2.0, rad * 2.0)
            draw_soft_shadow(painter, lens_r, rad, elevation=1.1 * min(1.0, op), is_dark=True)

            painter.save()
            clip = QPainterPath()
            clip.addEllipse(lens_r)
            painter.setClipPath(clip)
            # Compute exact 2.6x magnified pixmap source around (cx, cy)
            pw, ph = float(pm.width()), float(pm.height())
            base_sc = max(box.width() / pw, box.height() / ph)
            mag = 2.6
            dw = pw * base_sc * mag
            dh = ph * base_sc * mag
            rel_x = cx - box.center().x()
            rel_y = cy - box.center().y()
            dst = QRectF(cx - dw * 0.5 - rel_x * mag, cy - dh * 0.5 - rel_y * mag, dw, dh)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(dst, pm, QRectF(0.0, 0.0, pw, ph))
            # Subtle hairline center reticle
            painter.setPen(QPen(QColor(255, 255, 255, 130), 1.0))
            painter.drawLine(QPointF(cx - 8, cy), QPointF(cx + 8, cy))
            painter.drawLine(QPointF(cx, cy - 8), QPointF(cx, cy + 8))
            painter.restore()

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#FFFFFF"), 2.4))
            painter.drawEllipse(lens_r)
            painter.setPen(QPen(QColor(tok.primary), 1.2))
            painter.drawEllipse(lens_r.adjusted(2.2, 2.2, -2.2, -2.2))
            draw_badge(painter, QRectF(cx - 28, lens_r.bottom() + 6, 56, 20), "2.6× 数毛", QColor(14, 18, 22, 215), QColor("#FFFFFF"), pixel_size=10)


# ------------------------------------------------------------------------------
# #13 Before / After Exposure Split Curtain
# ------------------------------------------------------------------------------

class ExposureSplitCurtainStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._split = Spring(0.5, stiffness=260.0, damping=26.0, eps_x=0.002, eps_v=0.01)
        self._dragging = False
        self._caption_hint = "左右拖动或点击任意位置：弹簧拉帘平滑对比「欠曝原片」与「+1.6 EV 暗部提亮」 · Space 自动扫过"

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(48, 26, -48, -50)

    def replay(self) -> None:
        self._split.set_target(0.84 if self._split.target < 0.5 else 0.16)
        self.wake()

    def _update_pos(self, x: float) -> None:
        box = self._box(QRectF(self.rect()))
        frac = clamp((x - box.left()) / max(1.0, box.width()), 0.06, 0.94)
        self._split.set_target(frac)
        self.wake()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_pos(e.position().x())

    def mouseMoveEvent(self, e) -> None:
        if self._dragging:
            self._update_pos(e.position().x())

    def mouseReleaseEvent(self, e) -> None:
        self._dragging = False

    def step(self, dt: float) -> bool:
        return self._split.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        dark_pm, bright_pm = self.assets.get_dark_and_boost(3)
        sx = box.left() + box.width() * clamp(self._split.value, 0.02, 0.98)

        outer = QPainterPath()
        outer.addRoundedRect(box, 12.0, 12.0)
        painter.save()
        painter.setClipPath(outer)
        # Left: underexposed original
        painter.save()
        painter.setClipRect(QRectF(box.left(), box.top(), sx - box.left(), box.height()), Qt.ClipOperation.IntersectClip)
        painter.drawPixmap(box, dark_pm, QRectF(dark_pm.rect()))
        painter.restore()
        # Right: shadow-lifted preview
        painter.save()
        painter.setClipRect(QRectF(sx, box.top(), box.right() - sx, box.height()), Qt.ClipOperation.IntersectClip)
        painter.drawPixmap(box, bright_pm, QRectF(bright_pm.rect()))
        painter.restore()

        # Crisp divider & tactile circular grab handle
        painter.setPen(QPen(QColor(255, 255, 255, 235), 2.0))
        painter.drawLine(QPointF(sx, box.top()), QPointF(sx, box.bottom()))
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.primary), 2.0))
        painter.drawEllipse(QPointF(sx, box.center().y()), 14.0, 14.0)
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.Bold)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(sx - 14, box.center().y() - 10, 28, 20), Qt.AlignmentFlag.AlignCenter, "⇆")

        draw_badge(painter, QRectF(box.left() + 14, box.top() + 14, 72, 24), "暗部原片", QColor(14, 18, 22, 195), QColor("#E2E8F0"))
        draw_badge(painter, QRectF(box.right() - 118, box.top() + 14, 104, 24), "+1.6 EV 提亮", QColor(tok.primary), QColor(tok.on_primary))
        painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 12.0, 12.0)


# ------------------------------------------------------------------------------
# #14 Smart AI Crop Reticle Lock-On
# ------------------------------------------------------------------------------

class SmartCropReticleStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._rx = Spring(0.5, stiffness=280.0, damping=25.0, eps_x=0.002, eps_v=0.01)
        self._ry = Spring(0.46, stiffness=280.0, damping=25.0, eps_x=0.002, eps_v=0.01)
        self._rw = Spring(0.36, stiffness=300.0, damping=26.0, eps_x=0.002, eps_v=0.01)
        self._rh = Spring(0.44, stiffness=300.0, damping=26.0, eps_x=0.002, eps_v=0.01)
        self._lock_flash = 0.0
        self._presets = [(0.50, 0.45, 0.34, 0.44), (0.36, 0.42, 0.28, 0.38), (0.64, 0.50, 0.30, 0.40)]
        self._pidx = 0
        self._caption_hint = "点击画面任意区域让相机式取景框弹簧锁焦到鸟体（附三分参考线与置信度浮标） · Space 切换锁定"

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(48, 26, -48, -50)

    def _lock_at(self, nx: float, ny: float, nw: float = 0.32, nh: float = 0.42) -> None:
        self._rx.set_target(clamp(nx, 0.20, 0.80))
        self._ry.set_target(clamp(ny, 0.22, 0.78))
        self._rw.snap(nw * 1.18)
        self._rh.snap(nh * 1.18)
        self._rw.set_target(nw)
        self._rh.set_target(nh)
        self._lock_flash = 1.0
        self.wake()

    def replay(self) -> None:
        self._pidx = (self._pidx + 1) % len(self._presets)
        self._lock_at(*self._presets[self._pidx])

    def mousePressEvent(self, e) -> None:
        box = self._box(QRectF(self.rect()))
        if box.contains(e.position()):
            nx = (e.position().x() - box.left()) / max(1.0, box.width())
            ny = (e.position().y() - box.top()) / max(1.0, box.height())
            self._lock_at(nx, ny)

    def step(self, dt: float) -> bool:
        a = self._rx.step(dt) | self._ry.step(dt) | self._rw.step(dt) | self._rh.step(dt)
        if self._lock_flash > 0.0:
            self._lock_flash = max(0.0, self._lock_flash - dt * 3.2)
            a = True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        draw_rounded_pixmap(painter, box, self.assets.photos[4]["hero"], 12.0)

        w = box.width() * self._rw.value
        h = box.height() * self._rh.value
        cx = box.left() + box.width() * self._rx.value
        cy = box.top() + box.height() * self._ry.value
        crop = QRectF(cx - w * 0.5, cy - h * 0.5, w, h).intersected(box.adjusted(4, 4, -4, -4))

        # Clean outer dimming mask using OddEvenFill path
        outer = QPainterPath()
        outer.addRoundedRect(box, 12.0, 12.0)
        hole = QPainterPath()
        hole.addRoundedRect(crop, 6.0, 6.0)
        dim = outer.subtracted(hole)
        painter.fillPath(dim, QColor(8, 12, 16, 118))

        # Rule-of-thirds hairlines inside crop
        painter.setPen(QPen(QColor(255, 255, 255, 58), 0.9))
        for k in (1.0 / 3.0, 2.0 / 3.0):
            painter.drawLine(QPointF(crop.left() + crop.width() * k, crop.top()), QPointF(crop.left() + crop.width() * k, crop.bottom()))
            painter.drawLine(QPointF(crop.left(), crop.top() + crop.height() * k), QPointF(crop.right(), crop.top() + crop.height() * k))

        # 4 minimalist camera corner brackets
        accent = QColor(tok.primary)
        if self._lock_flash > 0.05:
            accent = QColor("#34D399")
        pen = QPen(accent, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        bl = 16.0
        for (px, py, sx, sy) in (
            (crop.left(), crop.top(), 1, 1),
            (crop.right(), crop.top(), -1, 1),
            (crop.left(), crop.bottom(), 1, -1),
            (crop.right(), crop.bottom(), -1, -1),
        ):
            painter.drawLine(QPointF(px, py), QPointF(px + sx * bl, py))
            painter.drawLine(QPointF(px, py), QPointF(px, py + sy * bl))

        draw_badge(painter, QRectF(crop.left(), max(box.top() + 8, crop.top() - 28), 138, 22), "戴胜 · 置信度 98.4%", QColor(14, 22, 26, 220), QColor("#FFFFFF"), border=accent, pixel_size=10)


# ------------------------------------------------------------------------------
# #15 Auto-Hide Immersive HUD Curtain
# ------------------------------------------------------------------------------

class AutoHideHudCurtainStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._hud = Spring(1.0, stiffness=250.0, damping=26.0, eps_x=0.008, eps_v=0.03)
        self._idle_s = 0.0
        self._caption_hint = "在画幅内移近顶部/底部边缘唤出暗房工具栏，静止或移开鼠标后自动丝滑退隐 · Space 切换显隐"

    def replay(self) -> None:
        self._hud.set_target(0.0 if self._hud.target > 0.5 else 1.0)
        self._idle_s = 0.0
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        box = self._box(QRectF(self.rect()))
        near_edge = (e.position().y() - box.top() < 74.0) or (box.bottom() - e.position().y() < 86.0)
        self._idle_s = 0.0
        self._hud.set_target(1.0 if near_edge else 0.0)
        self.wake()

    def leaveEvent(self, e) -> None:
        self._hud.set_target(0.0)
        self.wake()

    def _box(self, r: QRectF) -> QRectF:
        return r.adjusted(40, 22, -40, -44)

    def step(self, dt: float) -> bool:
        a = self._hud.step(dt)
        if self._hud.target > 0.5 and not a:
            self._idle_s += dt
            if self._idle_s > 1.8:
                self._hud.set_target(0.0)
                self._idle_s = 0.0
                return True
            return True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._box(rect)
        draw_rounded_pixmap(painter, box, self.assets.photos[5]["hero"], 12.0)

        h = clamp(self._hud.value)
        clip = QPainterPath()
        clip.addRoundedRect(box, 12.0, 12.0)
        painter.save()
        painter.setClipPath(clip)
        if h > 0.01:
            painter.setOpacity(h)
            # Top HUD curtain
            top_y = box.top() - (1.0 - h) * 26.0
            top_r = QRectF(box.left(), top_y, box.width(), 46.0)
            g1 = QLinearGradient(0, top_r.top(), 0, top_r.bottom())
            g1.setColorAt(0.0, QColor(10, 14, 18, 215))
            g1.setColorAt(1.0, QColor(10, 14, 18, 0))
            painter.fillRect(top_r, g1)
            draw_badge(painter, QRectF(box.left() + 14, top_y + 11, 78, 24), "← 返回网格", QColor(255, 255, 255, 26), QColor("#FFFFFF"))
            draw_badge(painter, QRectF(box.right() - 186, top_y + 11, 80, 24), "1:1 检焦", QColor(255, 255, 255, 26), QColor("#FFFFFF"))
            draw_badge(painter, QRectF(box.right() - 98, top_y + 11, 84, 24), "☀ 提亮", QColor(tok.primary), QColor(tok.on_primary))

            # Bottom floating info pill curtain
            bot_y = box.bottom() - 52.0 + (1.0 - h) * 26.0
            pill = QRectF(box.center().x() - 190, bot_y, 380, 36)
            painter.setBrush(QColor(16, 20, 26, 210))
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
            painter.drawRoundedRect(pill, 18.0, 18.0)
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            painter.setPen(QColor("#F1F5F9"))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, "白鹭 · 600mm · f/5.6 · 1/4000s · ISO 500 · 福建闽江河口")
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 12.0, 12.0)


def get_specs() -> list[EffectSpec]:
    cat = "暗房与大图检视"
    return [
        EffectSpec(9, cat, "暗房方向交叉淡入切图", "Lightroom / Capture One", "大图左右切图", "18px 方向微滑 + 无缝交叉淡入，消除帧间黑闪", DarkroomCrossDissolveStage),
        EffectSpec(10, cat, "指针中心弹簧缩放", "Apple Photos / Figma", "大图 1:1 / 200% 数毛", "锁定鼠标所指像素（如鸟眼）为中心平滑缩放", CursorAnchoredZoomStage),
        EffectSpec(11, cat, "惯性平移与边缘橡皮筋", "macOS Preview", "放大构图拖拽", "甩动自然减速滑行，触边呈现橡皮筋张力并回弹", InertialPanRubberBandStage),
        EffectSpec(12, cat, "鸟眼聚光数毛放大镜", "Capture One Loupe", "暗房快速检焦", "紧致弹簧跟手的 2.6× 光学放大镜圆环 + 十字准星", PrecisionOpticalLoupeStage),
        EffectSpec(13, cat, "曝光前后弹簧滑帘对比", "Lightroom Before/After", "暗部提亮对比", "可拖可点的物理弹簧分割拉帘对比原片与提亮", ExposureSplitCurtainStage),
        EffectSpec(14, cat, "AI 识鸟相机取景锁焦框", "Apple Vision / Camera", "大图 AI 框选识鸟", "四角取景括号弹簧收拢锁定目标并显示三分辅助线", SmartCropReticleStage),
        EffectSpec(15, cat, "沉浸暗房边缘隐显栏", "macOS Photos Fullscreen", "沉浸看图模式", "靠近边缘滑入操作栏，空闲自动退隐呈现无界画面", AutoHideHudCurtainStage),
    ]
