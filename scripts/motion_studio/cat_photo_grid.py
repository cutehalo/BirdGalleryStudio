"""Category 1: Photo Wall & Grid Interactions (#01 - #08)."""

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
    QRadialGradient,
)

from scripts.motion_studio.core import (
    BaseEffectStage,
    EffectSpec,
    SharedAssets,
    Spring,
    alpha_color,
    blend_color,
    clamp,
    draw_badge,
    draw_pill_button,
    draw_rounded_pixmap,
    draw_soft_shadow,
    out_back,
    out_cubic,
    out_quart,
)


# ------------------------------------------------------------------------------
# #01 Apple Photos Card Elevation & Ambient Shadow Breath
# ------------------------------------------------------------------------------

class CardElevationStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._count = 6
        self._lifts = [Spring(0.0, stiffness=340.0, damping=26.0, eps_x=0.01, eps_v=0.04) for _ in range(self._count)]
        self._press = [Spring(0.0, stiffness=460.0, damping=30.0, eps_x=0.01, eps_v=0.04) for _ in range(self._count)]
        self._hovered = -1
        self._pressed = -1
        self._demo_seq = -1
        self._demo_t = 0.0
        self._caption_hint = "将鼠标滑过任意照片卡体验微抬与柔影呼吸；按住卡片感受微压回弹 · Space 自动巡检"

    def _rects(self, r: QRectF) -> list[QRectF]:
        cols, rows = 3, 2
        gap = 20.0
        cw = min(215.0, (r.width() - 96.0 - gap * (cols - 1)) / cols)
        ch = cw * 0.84
        tot_w = cols * cw + (cols - 1) * gap
        tot_h = rows * ch + (rows - 1) * gap
        x0 = r.center().x() - tot_w * 0.5
        y0 = r.center().y() - tot_h * 0.5 - 8.0
        return [QRectF(x0 + (i % cols) * (cw + gap), y0 + (i // cols) * (ch + gap), cw, ch) for i in range(self._count)]

    def replay(self) -> None:
        self._demo_seq = 0
        self._demo_t = 0.0
        for i in range(self._count):
            self._lifts[i].set_target(1.0 if i == 0 else 0.0)
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        self._demo_seq = -1
        pos = e.position()
        hit = -1
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(pos):
                hit = i
                break
        if hit != self._hovered:
            self._hovered = hit
            for i in range(self._count):
                self._lifts[i].set_target(1.0 if i == hit else 0.0)
            self.wake()

    def leaveEvent(self, e) -> None:
        self._hovered = -1
        for sp in self._lifts:
            sp.set_target(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        pos = e.position()
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(pos):
                self._pressed = i
                self._press[i].set_target(1.0)
                self.wake()
                break

    def mouseReleaseEvent(self, e) -> None:
        if self._pressed >= 0:
            self._press[self._pressed].set_target(0.0)
            self._pressed = -1
            self.wake()

    def step(self, dt: float) -> bool:
        active = False
        if self._demo_seq >= 0:
            self._demo_t += dt
            idx = int(self._demo_t / 0.24)
            if idx >= self._count:
                self._demo_seq = -1
                for sp in self._lifts:
                    sp.set_target(0.0)
            else:
                if idx != self._demo_seq:
                    self._demo_seq = idx
                    for i in range(self._count):
                        self._lifts[i].set_target(1.0 if i == idx else 0.0)
                active = True
        for i in range(self._count):
            active |= self._lifts[i].step(dt)
            active |= self._press[i].step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        rects = self._rects(rect)
        f_title = QFont("Microsoft YaHei UI")
        f_title.setPixelSize(12)
        f_title.setWeight(QFont.Weight.DemiBold)
        f_sub = QFont("Microsoft YaHei UI")
        f_sub.setPixelSize(10)
        for i, base_r in enumerate(rects):
            lv = clamp(self._lifts[i].value, -0.2, 1.3)
            pv = clamp(self._press[i].value, 0.0, 1.2)
            dy = -5.5 * lv + 2.8 * pv
            sc = 1.0 + 0.014 * lv - 0.018 * pv
            w = base_r.width() * sc
            h = base_r.height() * sc
            cr = QRectF(base_r.center().x() - w * 0.5, base_r.center().y() - h * 0.5 + dy, w, h)
            draw_soft_shadow(painter, cr, 12.0, elevation=0.35 + 1.15 * max(0.0, lv) - 0.4 * pv, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            bd = blend_color(QColor(tok.border_card), QColor(tok.primary), clamp(lv * 0.7))
            painter.setPen(QPen(bd, 1.0 + 0.5 * lv))
            painter.drawRoundedRect(cr, 12.0, 12.0)

            ph = self.assets.photos[i]
            img_r = QRectF(cr.left() + 7, cr.top() + 7, cr.width() - 14, cr.height() - 44)
            painter.drawPixmap(img_r, ph["thumb"], QRectF(ph["thumb"].rect()))
            if lv > 0.02:
                hl = QColor(255, 255, 255, int(round(lv * (36 if tok.is_dark else 120))))
                painter.setPen(QPen(hl, 1.0))
                painter.drawLine(QPointF(cr.left() + 14, cr.top() + 1.0), QPointF(cr.right() - 14, cr.top() + 1.0))
            painter.setFont(f_title)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(cr.left() + 10, cr.bottom() - 34, cr.width() - 20, 16), Qt.AlignmentFlag.AlignVCenter, ph["name"])
            painter.setFont(f_sub)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(cr.left() + 10, cr.bottom() - 18, cr.width() - 20, 14), Qt.AlignmentFlag.AlignVCenter, ph["taxonomy"])


# ------------------------------------------------------------------------------
# #02 Specular 2.5D Parallax Tilt Card (tvOS / macOS Editorial)
# ------------------------------------------------------------------------------

class SpecularTiltCardStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._nx = Spring(0.0, stiffness=210.0, damping=20.0, eps_x=0.004, eps_v=0.02)
        self._ny = Spring(0.0, stiffness=210.0, damping=20.0, eps_x=0.004, eps_v=0.02)
        self._hover = Spring(0.0, stiffness=260.0, damping=24.0, eps_x=0.01, eps_v=0.04)
        self._photo_idx = 0
        self._orbit_t = -1.0
        self._caption_hint = "在精选鸟种封面卡上移动鼠标感受轻盈 2.5D 视差倾斜与柔和镜面扫光 · 点击切换鸟种 / Space 演示"

    def _card_rect(self, r: QRectF) -> QRectF:
        w = min(380.0, r.width() * 0.52)
        h = w * 0.78
        return QRectF(r.center().x() - w * 0.5, r.center().y() - h * 0.5 - 6.0, w, h)

    def replay(self) -> None:
        self._orbit_t = 0.0
        self._hover.set_target(1.0)
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        self._orbit_t = -1.0
        cr = self._card_rect(QRectF(self.rect()))
        p = e.position()
        if cr.adjusted(-20, -20, 20, 20).contains(p):
            self._nx.set_target(clamp((p.x() - cr.center().x()) / (cr.width() * 0.5), -1.0, 1.0))
            self._ny.set_target(clamp((p.y() - cr.center().y()) / (cr.height() * 0.5), -1.0, 1.0))
            self._hover.set_target(1.0)
        else:
            self._nx.set_target(0.0)
            self._ny.set_target(0.0)
            self._hover.set_target(0.0)
        self.wake()

    def leaveEvent(self, e) -> None:
        self._nx.set_target(0.0)
        self._ny.set_target(0.0)
        self._hover.set_target(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        if self._card_rect(QRectF(self.rect())).contains(e.position()):
            self._photo_idx = (self._photo_idx + 1) % len(self.assets.photos)
            self._nx.impulse(1.8)
            self.wake()

    def step(self, dt: float) -> bool:
        active = False
        if self._orbit_t >= 0.0:
            self._orbit_t += dt
            if self._orbit_t > 1.35:
                self._orbit_t = -1.0
                self._nx.set_target(0.0)
                self._ny.set_target(0.0)
                self._hover.set_target(0.0)
            else:
                ang = self._orbit_t * math.pi * 1.5
                self._nx.set_target(math.cos(ang) * 0.85)
                self._ny.set_target(math.sin(ang) * 0.65)
                active = True
        active |= self._nx.step(dt)
        active |= self._ny.step(dt)
        active |= self._hover.step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        base = self._card_rect(rect)
        nx, ny, hv = self._nx.value, self._ny.value, clamp(self._hover.value)
        # Simulated subtle 2.5D parallax: card shifts & skews slightly while inner photo counter-shifts for depth
        sc = 1.0 + 0.028 * hv
        sx = sc * (1.0 - 0.025 * abs(nx) * hv)
        sy = sc * (1.0 - 0.025 * abs(ny) * hv)
        dx = nx * 9.0 * hv
        dy = ny * 7.0 * hv - 4.0 * hv

        cr = QRectF(base.center().x() - base.width() * sx * 0.5 + dx, base.center().y() - base.height() * sy * 0.5 + dy, base.width() * sx, base.height() * sy)
        # Directional shadow opposite light source
        sh_r = cr.translated(-nx * 10.0 * hv, -ny * 8.0 * hv + 5.0)
        draw_soft_shadow(painter, sh_r, 16.0, elevation=0.6 + 1.2 * hv, is_dark=tok.is_dark)

        painter.save()
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(blend_color(QColor(tok.border_card), QColor(tok.primary), hv * 0.6), 1.2))
        painter.drawRoundedRect(cr, 16.0, 16.0)

        ph = self.assets.photos[self._photo_idx]
        img_r = cr.adjusted(10, 10, -10, -56)
        draw_rounded_pixmap(painter, img_r, ph["hero"], 11.0, zoom=1.06, pan_x=-nx * 10.0 * hv, pan_y=-ny * 8.0 * hv)

        # Subtle moving radial specular gloss across photo
        if hv > 0.02:
            clip = QPainterPath()
            clip.addRoundedRect(cr, 16.0, 16.0)
            painter.save()
            painter.setClipPath(clip)
            gx = cr.center().x() + nx * cr.width() * 0.42
            gy = cr.center().y() + ny * cr.height() * 0.42
            rg = QRadialGradient(QPointF(gx, gy), cr.width() * 0.65)
            rg.setColorAt(0.0, QColor(255, 255, 255, int(round(hv * (46 if tok.is_dark else 72)))))
            rg.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(cr, rg)
            painter.restore()

        # Floating metadata layer (slightly deeper parallax offset)
        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(15)
        f1.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f1)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(cr.left() + 16 + nx * 3.0, cr.bottom() - 48 + ny * 2.0, cr.width() - 120, 22), Qt.AlignmentFlag.AlignVCenter, ph["name"])
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(11)
        f2.setItalic(True)
        painter.setFont(f2)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(QRectF(cr.left() + 16 + nx * 3.0, cr.bottom() - 26 + ny * 2.0, cr.width() - 32, 16), Qt.AlignmentFlag.AlignVCenter, f"{ph['latin']}  ·  {ph['location']}")
        draw_badge(painter, QRectF(cr.right() - 84, cr.bottom() - 45, 68, 22), "图鉴封面", QColor(tok.primary_container), QColor(tok.on_primary_container), border=QColor(tok.primary_border))
        painter.restore()


# ------------------------------------------------------------------------------
# #03 Editorial Photo Micro-Zoom & EXIF Scrim Slide-Up
# ------------------------------------------------------------------------------

class EditorialMicroZoomStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._n = 4
        self._hov = [Spring(0.0, stiffness=240.0, damping=25.0, eps_x=0.008, eps_v=0.03) for _ in range(self._n)]
        self._cur = -1
        self._demo = -1
        self._demo_t = 0.0
        self._caption_hint = "悬停照片卡片：外框纹丝不动，内部画面优雅微推 1.06× 并滑出光学参数条 · Space 演示"

    def _rects(self, r: QRectF) -> list[QRectF]:
        gap = 18.0
        cw = min(225.0, (r.width() - 84.0 - gap * 3) / 4.0)
        ch = cw * 1.18
        tot = cw * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y0 = r.center().y() - ch * 0.5 - 6.0
        return [QRectF(x0 + i * (cw + gap), y0, cw, ch) for i in range(self._n)]

    def replay(self) -> None:
        self._demo = 0
        self._demo_t = 0.0
        for i in range(self._n):
            self._hov[i].set_target(1.0 if i == 0 else 0.0)
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        self._demo = -1
        hit = -1
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(e.position()):
                hit = i
                break
        if hit != self._cur:
            self._cur = hit
            for i in range(self._n):
                self._hov[i].set_target(1.0 if i == hit else 0.0)
            self.wake()

    def leaveEvent(self, e) -> None:
        self._cur = -1
        for sp in self._hov:
            sp.set_target(0.0)
        self.wake()

    def step(self, dt: float) -> bool:
        active = False
        if self._demo >= 0:
            self._demo_t += dt
            idx = int(self._demo_t / 0.38)
            if idx >= self._n:
                self._demo = -1
                for sp in self._hov:
                    sp.set_target(0.0)
            else:
                if idx != self._demo:
                    self._demo = idx
                    for i in range(self._n):
                        self._hov[i].set_target(1.0 if i == idx else 0.0)
                active = True
        for sp in self._hov:
            active |= sp.step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, cr in enumerate(self._rects(rect)):
            h = clamp(self._hov[i].value)
            ph = self.assets.photos[i + 2]
            draw_soft_shadow(painter, cr, 13.0, elevation=0.4 + 0.5 * h, is_dark=tok.is_dark)
            draw_rounded_pixmap(painter, cr, ph["hero"], 13.0, zoom=1.0 + 0.068 * h)

            clip = QPainterPath()
            clip.addRoundedRect(cr, 13.0, 13.0)
            painter.save()
            painter.setClipPath(clip)
            grad = QLinearGradient(0.0, cr.bottom() - 92.0, 0.0, cr.bottom())
            grad.setColorAt(0.0, QColor(0, 0, 0, 0))
            grad.setColorAt(1.0, QColor(10, 14, 18, int(round(145 + 75 * h))))
            painter.fillRect(QRectF(cr.left(), cr.bottom() - 92.0, cr.width(), 92.0), grad)

            slide_y = (1.0 - h) * 10.0
            f1 = QFont("Microsoft YaHei UI")
            f1.setPixelSize(13)
            f1.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f1)
            painter.setPen(QColor(255, 255, 255, 240))
            painter.drawText(QRectF(cr.left() + 12, cr.bottom() - 46 + slide_y * 0.4, cr.width() - 24, 18), Qt.AlignmentFlag.AlignVCenter, ph["name"])
            if h > 0.04:
                f2 = QFont("Microsoft YaHei UI")
                f2.setPixelSize(10)
                painter.setFont(f2)
                painter.setPen(QColor(228, 236, 242, int(round(220 * h))))
                painter.drawText(QRectF(cr.left() + 12, cr.bottom() - 26 + slide_y, cr.width() - 24, 16), Qt.AlignmentFlag.AlignVCenter, ph["exif"])
            painter.restore()

            bd = blend_color(QColor(tok.border_card), QColor(tok.primary), h * 0.85)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(bd, 1.0 + 0.8 * h))
            painter.drawRoundedRect(cr, 13.0, 13.0)


# ------------------------------------------------------------------------------
# #04 Elastic Marquee Drag-Select & Animated Check Pop
# ------------------------------------------------------------------------------

class ElasticMarqueeCheckStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._n = 8
        self._selected = [False] * self._n
        self._sel_anim = [Spring(0.0, stiffness=420.0, damping=22.0, eps_x=0.01, eps_v=0.04) for _ in range(self._n)]
        self._dragging = False
        self._drag_origin = QPointF()
        self._drag_cur = QPointF()
        self._mx = Spring(0.0, stiffness=380.0, damping=30.0)
        self._my = Spring(0.0, stiffness=380.0, damping=30.0)
        self._demo_t = -1.0
        self._caption_hint = "按住左键在网格空白处拖出弹性选框，穿过的卡片将波浪弹出勾选徽标 · Space 自动框选演示"

    def _rects(self, r: QRectF) -> list[QRectF]:
        cols, rows = 4, 2
        gap = 16.0
        cw = min(176.0, (r.width() - 88.0 - gap * 3) / 4.0)
        ch = cw * 0.82
        tot_w = cols * cw + (cols - 1) * gap
        tot_h = rows * ch + (rows - 1) * gap
        x0 = r.center().x() - tot_w * 0.5
        y0 = r.center().y() - tot_h * 0.5 - 6.0
        return [QRectF(x0 + (i % cols) * (cw + gap), y0 + (i // cols) * (ch + gap), cw, ch) for i in range(self._n)]

    def _apply_box(self, box: QRectF) -> None:
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            hit = rc.intersects(box)
            if hit != self._selected[i]:
                self._selected[i] = hit
                self._sel_anim[i].set_target(1.0 if hit else 0.0)
                if hit:
                    self._sel_anim[i].impulse(4.2)

    def replay(self) -> None:
        r = QRectF(self.rect())
        rects = self._rects(r)
        self._drag_origin = QPointF(rects[0].left() - 14, rects[0].top() - 12)
        self._mx.snap(self._drag_origin.x())
        self._my.snap(self._drag_origin.y())
        self._dragging = True
        self._demo_t = 0.0
        self.wake()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._demo_t = -1.0
            self._dragging = True
            self._drag_origin = e.position()
            self._drag_cur = e.position()
            self._mx.snap(e.position().x())
            self._my.snap(e.position().y())
            self._apply_box(QRectF(self._drag_origin, self._drag_cur).normalized())
            self.wake()

    def mouseMoveEvent(self, e) -> None:
        if self._dragging and self._demo_t < 0.0:
            self._drag_cur = e.position()
            self._mx.set_target(self._drag_cur.x())
            self._my.set_target(self._drag_cur.y())
            self._apply_box(QRectF(self._drag_origin, QPointF(self._mx.value, self._my.value)).normalized())
            self.wake()

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging and self._demo_t < 0.0:
            self._dragging = False
            self.wake()

    def step(self, dt: float) -> bool:
        active = False
        if self._demo_t >= 0.0:
            self._demo_t += dt
            rects = self._rects(QRectF(self.rect()))
            p = clamp(self._demo_t / 0.72)
            ep = out_cubic(p)
            tx = rects[0].left() + (rects[6].right() - rects[0].left() + 10) * ep
            ty = rects[0].top() + (rects[6].bottom() - rects[0].top() + 10) * ep
            self._mx.set_target(tx)
            self._my.set_target(ty)
            if self._demo_t >= 0.92:
                self._dragging = False
                self._demo_t = -1.0
            else:
                active = True
        if self._dragging:
            active |= self._mx.step(dt)
            active |= self._my.step(dt)
            self._apply_box(QRectF(self._drag_origin, QPointF(self._mx.value, self._my.value)).normalized())
        for sp in self._sel_anim:
            active |= sp.step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, cr in enumerate(self._rects(rect)):
            s = clamp(self._sel_anim[i].value, 0.0, 1.35)
            ph = self.assets.photos[i]
            draw_soft_shadow(painter, cr, 10.0, elevation=0.35 + 0.35 * min(1.0, s), is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(blend_color(QColor(tok.border_card), QColor(tok.primary), min(1.0, s)), 1.0 + 1.4 * min(1.0, s)))
            painter.drawRoundedRect(cr, 10.0, 10.0)
            img_r = cr.adjusted(6, 6, -6, -24)
            painter.drawPixmap(img_r, ph["thumb"], QRectF(ph["thumb"].rect()))
            if s > 0.03:
                # Subtle tint wash + bouncing check badge
                painter.fillRect(img_r, alpha_color(tok.primary, int(round(min(1.0, s) * 28))))
                rad = 10.0 * s
                cx, cy = cr.right() - 16.0, cr.top() + 16.0
                painter.setBrush(QColor(tok.primary))
                painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
                painter.drawEllipse(QPointF(cx, cy), rad, rad)
                if s > 0.35:
                    painter.save()
                    pen = QPen(QColor(tok.on_primary), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    painter.setPen(pen)
                    k = min(1.0, s)
                    painter.drawPolyline([
                        QPointF(cx - 4.0 * k, cy + 0.2 * k),
                        QPointF(cx - 1.0 * k, cy + 3.2 * k),
                        QPointF(cx + 4.4 * k, cy - 3.0 * k),
                    ])
                    painter.restore()
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary if s > 0.5 else tok.text_secondary))
            painter.drawText(QRectF(cr.left() + 8, cr.bottom() - 22, cr.width() - 16, 18), Qt.AlignmentFlag.AlignCenter, ph["name"])

        if self._dragging:
            box = QRectF(self._drag_origin, QPointF(self._mx.value, self._my.value)).normalized()
            painter.setBrush(alpha_color(tok.primary, 36))
            painter.setPen(QPen(QColor(tok.primary), 1.5))
            painter.drawRoundedRect(box, 6.0, 6.0)


# ------------------------------------------------------------------------------
# #05 Burst Stack Physical Fan-Out Peek
# ------------------------------------------------------------------------------

class BurstFanOutPeekStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._n = 3
        self._fan = [Spring(0.0, stiffness=290.0, damping=23.0, eps_x=0.008, eps_v=0.03) for _ in range(self._n)]
        self._locked = [False] * self._n
        self._hovered = -1
        self._caption_hint = "悬停或点击连拍堆叠卡：隐藏连拍帧如实体相纸般轻柔扇形错开预览 · Space 切换展开"

    def _centers(self, r: QRectF) -> list[QPointF]:
        gap = min(230.0, (r.width() - 120.0) / 3.0)
        cx = r.center().x()
        cy = r.center().y() - 4.0
        return [QPointF(cx + (i - 1) * gap, cy) for i in range(self._n)]

    def replay(self) -> None:
        nxt = not any(self._locked)
        for i in range(self._n):
            self._locked[i] = nxt
            self._fan[i].set_target(1.0 if nxt else 0.0)
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        hit = -1
        for i, c in enumerate(self._centers(QRectF(self.rect()))):
            if QRectF(c.x() - 95, c.y() - 80, 190, 160).contains(e.position()):
                hit = i
                break
        if hit != self._hovered:
            self._hovered = hit
            for i in range(self._n):
                self._fan[i].set_target(1.0 if (i == hit or self._locked[i]) else 0.0)
            self.wake()

    def leaveEvent(self, e) -> None:
        self._hovered = -1
        for i in range(self._n):
            self._fan[i].set_target(1.0 if self._locked[i] else 0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        for i, c in enumerate(self._centers(QRectF(self.rect()))):
            if QRectF(c.x() - 95, c.y() - 80, 190, 160).contains(e.position()):
                self._locked[i] = not self._locked[i]
                self._fan[i].set_target(1.0 if self._locked[i] else 0.0)
                self.wake()
                break

    def step(self, dt: float) -> bool:
        active = False
        for sp in self._fan:
            active |= sp.step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        cw, ch = 176.0, 134.0
        for i, center in enumerate(self._centers(rect)):
            f = clamp(self._fan[i].value, -0.1, 1.25)
            # Draw 2 rear frames fanning out behind the front cover frame
            layers = [
                (i * 3 + 2, -16.0 * f - 4.0, -10.0 * f - 5.0, -7.5 * f),
                (i * 3 + 1, 16.0 * f + 4.0, -8.0 * f - 2.5, 7.0 * f),
                (i * 3, 0.0, 2.0 * f, 0.0),
            ]
            for pid, ox, oy, deg in layers:
                painter.save()
                painter.translate(center.x() + ox, center.y() + oy)
                painter.rotate(deg)
                cr = QRectF(-cw * 0.5, -ch * 0.5, cw, ch)
                draw_soft_shadow(painter, cr, 11.0, elevation=0.45 + 0.55 * max(0.0, f), is_dark=tok.is_dark)
                painter.setBrush(QColor(tok.card_bg))
                painter.setPen(QPen(QColor(tok.border_card), 1.0))
                painter.drawRoundedRect(cr, 11.0, 11.0)
                ph = self.assets.photos[pid % len(self.assets.photos)]
                painter.drawPixmap(cr.adjusted(5, 5, -5, -5), ph["thumb"], QRectF(ph["thumb"].rect()))
                painter.restore()
            # Front burst badge + label
            front_r = QRectF(center.x() - cw * 0.5, center.y() - ch * 0.5 + 2.0 * f, cw, ch)
            draw_badge(painter, QRectF(front_r.right() - 56, front_r.top() + 8, 48, 20), f"连拍 ×{5 + i}", QColor(28, 32, 38, 215), QColor("#FDE68A"), border=QColor(245, 158, 11, 200), pixel_size=10)
            ft = QFont("Microsoft YaHei UI")
            ft.setPixelSize(12)
            ft.setWeight(QFont.Weight.DemiBold)
            painter.setFont(ft)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(center.x() - 90, center.y() + ch * 0.5 + 14, 180, 20), Qt.AlignmentFlag.AlignCenter, self.assets.photos[i * 3]["name"])


# ------------------------------------------------------------------------------
# #06 FLIP Spatial Reflow on Delete / Archive
# ------------------------------------------------------------------------------

class FlipSpatialReflowStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._items: list[dict] = []
        self._exiting: list[dict] = []
        self._init_items()
        self._caption_hint = "点击任意卡片模拟删除/入仓：其余卡片按 FLIP 弹簧轨迹丝滑补位 · Space 恢复全部卡片"

    def _init_items(self) -> None:
        self._items = [
            {
                "pid": i,
                "x": Spring(0.0, stiffness=280.0, damping=28.0),
                "y": Spring(0.0, stiffness=280.0, damping=28.0),
                "init": False,
            }
            for i in range(8)
        ]
        self._exiting.clear()

    def _slot_rect(self, r: QRectF, slot: int) -> QRectF:
        cols = 4
        gap = 16.0
        cw = min(176.0, (r.width() - 88.0 - gap * 3) / 4.0)
        ch = cw * 0.80
        tot_w = cols * cw + 3 * gap
        x0 = r.center().x() - tot_w * 0.5
        y0 = r.center().y() - ch - gap * 0.5 - 6.0
        return QRectF(x0 + (slot % cols) * (cw + gap), y0 + (slot // cols) * (ch + gap), cw, ch)

    def _sync_targets(self, snap_uninit: bool = True) -> None:
        r = QRectF(self.rect())
        for slot, it in enumerate(self._items):
            sr = self._slot_rect(r, slot)
            if snap_uninit and not it["init"]:
                it["x"].snap(sr.x())
                it["y"].snap(sr.y())
                it["init"] = True
            else:
                it["x"].set_target(sr.x())
                it["y"].set_target(sr.y())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        for it in self._items:
            it["init"] = False
        self._sync_targets(snap_uninit=True)

    def replay(self) -> None:
        if len(self._items) <= 4:
            self._init_items()
            self._sync_targets(snap_uninit=True)
            self.update()
            return
        self._remove_slot(1)

    def _remove_slot(self, slot: int) -> None:
        if not (0 <= slot < len(self._items)):
            return
        self._sync_targets(snap_uninit=True)
        removed = self._items.pop(slot)
        sr = self._slot_rect(QRectF(self.rect()), slot)
        self._exiting.append({"pid": removed["pid"], "rect": QRectF(removed["x"].value, removed["y"].value, sr.width(), sr.height()), "t": 0.0})
        if not self._items:
            self._init_items()
        self._sync_targets(snap_uninit=False)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self._sync_targets(snap_uninit=True)
        r = QRectF(self.rect())
        for slot, it in enumerate(self._items):
            sr = self._slot_rect(r, slot)
            cur = QRectF(it["x"].value, it["y"].value, sr.width(), sr.height())
            if cur.contains(e.position()):
                self._remove_slot(slot)
                return

    def step(self, dt: float) -> bool:
        active = False
        for it in self._items:
            active |= it["x"].step(dt)
            active |= it["y"].step(dt)
        kept = []
        for ex in self._exiting:
            ex["t"] += dt * 4.4
            if ex["t"] < 1.0:
                kept.append(ex)
                active = True
        self._exiting = kept
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        self._sync_targets(snap_uninit=True)
        sample_r = self._slot_rect(rect, 0)
        cw, ch = sample_r.width(), sample_r.height()
        for ex in self._exiting:
            k = clamp(ex["t"])
            sc = 1.0 - 0.16 * out_cubic(k)
            r0 = ex["rect"]
            cr = QRectF(r0.center().x() - r0.width() * sc * 0.5, r0.center().y() - r0.height() * sc * 0.5, r0.width() * sc, r0.height() * sc)
            painter.save()
            painter.setOpacity(1.0 - out_cubic(k))
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 10.0, 10.0)
            ph = self.assets.photos[ex["pid"]]
            painter.drawPixmap(cr.adjusted(6, 6, -6, -24), ph["thumb"], QRectF(ph["thumb"].rect()))
            painter.restore()

        for it in self._items:
            cr = QRectF(it["x"].value, it["y"].value, cw, ch)
            ph = self.assets.photos[it["pid"]]
            draw_soft_shadow(painter, cr, 10.0, elevation=0.45, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 10.0, 10.0)
            painter.drawPixmap(cr.adjusted(6, 6, -6, -24), ph["thumb"], QRectF(ph["thumb"].rect()))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(cr.left() + 8, cr.bottom() - 22, cr.width() - 16, 18), Qt.AlignmentFlag.AlignCenter, ph["name"])


# ------------------------------------------------------------------------------
# #07 Diagonal Staggered Wave Entrance
# ------------------------------------------------------------------------------

class DiagonalStaggerRevealStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._elapsed = 1.0
        self._offset = 0
        self._caption_hint = "点击画面或按 Space 模拟切换目录/筛选后的对角线交错波纹入场（总耗时 < 340ms）"

    def on_activate(self) -> None:
        self.replay()

    def replay(self) -> None:
        self._offset = (self._offset + 3) % len(self.assets.photos)
        self._elapsed = 0.0
        self.wake()

    def mousePressEvent(self, e) -> None:
        self.replay()

    def step(self, dt: float) -> bool:
        if self._elapsed < 0.48:
            self._elapsed += dt
            return True
        return False

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        cols, rows = 4, 3
        gap = 14.0
        cw = min(168.0, (rect.width() - 88.0 - gap * 3) / 4.0)
        ch = min(116.0, (rect.height() - 96.0 - gap * 2) / 3.0)
        tot_w = cols * cw + (cols - 1) * gap
        tot_h = rows * ch + (rows - 1) * gap
        x0 = rect.center().x() - tot_w * 0.5
        y0 = rect.center().y() - tot_h * 0.5 - 6.0

        for idx in range(cols * rows):
            c = idx % cols
            row = idx // cols
            delay = (c + row) * 0.028
            t = clamp((self._elapsed - delay) / 0.22)
            if t <= 0.005:
                continue
            e = out_quart(t)
            dy = (1.0 - e) * 16.0
            sc = 0.94 + 0.06 * e
            cx = x0 + c * (cw + gap) + cw * 0.5
            cy = y0 + row * (ch + gap) + ch * 0.5 + dy
            cr = QRectF(cx - cw * sc * 0.5, cy - ch * sc * 0.5, cw * sc, ch * sc)
            ph = self.assets.photos[(idx + self._offset) % len(self.assets.photos)]
            painter.save()
            painter.setOpacity(e)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 9.0, 9.0)
            painter.drawPixmap(cr.adjusted(5, 5, -5, -20), ph["thumb"], QRectF(ph["thumb"].rect()))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(10)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_secondary))
            painter.drawText(QRectF(cr.left() + 6, cr.bottom() - 19, cr.width() - 12, 16), Qt.AlignmentFlag.AlignCenter, ph["name"])
            painter.restore()


# ------------------------------------------------------------------------------
# #08 Tactile Selection Recoil & Animated Border Stroke
# ------------------------------------------------------------------------------

class TactileSelectionRecoilStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._n = 6
        self._sel = [i in (0, 2) for i in range(self._n)]
        self._scale = [Spring(1.0, stiffness=460.0, damping=24.0, eps_x=0.003, eps_v=0.02) for _ in range(self._n)]
        self._border = [Spring(1.0 if self._sel[i] else 0.0, stiffness=280.0, damping=26.0, eps_x=0.008, eps_v=0.03) for i in range(self._n)]
        self._caption_hint = "点击照片卡感受清脆机械阻尼微压回弹（1.0→0.96→1.0）+ 顺时针高亮描边绘制 · Space 切换"

    def _rects(self, r: QRectF) -> list[QRectF]:
        cols, rows = 3, 2
        gap = 18.0
        cw = min(208.0, (r.width() - 96.0 - gap * 2) / 3.0)
        ch = cw * 0.80
        tot_w = cols * cw + 2 * gap
        tot_h = rows * ch + gap
        x0 = r.center().x() - tot_w * 0.5
        y0 = r.center().y() - tot_h * 0.5 - 6.0
        return [QRectF(x0 + (i % cols) * (cw + gap), y0 + (i // cols) * (ch + gap), cw, ch) for i in range(self._n)]

    def _toggle(self, idx: int) -> None:
        self._sel[idx] = not self._sel[idx]
        self._scale[idx].snap(0.955)
        self._scale[idx].set_target(1.0)
        self._scale[idx].impulse(0.6)
        self._border[idx].set_target(1.0 if self._sel[idx] else 0.0)
        self.wake()

    def replay(self) -> None:
        for i in range(self._n):
            self._toggle(i)

    def mousePressEvent(self, e) -> None:
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(e.position()):
                self._toggle(i)
                return

    def step(self, dt: float) -> bool:
        active = False
        for i in range(self._n):
            active |= self._scale[i].step(dt)
            active |= self._border[i].step(dt)
        return active

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, base in enumerate(self._rects(rect)):
            sc = self._scale[i].value
            bp = clamp(self._border[i].value)
            cr = QRectF(base.center().x() - base.width() * sc * 0.5, base.center().y() - base.height() * sc * 0.5, base.width() * sc, base.height() * sc)
            ph = self.assets.photos[i + 5]
            draw_soft_shadow(painter, cr, 11.0, elevation=0.4 + 0.4 * bp, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 11.0, 11.0)
            painter.drawPixmap(cr.adjusted(6, 6, -6, -24), ph["thumb"], QRectF(ph["thumb"].rect()))
            if bp > 0.01:
                path = QPainterPath()
                path.addRoundedRect(cr.adjusted(1.0, 1.0, -1.0, -1.0), 10.5, 10.5)
                perim = 2.0 * (cr.width() + cr.height())
                pen = QPen(QColor(tok.primary), 2.4, Qt.PenStyle.CustomDashLine)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                dash_len = max(0.01, perim * bp / 2.4)
                gap_len = max(0.01, perim / 2.4)
                pen.setDashPattern([dash_len, gap_len])
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(pen)
                painter.drawPath(path)
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            f.setWeight(QFont.Weight.DemiBold if bp > 0.5 else QFont.Weight.Normal)
            painter.setFont(f)
            painter.setPen(QColor(tok.primary if bp > 0.5 else tok.text_secondary))
            painter.drawText(QRectF(cr.left() + 8, cr.bottom() - 22, cr.width() - 16, 18), Qt.AlignmentFlag.AlignCenter, ph["name"])


def get_specs() -> list[EffectSpec]:
    cat = "照片墙与网格"
    return [
        EffectSpec(1, cat, "卡片微抬与柔影呼吸", "Apple Photos", "照片网格卡片", "悬停柔和上浮 + 双层柔影扩散 + 按压回弹", CardElevationStage),
        EffectSpec(2, cat, "轻盈 2.5D 视差倾斜", "macOS / tvOS", "图鉴精选封面卡", "鼠标牵引轻盈倾斜 + 内部画面微视差与镜面扫光", SpecularTiltCardStage),
        EffectSpec(3, cat, "内图微推与参数滑出", "Editorial / Eagle", "网格与图鉴卡片", "外框固定，内图 1.06× 微推进并滑出光学 EXIF", EditorialMicroZoomStage),
        EffectSpec(4, cat, "弹性选框与波浪勾选", "Finder / Photos", "照片墙批量框选", "弹簧阻尼选框拖拽 + 卡片依次弹出动态勾选徽标", ElasticMarqueeCheckStage),
        EffectSpec(5, cat, "连拍堆叠扇形展开", "Apple Photos", "连拍堆叠卡片", "悬停或点击将隐藏连拍帧扇形微展预览厚度", BurstFanOutPeekStage),
        EffectSpec(6, cat, "FLIP 删图无缝补位", "Framer / Photos", "删除/入仓后网格重排", "移除卡片后其余照片沿平滑物理曲线自动补位", FlipSpatialReflowStage),
        EffectSpec(7, cat, "对角线交错波纹入场", "Linear / Craft", "切目录与筛选刷新", "对角线错峰 28ms 顺滑渐现，总耗时 < 340ms", DiagonalStaggerRevealStage),
        EffectSpec(8, cat, "点选阻尼回弹与描边", "Things 3 / Figma", "网格点选与批量加选", "机械阻尼微压回弹 + 顺时针绘制选中高亮边框", TactileSelectionRecoilStage),
    ]
