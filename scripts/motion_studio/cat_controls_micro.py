"""Category 5: Tactile Controls, Toggles & Micro-Interaction Feedback (#30 - #36)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen

from scripts.motion_studio.core import (
    BaseEffectStage,
    EffectSpec,
    SharedAssets,
    Spring,
    alpha_color,
    blend_color,
    clamp,
    draw_badge,
    draw_soft_shadow,
    out_back,
    out_cubic,
)


# ------------------------------------------------------------------------------
# #30 Liquid Tactile Spring Toggle Switch
# ------------------------------------------------------------------------------

class TactileSpringToggleStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._items = [
            {"label": "自动连拍堆叠（同秒连拍折叠）", "on": True, "pos": Spring(1.0, stiffness=380.0, damping=26.0, eps_x=0.004, eps_v=0.02), "squish": Spring(0.0, stiffness=500.0, damping=28.0, eps_x=0.01, eps_v=0.04)},
            {"label": "暗部提亮结果同步给 AI 识鸟", "on": False, "pos": Spring(0.0, stiffness=380.0, damping=26.0, eps_x=0.004, eps_v=0.02), "squish": Spring(0.0, stiffness=500.0, damping=28.0, eps_x=0.01, eps_v=0.04)},
            {"label": "分享导出时自动清除精确 GPS", "on": True, "pos": Spring(1.0, stiffness=380.0, damping=26.0, eps_x=0.004, eps_v=0.02), "squish": Spring(0.0, stiffness=500.0, damping=28.0, eps_x=0.01, eps_v=0.04)},
        ]
        self._pressed = -1
        self._caption_hint = "按住或点击开关：按压瞬间圆钮弹性压扁拉长，松手丝滑滑向另一端并渐变更色 · Space 全切换"

    def _rows(self, r: QRectF) -> list[tuple[QRectF, QRectF]]:
        w = 380.0
        x = r.center().x() - w * 0.5
        y0 = r.center().y() - 92.0
        out = []
        for i in range(len(self._items)):
            row = QRectF(x, y0 + i * 62.0, w, 50.0)
            sw = QRectF(row.right() - 62.0, row.center().y() - 14.0, 48.0, 28.0)
            out.append((row, sw))
        return out

    def replay(self) -> None:
        for it in self._items:
            it["on"] = not it["on"]
            it["pos"].set_target(1.0 if it["on"] else 0.0)
            it["squish"].snap(0.85)
            it["squish"].set_target(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        for i, (row, _sw) in enumerate(self._rows(QRectF(self.rect()))):
            if row.contains(e.position()):
                self._pressed = i
                self._items[i]["squish"].set_target(1.0)
                self.wake()
                return

    def mouseReleaseEvent(self, e) -> None:
        if self._pressed >= 0:
            it = self._items[self._pressed]
            it["on"] = not it["on"]
            it["pos"].set_target(1.0 if it["on"] else 0.0)
            it["squish"].set_target(0.0)
            self._pressed = -1
            self.wake()

    def step(self, dt: float) -> bool:
        a = False
        for it in self._items:
            a |= it["pos"].step(dt) | it["squish"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.Medium)
        for i, (row, sw) in enumerate(self._rows(rect)):
            it = self._items[i]
            draw_soft_shadow(painter, row, 12.0, elevation=0.3, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(row, 12.0, 12.0)

            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(row.left() + 18, row.top(), row.width() - 96, row.height()), Qt.AlignmentFlag.AlignVCenter, it["label"])

            p = clamp(it["pos"].value)
            sq = clamp(it["squish"].value)
            track_col = blend_color(QColor(tok.border_card), QColor(tok.primary), p)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track_col)
            painter.drawRoundedRect(sw, 14.0, 14.0)

            knob_h = 22.0
            knob_w = 22.0 + sq * 7.0 + min(5.0, abs(it["pos"].velocity) * 0.6)
            travel = sw.width() - 6.0 - knob_w
            kx = sw.left() + 3.0 + travel * p
            kr = QRectF(kx, sw.center().y() - knob_h * 0.5, knob_w, knob_h)
            draw_soft_shadow(painter, kr, 11.0, elevation=0.55, is_dark=True)
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawRoundedRect(kr, 11.0, 11.0)


# ------------------------------------------------------------------------------
# #31 Progressive Vector Checkmark Draw
# ------------------------------------------------------------------------------

class AnimatedCheckmarkDrawStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        labels = ["复制鸟种归类", "复制观鸟点与 GPS", "复制特征标签", "复制个人相册"]
        self._items = [
            {"label": lab, "checked": i < 2, "t": Spring(1.0 if i < 2 else 0.0, stiffness=320.0, damping=28.0, eps_x=0.004, eps_v=0.02), "pop": Spring(1.0, stiffness=480.0, damping=22.0, eps_x=0.004, eps_v=0.02)}
            for i, lab in enumerate(labels)
        ]
        self._caption_hint = "点击勾选行：方框轻盈弹性微缩，对勾矢量路径在 140ms 内从左至右一笔勾画完成 · Space 全切"

    def _rows(self, r: QRectF) -> list[QRectF]:
        w = 320.0
        x = r.center().x() - w * 0.5
        y0 = r.center().y() - 104.0
        return [QRectF(x, y0 + i * 52.0, w, 44.0) for i in range(len(self._items))]

    def _toggle(self, i: int) -> None:
        it = self._items[i]
        it["checked"] = not it["checked"]
        it["t"].set_target(1.0 if it["checked"] else 0.0)
        it["pop"].snap(0.86)
        it["pop"].set_target(1.0)
        self.wake()

    def replay(self) -> None:
        for i in range(len(self._items)):
            self._toggle(i)

    def mousePressEvent(self, e) -> None:
        for i, rc in enumerate(self._rows(QRectF(self.rect()))):
            if rc.contains(e.position()):
                self._toggle(i)
                return

    def step(self, dt: float) -> bool:
        a = False
        for it in self._items:
            a |= it["t"].step(dt) | it["pop"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        for i, rc in enumerate(self._rows(rect)):
            it = self._items[i]
            t = clamp(it["t"].value)
            sc = it["pop"].value
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(blend_color(QColor(tok.border_card), QColor(tok.primary_border), t), 1.0))
            painter.drawRoundedRect(rc, 10.0, 10.0)

            cx, cy = rc.left() + 26.0, rc.center().y()
            bs = 20.0 * sc
            br = QRectF(cx - bs * 0.5, cy - bs * 0.5, bs, bs)
            painter.setBrush(blend_color(QColor(tok.control_bg), QColor(tok.primary), t))
            painter.setPen(QPen(blend_color(QColor(tok.border_card), QColor(tok.primary), t), 1.4))
            painter.drawRoundedRect(br, 6.0, 6.0)

            if t > 0.04:
                # Draw progressive 2-segment vector checkmark path
                p0 = QPointF(cx - 4.8, cy + 0.3)
                p1 = QPointF(cx - 1.3, cy + 3.8)
                p2 = QPointF(cx + 5.2, cy - 3.6)
                pen = QPen(QColor(tok.on_primary), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                if t <= 0.42:
                    k = t / 0.42
                    painter.drawLine(p0, QPointF(p0.x() + (p1.x() - p0.x()) * k, p0.y() + (p1.y() - p0.y()) * k))
                else:
                    k = (t - 0.42) / 0.58
                    painter.drawLine(p0, p1)
                    painter.drawLine(p1, QPointF(p1.x() + (p2.x() - p1.x()) * k, p1.y() + (p2.y() - p1.y()) * k))

            f.setWeight(QFont.Weight.DemiBold if it["checked"] else QFont.Weight.Normal)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary if it["checked"] else tok.text_secondary))
            painter.drawText(QRectF(rc.left() + 48, rc.top(), rc.width() - 60, rc.height()), Qt.AlignmentFlag.AlignVCenter, it["label"])


# ------------------------------------------------------------------------------
# #32 Porcelain Sheen Sweep & Tactile Click Ripple Button
# ------------------------------------------------------------------------------

class PorcelainSheenButtonStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._labels = ["导入观鸟照片", "一键 AI 识鸟", "宋韵水印出图"]
        self._primary = [True, False, False]
        self._sweep = [-0.4, -0.4, -0.4]
        self._scale = [Spring(1.0, stiffness=480.0, damping=26.0, eps_x=0.004, eps_v=0.02) for _ in range(3)]
        self._ripples: list[list] = []  # [btn_idx, rel_x, rel_y, t]
        self._hov = -1
        self._caption_hint = "悬停按钮触发斜向瓷釉微光扫过；点击触发 0.96× 机械触感按压与柔光点击扩散 · Space 演示"

    def _rects(self, r: QRectF) -> list[QRectF]:
        w, h, gap = 152.0, 42.0, 22.0
        tot = w * 3 + gap * 2
        x0 = r.center().x() - tot * 0.5
        y = r.center().y() - h * 0.5 - 6.0
        return [QRectF(x0 + i * (w + gap), y, w, h) for i in range(3)]

    def replay(self) -> None:
        for i in range(3):
            self._sweep[i] = -0.35 - i * 0.25
        self._scale[0].snap(0.95)
        self._scale[0].set_target(1.0)
        self._ripples.append([0, 76.0, 21.0, 0.0])
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        hit = -1
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(e.position()):
                hit = i
                break
        if hit != self._hov:
            self._hov = hit
            if hit >= 0:
                self._sweep[hit] = -0.35
                self.wake()

    def mousePressEvent(self, e) -> None:
        for i, rc in enumerate(self._rects(QRectF(self.rect()))):
            if rc.contains(e.position()):
                self._scale[i].set_target(0.96)
                self._ripples.append([i, e.position().x() - rc.left(), e.position().y() - rc.top(), 0.0])
                self.wake()
                return

    def mouseReleaseEvent(self, e) -> None:
        for sp in self._scale:
            sp.set_target(1.0)
        self.wake()

    def step(self, dt: float) -> bool:
        a = False
        for i in range(3):
            a |= self._scale[i].step(dt)
            if -0.9 <= self._sweep[i] < 1.35:
                self._sweep[i] += dt * 2.4
                a = True
        kept = []
        for rp in self._ripples:
            rp[3] += dt * 2.6
            if rp[3] < 1.0:
                kept.append(rp)
                a = True
        self._ripples = kept
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.DemiBold)
        for i, base in enumerate(self._rects(rect)):
            sc = self._scale[i].value
            br = QRectF(base.center().x() - base.width() * sc * 0.5, base.center().y() - base.height() * sc * 0.5, base.width() * sc, base.height() * sc)
            draw_soft_shadow(painter, br, 11.0, elevation=0.55 if self._primary[i] else 0.3, is_dark=tok.is_dark)
            bg = QColor(tok.primary if self._primary[i] else tok.card_bg)
            fg = QColor(tok.on_primary if self._primary[i] else tok.text_primary)
            painter.setBrush(bg)
            painter.setPen(Qt.PenStyle.NoPen if self._primary[i] else QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(br, 11.0, 11.0)

            clip = QPainterPath()
            clip.addRoundedRect(br, 11.0, 11.0)
            painter.save()
            painter.setClipPath(clip)
            sp = self._sweep[i]
            if -0.25 <= sp <= 1.25:
                sx = br.left() + sp * br.width()
                g = QLinearGradient(sx - 36, br.top(), sx + 36, br.bottom())
                g.setColorAt(0.0, QColor(255, 255, 255, 0))
                g.setColorAt(0.5, QColor(255, 255, 255, 68 if self._primary[i] else (38 if tok.is_dark else 96)))
                g.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.fillRect(br, g)
            for rp in self._ripples:
                if rp[0] == i:
                    k = out_cubic(rp[3])
                    rad = 8.0 + k * br.width() * 0.78
                    col = QColor(255, 255, 255, int((1.0 - k) * 90)) if self._primary[i] else alpha_color(tok.primary, int((1.0 - k) * 75))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(col)
                    painter.drawEllipse(QPointF(br.left() + rp[1], br.top() + rp[2]), rad, rad)
            painter.restore()

            painter.setFont(f)
            painter.setPen(fg)
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, self._labels[i])


# ------------------------------------------------------------------------------
# #33 Async Morphing Action State Button (Idle -> Loading -> Done)
# ------------------------------------------------------------------------------

class MorphingActionButtonStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._state = "idle"  # idle | loading | done
        self._state_t = 0.0
        self._w = Spring(184.0, stiffness=330.0, damping=28.0)
        self._spin = 0.0
        self._caption_hint = "点击「一键入仓」按钮：胶囊宽度平滑收缩为旋转加载圆环，完成后展开翡翠绿成功态再回位 · Space 触发"

    def _trigger(self) -> None:
        self._state = "loading"
        self._state_t = 0.0
        self._w.set_target(46.0)
        self.wake()

    def replay(self) -> None:
        self._trigger()

    def mousePressEvent(self, e) -> None:
        self._trigger()

    def step(self, dt: float) -> bool:
        a = self._w.step(dt)
        if self._state == "loading":
            self._state_t += dt
            self._spin = (self._spin + dt * 380.0) % 360.0
            if self._state_t >= 0.95:
                self._state = "done"
                self._state_t = 0.0
                self._w.set_target(156.0)
            return True
        if self._state == "done":
            self._state_t += dt
            if self._state_t >= 1.15:
                self._state = "idle"
                self._w.set_target(184.0)
            return True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        w = max(44.0, self._w.value)
        h = 44.0
        br = QRectF(rect.center().x() - w * 0.5, rect.center().y() - h * 0.5 - 6.0, w, h)
        draw_soft_shadow(painter, br, 22.0, elevation=0.65, is_dark=tok.is_dark)
        bg = QColor("#10B981") if self._state == "done" else QColor(tok.primary)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(br, 22.0, 22.0)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor("#FFFFFF"))
        if self._state == "idle" and w > 120.0:
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, "一键归档入仓 (24 张)")
        elif self._state == "loading":
            arc_r = QRectF(br.center().x() - 10.0, br.center().y() - 10.0, 20.0, 20.0)
            pen = QPen(QColor(255, 255, 255, 70), 2.4)
            painter.setPen(pen)
            painter.drawEllipse(arc_r)
            pen2 = QPen(QColor("#FFFFFF"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen2)
            painter.drawArc(arc_r, int(-self._spin * 16), -110 * 16)
        elif self._state == "done" and w > 95.0:
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, "✓ 已入仓 24 张")


# ------------------------------------------------------------------------------
# #34 Spring Tag Chip Add / Remove Horizontal Flow
# ------------------------------------------------------------------------------

class SpringTagChipFlowStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._pool = ["飞羽展翅", "捕鱼瞬间", "倒影", "育雏", "枝头版", "求偶", "数毛精选", "逆光轮廓"]
        self._next_pool = 4
        self._chips: list[dict] = []
        for i in range(4):
            self._chips.append({"label": self._pool[i], "x": Spring(0.0, stiffness=330.0, damping=28.0), "sc": Spring(1.0, stiffness=400.0, damping=24.0, eps_x=0.01, eps_v=0.04), "init": False})
        self._caption_hint = "点击「+ 添加标签」或点击任意标签上的 × 移除：邻近标签胶囊水平丝滑让位收拢 · Space 演示"

    def _chip_width(self, label: str) -> float:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        return QFontMetrics(f).horizontalAdvance(label) + 38.0

    def _layout_targets(self, r: QRectF, snap_new: bool = True) -> QRectF:
        gap = 10.0
        widths = [self._chip_width(c["label"]) for c in self._chips]
        tot = sum(widths) + gap * max(0, len(widths) - 1)
        x = r.center().x() - tot * 0.5
        for c, w in zip(self._chips, widths):
            if not c["init"]:
                c["x"].snap(x)
                if snap_new:
                    c["sc"].snap(1.0)
                c["init"] = True
            else:
                c["x"].set_target(x)
            x += w + gap
        return QRectF(r.center().x() - 68.0, r.center().y() + 36.0, 136.0, 34.0)

    def _add_chip(self) -> None:
        if len(self._chips) >= 6:
            self._chips.pop(0)
        lab = self._pool[self._next_pool % len(self._pool)]
        self._next_pool += 1
        c = {"label": lab, "x": Spring(self.width() * 0.5, stiffness=330.0, damping=28.0), "sc": Spring(0.35, stiffness=400.0, damping=22.0, eps_x=0.01, eps_v=0.04), "init": False}
        c["sc"].set_target(1.0)
        self._chips.append(c)
        self._layout_targets(QRectF(self.rect()), snap_new=False)
        self.wake()

    def replay(self) -> None:
        self._add_chip()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        for c in self._chips:
            c["init"] = False

    def mousePressEvent(self, e) -> None:
        r = QRectF(self.rect())
        btn = self._layout_targets(r, snap_new=False)
        if btn.contains(e.position()):
            self._add_chip()
            return
        y = r.center().y() - 28.0
        for i, c in enumerate(self._chips):
            w = self._chip_width(c["label"])
            if QRectF(c["x"].value, y, w, 32.0).contains(e.position()) and len(self._chips) > 1:
                self._chips.pop(i)
                self._layout_targets(r, snap_new=False)
                self.wake()
                return

    def step(self, dt: float) -> bool:
        a = False
        for c in self._chips:
            a |= c["x"].step(dt) | c["sc"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        btn = self._layout_targets(rect)
        y = rect.center().y() - 28.0
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Medium)
        painter.setFont(f)
        for c in self._chips:
            w = self._chip_width(c["label"])
            sc = clamp(c["sc"].value, 0.2, 1.2)
            cr = QRectF(c["x"].value + w * (1.0 - sc) * 0.5, y + 16.0 * (1.0 - sc), w * sc, 32.0 * sc)
            painter.save()
            painter.setOpacity(clamp(sc))
            painter.setBrush(QColor(tok.primary_container))
            painter.setPen(QPen(QColor(tok.primary_border), 1.0))
            painter.drawRoundedRect(cr, cr.height() * 0.5, cr.height() * 0.5)
            painter.setPen(QColor(tok.on_primary_container))
            painter.drawText(cr.adjusted(10, 0, -22, 0), Qt.AlignmentFlag.AlignVCenter, c["label"])
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(cr.right() - 22, cr.top(), 18, cr.height()), Qt.AlignmentFlag.AlignCenter, "×")
            painter.restore()

        painter.setBrush(QColor(tok.primary))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(btn, 9.0, 9.0)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor(tok.on_primary))
        painter.drawText(btn, Qt.AlignmentFlag.AlignCenter, "+ 添加特征标签")


# ------------------------------------------------------------------------------
# #35 Magnetic Center-Detent Precision Slider + Floating Value Pill
# ------------------------------------------------------------------------------

class MagneticDetentSliderStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._val = Spring(0.0, stiffness=380.0, damping=28.0, eps_x=0.005, eps_v=0.02)  # -2.0 .. +2.0 EV
        self._bubble = Spring(0.0, stiffness=320.0, damping=25.0, eps_x=0.01, eps_v=0.04)
        self._dragging = False
        self._caption_hint = "拖动曝光滑块：靠近 0.0 EV 中点自动磁吸归零，拖动时上方浮起跟手读数气泡 · Space 演示"

    def _track(self, r: QRectF) -> QRectF:
        w = min(420.0, r.width() - 120.0)
        return QRectF(r.center().x() - w * 0.5, r.center().y() - 3.0, w, 6.0)

    def replay(self) -> None:
        self._val.set_target(1.45 if self._val.target < 0.2 else 0.0)
        self._bubble.set_target(1.0)
        self.wake()

    def _set_from_x(self, x: float) -> None:
        tr = self._track(QRectF(self.rect()))
        frac = clamp((x - tr.left()) / max(1.0, tr.width()), 0.0, 1.0)
        raw_ev = (frac - 0.5) * 4.0
        # Magnetic center detent around 0.0 EV
        if abs(raw_ev) < 0.18:
            raw_ev = 0.0
        self._val.set_target(raw_ev)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self._dragging = True
        self._bubble.set_target(1.0)
        self._set_from_x(e.position().x())

    def mouseMoveEvent(self, e) -> None:
        if self._dragging:
            self._set_from_x(e.position().x())

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging:
            self._dragging = False
            self._bubble.set_target(0.0)
            self.wake()

    def step(self, dt: float) -> bool:
        return self._val.step(dt) | self._bubble.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        tr = self._track(rect)
        # Background track + 0.0 center notch
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.border_card))
        painter.drawRoundedRect(tr, 3.0, 3.0)
        painter.setBrush(QColor(tok.text_muted))
        painter.drawRoundedRect(QRectF(tr.center().x() - 1.0, tr.top() - 5.0, 2.0, 16.0), 1.0, 1.0)

        frac = (clamp(self._val.value, -2.0, 2.0) + 2.0) / 4.0
        kx = tr.left() + tr.width() * frac
        # Active fill from center 0.0 to thumb
        cx = tr.center().x()
        fill = QRectF(min(cx, kx), tr.top(), abs(kx - cx), tr.height())
        painter.setBrush(QColor(tok.primary))
        painter.drawRoundedRect(fill, 3.0, 3.0)

        # Thumb knob
        bp = clamp(self._bubble.value)
        kr = 10.5 + 2.0 * bp
        thumb = QRectF(kx - kr, tr.center().y() - kr, kr * 2.0, kr * 2.0)
        draw_soft_shadow(painter, thumb, kr, elevation=0.6 + 0.5 * bp, is_dark=True)
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor(tok.primary), 2.2))
        painter.drawEllipse(thumb)

        # Floating value pill above thumb
        if bp > 0.02 or abs(self._val.value) > 0.01:
            vis = max(bp, 0.72)
            bw, bh = 74.0, 28.0
            by = tr.top() - 44.0 + (1.0 - vis) * 10.0
            pr = QRectF(kx - bw * 0.5, by, bw, bh)
            painter.save()
            painter.setOpacity(vis)
            draw_badge(painter, pr, f"{self._val.value:+.2f} EV", QColor(tok.primary), QColor(tok.on_primary), pixel_size=11)
            painter.restore()

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_muted))
        for val, lbl in ((-2.0, "-2.0 EV"), (0.0, "0.0 原片"), (2.0, "+2.0 EV")):
            tx = tr.left() + tr.width() * ((val + 2.0) / 4.0)
            painter.drawText(QRectF(tx - 34, tr.bottom() + 14, 68, 18), Qt.AlignmentFlag.AlignCenter, lbl)


# ------------------------------------------------------------------------------
# #36 macOS Gentle Damped Validation Shake
# ------------------------------------------------------------------------------

class GentleShakeValidationStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._shake_t = 1.0
        self._caption_hint = "点击「确认直达」模拟空路径/非法鸟种名校验：输入框执行 3 周期阻尼轻颤并柔亮珊瑚红提示 · Space 演示"

    def replay(self) -> None:
        self._shake_t = 0.0
        self.wake()

    def mousePressEvent(self, e) -> None:
        self.replay()

    def step(self, dt: float) -> bool:
        if self._shake_t < 1.0:
            self._shake_t = min(1.0, self._shake_t + dt / 0.34)
            return True
        return False

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        k = clamp(self._shake_t)
        decay = (1.0 - k) ** 1.7
        dx = math.sin(k * math.pi * 6.0) * 9.0 * decay if k < 1.0 else 0.0
        err_a = decay if k < 1.0 else 0.0

        box = QRectF(rect.center().x() - 195.0 + dx, rect.center().y() - 36.0, 390.0, 44.0)
        bd = blend_color(QColor(tok.border_card), QColor("#EF4444"), min(1.0, err_a * 1.4))
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(bd, 1.2 + 1.0 * err_a))
        painter.drawRoundedRect(box, 10.0, 10.0)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(box.adjusted(14, 0, -96, 0), Qt.AlignmentFlag.AlignVCenter, "Z:\\不存在的观鸟目录\\2026...")

        btn = QRectF(box.right() - 86.0, box.top() + 6.0, 80.0, 32.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.primary))
        painter.drawRoundedRect(btn, 8.0, 8.0)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor(tok.on_primary))
        painter.drawText(btn, Qt.AlignmentFlag.AlignCenter, "确认直达")

        if err_a > 0.02:
            fe = QFont("Microsoft YaHei UI")
            fe.setPixelSize(11)
            painter.setFont(fe)
            painter.setPen(QColor(239, 68, 68, int(round(min(1.0, err_a * 1.5) * 240))))
            painter.drawText(QRectF(box.left() + 4, box.bottom() + 8, box.width(), 20), Qt.AlignmentFlag.AlignVCenter, "未找到该本地目录，请检查盘符或路径拼写")


def get_specs() -> list[EffectSpec]:
    cat = "控件与微交互反馈"
    return [
        EffectSpec(30, cat, "液态磁吸开关", "iOS / macOS Toggle", "设置项与同步开关", "按压圆钮弹性压扁，松手丝滑滑移并渐变更色", TactileSpringToggleStage),
        EffectSpec(31, cat, "丝滑勾选描边动画", "Things 3 Checkbox", "元数据复制/导出勾选", "方框轻弹 + 矢量对勾路径 140ms 顺滑一笔勾出", AnimatedCheckmarkDrawStage),
        EffectSpec(32, cat, "瓷釉微光与触感按压", "Linear / macOS Button", "顶部主要操作按钮", "悬停斜向瓷釉扫光 + 按压 0.96× 回弹与点击柔波", PorcelainSheenButtonStage),
        EffectSpec(33, cat, "异步按钮态变胶囊", "Stripe / Craft Button", "导入/入仓/AI 识别按钮", "胶囊宽度平滑收缩为加载环，完成后展成翡翠成功态", MorphingActionButtonStage),
        EffectSpec(34, cat, "标签胶囊弹入与让位", "Notion / Craft Chips", "特征标签与相册胶囊", "增删标签时新胶囊弹入，邻近标签丝滑水平让位", SpringTagChipFlowStage),
        EffectSpec(35, cat, "中点磁吸微调滑块", "Lightroom / Photos Slider", "曝光提亮与尺寸滑块", "靠近 0.0 EV 中点自动磁吸归零 + 浮起读数气泡", MagneticDetentSliderStage),
        EffectSpec(36, cat, "非法输入阻尼轻颤", "macOS Login Shake", "路径直达与表单校验", "3 周期阻尼轻颤 + 珊瑚红柔边提示错误字段", GentleShakeValidationStage),
    ]
