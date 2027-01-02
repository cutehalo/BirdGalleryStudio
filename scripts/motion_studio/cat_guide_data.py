"""Category 7: Bird Field Guide, Species Scrubber & Data Visualization Motion (#44 - #50)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient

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
    out_cubic,
    out_quart,
)


# ------------------------------------------------------------------------------
# #44 Mechanical Rolling Odometer Counter
# ------------------------------------------------------------------------------

class RollingOdometerCounterStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._presets = [328, 412, 865, 1428, 1508]
        self._idx = 1
        self._digits = [Spring(float(d), stiffness=185.0, damping=24.0, eps_x=0.005, eps_v=0.02) for d in (0, 4, 1, 2)]
        self._caption_hint = "点击下方数值按钮或按 Space：每一位数字独立垂直滚轮翻转，适合图鉴点亮种数与总数统计"

    def _set_val(self, val: int) -> None:
        v = max(0, min(9999, int(val)))
        ds = [(v // 1000) % 10, (v // 100) % 10, (v // 10) % 10, v % 10]
        for i, d in enumerate(ds):
            self._digits[i].set_target(float(d))
        self.wake()

    def replay(self) -> None:
        self._idx = (self._idx + 1) % len(self._presets)
        self._set_val(self._presets[self._idx])

    def _btns(self, r: QRectF) -> list[QRectF]:
        w, gap = 82.0, 10.0
        tot = w * len(self._presets) + gap * (len(self._presets) - 1)
        x0 = r.center().x() - tot * 0.5
        y = r.center().y() + 68.0
        return [QRectF(x0 + i * (w + gap), y, w, 32.0) for i in range(len(self._presets))]

    def mousePressEvent(self, e) -> None:
        for i, br in enumerate(self._btns(QRectF(self.rect()))):
            if br.contains(e.position()):
                self._idx = i
                self._set_val(self._presets[i])
                return
        self.replay()

    def step(self, dt: float) -> bool:
        a = False
        for sp in self._digits:
            a |= sp.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        card = QRectF(rect.center().x() - 184.0, rect.center().y() - 92.0, 368.0, 130.0)
        draw_soft_shadow(painter, card, 16.0, elevation=0.5, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(card, 16.0, 16.0)

        fl = QFont("Microsoft YaHei UI")
        fl.setPixelSize(11)
        painter.setFont(fl)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(QRectF(card.left(), card.top() + 16, card.width(), 18), Qt.AlignmentFlag.AlignCenter, "个人中国野鸟图鉴 · 已点亮种数")

        fd = QFont("Segoe UI")
        fd.setPixelSize(46)
        fd.setWeight(QFont.Weight.Bold)
        painter.setFont(fd)
        digit_w, digit_h = 34.0, 56.0
        start_x = card.center().x() - 2.0 * digit_w - 22.0
        top_y = card.top() + 44.0
        for i, sp in enumerate(self._digits):
            slot = QRectF(start_x + i * digit_w, top_y, digit_w, digit_h)
            painter.save()
            painter.setClipRect(slot)
            val = sp.value
            base = int(math.floor(val))
            frac = val - base
            for offset in (-1, 0, 1):
                d = (base + offset) % 10
                y = top_y + (offset - frac) * digit_h
                painter.setPen(QColor(tok.primary if i >= 2 else tok.text_primary))
                painter.drawText(QRectF(slot.left(), y, digit_w, digit_h), Qt.AlignmentFlag.AlignCenter, str(d))
            painter.restore()
        fl2 = QFont("Microsoft YaHei UI")
        fl2.setPixelSize(15)
        fl2.setWeight(QFont.Weight.DemiBold)
        painter.setFont(fl2)
        painter.setPen(QColor(tok.text_secondary))
        painter.drawText(QRectF(start_x + 4 * digit_w + 8, top_y + 18, 42, 28), Qt.AlignmentFlag.AlignVCenter, "种")

        for i, br in enumerate(self._btns(rect)):
            draw_pill_button(painter, br, f"{self._presets[i]} 种", tok, active=(i == self._idx))


# ------------------------------------------------------------------------------
# #45 Subtle Lifer Species Unlock Radial Illumination
# ------------------------------------------------------------------------------

class SubtleLiferUnlockStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._unlocked = [False, False, False]
        self._bloom = [Spring(0.0, stiffness=140.0, damping=22.0, eps_x=0.005, eps_v=0.02) for _ in range(3)]
        self._caption_hint = "点击灰阶未点亮鸟种卡：色彩自画心向四周柔和晕染点亮，并浮现克制的「新记录」角标（零浮夸特效） · Space 演示"

    def _rects(self, r: QRectF) -> list[QRectF]:
        w, h, gap = 204.0, 212.0, 22.0
        tot = w * 3 + gap * 2
        x0 = r.center().x() - tot * 0.5
        y = r.center().y() - h * 0.5 - 6.0
        return [QRectF(x0 + i * (w + gap), y, w, h) for i in range(3)]

    def _toggle(self, i: int) -> None:
        self._unlocked[i] = not self._unlocked[i]
        self._bloom[i].set_target(1.0 if self._unlocked[i] else 0.0)
        self.wake()

    def replay(self) -> None:
        nxt = not all(self._unlocked)
        for i in range(3):
            self._unlocked[i] = nxt
            self._bloom[i].set_target(1.0 if nxt else 0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        for i, cr in enumerate(self._rects(QRectF(self.rect()))):
            if cr.contains(e.position()):
                self._toggle(i)
                return

    def step(self, dt: float) -> bool:
        a = False
        for sp in self._bloom:
            a |= sp.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(13)
        f1.setWeight(QFont.Weight.DemiBold)
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(10)
        for i, cr in enumerate(self._rects(rect)):
            p = clamp(self._bloom[i].value)
            ph = self.assets.photos[i + 9]
            mono = self.assets.get_mono(i + 9)
            draw_soft_shadow(painter, cr, 12.0, elevation=0.35 + 0.55 * p, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(blend_color(QColor(tok.border_card), QColor(tok.primary), p), 1.0 + 0.7 * p))
            painter.drawRoundedRect(cr, 12.0, 12.0)

            img_r = cr.adjusted(8, 8, -8, -50)
            painter.drawPixmap(img_r, mono, QRectF(mono.rect()))
            if p > 0.01:
                # Radial circular clip expanding smoothly from image center!
                max_rad = math.hypot(img_r.width(), img_r.height()) * 0.56
                rad = max_rad * out_cubic(p)
                painter.save()
                clip = QPainterPath()
                clip.addEllipse(img_r.center(), rad, rad)
                painter.setClipPath(clip)
                painter.drawPixmap(img_r, ph["thumb"], QRectF(ph["thumb"].rect()))
                painter.restore()
                if 0.05 < p < 0.92:
                    edge_a = int(round(math.sin(p * math.pi) * 145))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(alpha_color(tok.primary, edge_a), 2.0))
                    painter.drawEllipse(img_r.center(), rad, rad)
                if p > 0.35:
                    painter.save()
                    painter.setOpacity(clamp((p - 0.35) / 0.65))
                    draw_badge(painter, QRectF(img_r.right() - 56, img_r.top() + 8, 48, 20), "已点亮", QColor(tok.primary), QColor(tok.on_primary), pixel_size=10)
                    painter.restore()

            painter.setFont(f1)
            painter.setPen(QColor(tok.text_primary if p > 0.4 else tok.text_muted))
            painter.drawText(QRectF(cr.left() + 10, cr.bottom() - 42, cr.width() - 20, 18), Qt.AlignmentFlag.AlignVCenter, ph["name"])
            painter.setFont(f2)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(cr.left() + 10, cr.bottom() - 23, cr.width() - 20, 15), Qt.AlignmentFlag.AlignVCenter, ph["taxonomy"])


# ------------------------------------------------------------------------------
# #46 Floating Circular Sprite Species Scrubber
# ------------------------------------------------------------------------------

class FloatingSpriteScrubberStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._species = [self.assets.photos[i] for i in range(8)]
        self._frac = Spring(0.25, stiffness=280.0, damping=26.0, eps_x=0.002, eps_v=0.01)
        self._vis = Spring(1.0, stiffness=280.0, damping=25.0, eps_x=0.01, eps_v=0.04)
        self._dragging = False
        self._caption_hint = "在右侧索引轴上拖动或点击：圆形鸟种徽章以柔和阻尼跟手滑动，快速定位不同目·科鸟种 · Space 滑行"

    def _rail(self, r: QRectF) -> QRectF:
        return QRectF(r.right() - 48.0, r.top() + 36.0, 22.0, r.height() - 88.0)

    def replay(self) -> None:
        self._frac.set_target(0.86 if self._frac.target < 0.5 else 0.14)
        self._vis.set_target(1.0)
        self.wake()

    def _set_y(self, y: float) -> None:
        rail = self._rail(QRectF(self.rect()))
        self._frac.set_target(clamp((y - rail.top()) / max(1.0, rail.height()), 0.0, 1.0))
        self._vis.set_target(1.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self._dragging = True
        self._set_y(e.position().y())

    def mouseMoveEvent(self, e) -> None:
        if self._dragging:
            self._set_y(e.position().y())

    def mouseReleaseEvent(self, e) -> None:
        self._dragging = False

    def step(self, dt: float) -> bool:
        return self._frac.step(dt) | self._vis.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        # Subtle photo wall preview on the left
        grid_r = rect.adjusted(36, 30, -96, -44)
        painter.setBrush(QColor(tok.chrome_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(grid_r, 12.0, 12.0)

        frac = clamp(self._frac.value)
        idx = min(len(self._species) - 1, int(frac * len(self._species)))
        sp = self._species[idx]
        # Highlight current species photo band
        cols = 3
        cw = (grid_r.width() - 48.0) / cols
        ch = 112.0
        for k in range(6):
            cr = QRectF(grid_r.left() + 14 + (k % cols) * (cw + 10), grid_r.top() + 44 + (k // cols) * (ch + 12), cw, ch)
            ph = self.assets.photos[(idx + k) % len(self.assets.photos)]
            painter.drawPixmap(cr, ph["thumb"], QRectF(ph["thumb"].rect()))
        fh = QFont("Microsoft YaHei UI")
        fh.setPixelSize(12)
        fh.setWeight(QFont.Weight.DemiBold)
        painter.setFont(fh)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(grid_r.left() + 16, grid_r.top() + 12, grid_r.width() - 32, 22), Qt.AlignmentFlag.AlignVCenter, f"当前滚动区段：{sp['taxonomy']}  ›  {sp['name']}")

        # Right scrubber rail + dots
        rail = self._rail(rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.control_bg))
        painter.drawRoundedRect(QRectF(rail.center().x() - 3.0, rail.top(), 6.0, rail.height()), 3.0, 3.0)
        for i in range(len(self._species)):
            dy = rail.top() + (i + 0.5) / len(self._species) * rail.height()
            painter.setBrush(QColor(tok.primary if i == idx else tok.text_muted))
            painter.drawEllipse(QPointF(rail.center().x(), dy), 3.2 if i == idx else 2.0, 3.2 if i == idx else 2.0)

        cy = rail.top() + frac * rail.height()
        # Floating circular bird badge bubble attached left of thumb
        pill_w, pill_h = 186.0, 56.0
        pr = QRectF(rail.left() - pill_w - 14.0, clamp(cy - pill_h * 0.5, rail.top(), rail.bottom() - pill_h), pill_w, pill_h)
        draw_soft_shadow(painter, pr, 28.0, elevation=1.1, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.primary_border), 1.3))
        painter.drawRoundedRect(pr, 28.0, 28.0)

        # Circular sprite / photo avatar
        av_r = QRectF(pr.left() + 7.0, pr.top() + 7.0, 42.0, 42.0)
        sp_pm = self.assets.get_species_pixmap(sp["name"], 38)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.primary), 1.6))
        painter.drawEllipse(av_r)
        if sp_pm is not None:
            painter.drawPixmap(av_r.adjusted(3, 3, -3, -3), sp_pm, QRectF(sp_pm.rect()))
        else:
            draw_rounded_pixmap(painter, av_r.adjusted(2, 2, -2, -2), sp["thumb"], 19.0)

        painter.setFont(fh)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(av_r.right() + 10, pr.top() + 9, pr.width() - 68, 20), Qt.AlignmentFlag.AlignVCenter, sp["name"])
        fs = QFont("Microsoft YaHei UI")
        fs.setPixelSize(10)
        painter.setFont(fs)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(QRectF(av_r.right() + 10, pr.top() + 29, pr.width() - 68, 16), Qt.AlignmentFlag.AlignVCenter, sp["taxonomy"])


# ------------------------------------------------------------------------------
# #47 Animated Radial Field-Guide Completion Ring
# ------------------------------------------------------------------------------

class RadialCompletionRingStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._regions = [
            ("全国生涯", 428, 1508),
            ("北京地区", 214, 526),
            ("云南高黎贡", 186, 680),
            ("福建沿海", 162, 410),
        ]
        self._idx = 0
        self._pct = Spring(428 / 1508.0, stiffness=180.0, damping=23.0, eps_x=0.002, eps_v=0.01)
        self._caption_hint = "点击不同地区按钮切换：圆角进度环带丝滑扫动，中央同步滚动百分比与点亮种数 · Space 切换地区"

    def _select(self, i: int) -> None:
        self._idx = i % len(self._regions)
        _, got, tot = self._regions[self._idx]
        self._pct.set_target(got / float(tot))
        self.wake()

    def replay(self) -> None:
        self._select(self._idx + 1)

    def _btns(self, r: QRectF) -> list[QRectF]:
        w, gap = 100.0, 10.0
        tot = w * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y = r.bottom() - 84.0
        return [QRectF(x0 + i * (w + gap), y, w, 32.0) for i in range(4)]

    def mousePressEvent(self, e) -> None:
        for i, br in enumerate(self._btns(QRectF(self.rect()))):
            if br.contains(e.position()):
                self._select(i)
                return
        self.replay()

    def step(self, dt: float) -> bool:
        return self._pct.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        rad = 84.0
        cx, cy = rect.center().x(), rect.center().y() - 28.0
        ring_r = QRectF(cx - rad, cy - rad, rad * 2.0, rad * 2.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.control_bg), 14.0))
        painter.drawEllipse(ring_r)

        p = clamp(self._pct.value)
        pen = QPen(QColor(tok.primary), 14.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(ring_r, 90 * 16, int(round(-360.0 * p * 16.0)))

        name, got, tot = self._regions[self._idx]
        f1 = QFont("Segoe UI")
        f1.setPixelSize(34)
        f1.setWeight(QFont.Weight.Bold)
        painter.setFont(f1)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(cx - 72, cy - 28, 144, 40), Qt.AlignmentFlag.AlignCenter, f"{p * 100.0:.1f}%")
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(11)
        painter.setFont(f2)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(QRectF(cx - 72, cy + 16, 144, 20), Qt.AlignmentFlag.AlignCenter, f"{name} · {got}/{tot} 种")

        for i, br in enumerate(self._btns(rect)):
            draw_pill_button(painter, br, self._regions[i][0], tok, active=(i == self._idx))


# ------------------------------------------------------------------------------
# #48 Staggered Monthly Birding Bar Chart + Gliding Hover Callout
# ------------------------------------------------------------------------------

class StaggeredBarChartStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._datasets = {
            "2026 年": [18, 26, 48, 72, 64, 38, 29, 35, 58, 66, 44, 22],
            "2025 年": [12, 19, 34, 52, 59, 41, 24, 28, 46, 54, 31, 16],
        }
        self._year = "2026 年"
        self._bars = [Spring(0.0, stiffness=250.0, damping=23.0, eps_x=0.05, eps_v=0.2) for _ in range(12)]
        self._hov = -1
        self._tip_x = Spring(0.0, stiffness=380.0, damping=30.0)
        self._tip_a = Spring(0.0, stiffness=290.0, damping=26.0, eps_x=0.01, eps_v=0.04)
        self._caption_hint = "切换年度查看月度记录鸟种柱状图弹性生长，悬停任意柱体滑出悬浮读数标 · Space 切换年份"

    def on_activate(self) -> None:
        self._load_year(self._year, from_zero=True)

    def _load_year(self, yr: str, *, from_zero: bool = False) -> None:
        self._year = yr
        vals = self._datasets[yr]
        for i, v in enumerate(vals):
            if from_zero:
                self._bars[i].snap(0.0)
            self._bars[i].set_target(float(v))
        self.wake()

    def replay(self) -> None:
        nxt = "2025 年" if self._year == "2026 年" else "2026 年"
        self._load_year(nxt, from_zero=False)

    def _chart_box(self, r: QRectF) -> QRectF:
        return QRectF(r.center().x() - 270.0, r.center().y() - 96.0, 540.0, 188.0)

    def _year_btns(self, r: QRectF) -> list[QRectF]:
        return [QRectF(r.center().x() - 92, r.top() + 22, 86, 30), QRectF(r.center().x() + 6, r.top() + 22, 86, 30)]

    def mouseMoveEvent(self, e) -> None:
        cb = self._chart_box(QRectF(self.rect()))
        if cb.contains(e.position()):
            step_w = cb.width() / 12.0
            idx = int(clamp((e.position().x() - cb.left()) // step_w, 0, 11))
            if idx != self._hov or self._tip_a.target < 0.5:
                self._hov = idx
                tx = cb.left() + (idx + 0.5) * step_w
                if self._tip_a.value < 0.05:
                    self._tip_x.snap(tx)
                else:
                    self._tip_x.set_target(tx)
                self._tip_a.set_target(1.0)
                self.wake()
            return
        if self._tip_a.target > 0.0:
            self._hov = -1
            self._tip_a.set_target(0.0)
            self.wake()

    def leaveEvent(self, e) -> None:
        self._hov = -1
        self._tip_a.set_target(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        b0, b1 = self._year_btns(QRectF(self.rect()))
        if b0.contains(e.position()):
            self._load_year("2026 年")
        elif b1.contains(e.position()):
            self._load_year("2025 年")
        else:
            self.replay()

    def step(self, dt: float) -> bool:
        a = self._tip_x.step(dt) | self._tip_a.step(dt)
        for sp in self._bars:
            a |= sp.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        b0, b1 = self._year_btns(rect)
        draw_pill_button(painter, b0, "2026 年", tok, active=(self._year == "2026 年"))
        draw_pill_button(painter, b1, "2025 年", tok, active=(self._year == "2025 年"))

        cb = self._chart_box(rect)
        painter.setPen(QPen(QColor(tok.border_subtle), 0.9))
        for k in range(4):
            gy = cb.top() + k * (cb.height() / 3.0)
            painter.drawLine(QPointF(cb.left(), gy), QPointF(cb.right(), gy))

        step_w = cb.width() / 12.0
        bar_w = step_w * 0.54
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(10)
        painter.setFont(f)
        for i in range(12):
            v = max(0.0, self._bars[i].value)
            bh = (v / 80.0) * cb.height()
            bx = cb.left() + i * step_w + (step_w - bar_w) * 0.5
            br = QRectF(bx, cb.bottom() - bh, bar_w, bh)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tok.primary) if i == self._hov else alpha_color(tok.primary, 175))
            painter.drawRoundedRect(br, 5.0, 5.0)
            painter.setPen(QColor(tok.text_primary if i == self._hov else tok.text_muted))
            painter.drawText(QRectF(cb.left() + i * step_w, cb.bottom() + 6, step_w, 16), Qt.AlignmentFlag.AlignCenter, f"{i + 1}月")

        if self._tip_a.value > 0.02 and self._hov >= 0:
            val = self._datasets[self._year][self._hov]
            ty = cb.bottom() - (self._bars[self._hov].value / 80.0) * cb.height() - 32.0
            painter.save()
            painter.setOpacity(clamp(self._tip_a.value))
            draw_badge(painter, QRectF(self._tip_x.value - 46, max(cb.top() - 26, ty), 92, 24), f"{self._hov + 1}月 · {val} 种", QColor(tok.popup_bg), QColor(tok.text_primary), border=QColor(tok.primary_border))
            painter.restore()


# ------------------------------------------------------------------------------
# #49 Multi-Filter Pill Cascade & Photo Grid Reflow
# ------------------------------------------------------------------------------

class FilterPillCascadeStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._filters = [
            ("classified", "仅看已归类", False),
            ("burst", "连拍组", False),
            ("sharp", "锐利焦点", False),
            ("y2026", "2026 年", False),
        ]
        self._active = [False, False, False, False]
        self._alphas = [Spring(1.0, stiffness=280.0, damping=26.0, eps_x=0.01, eps_v=0.04) for _ in range(8)]
        self._caption_hint = "点击顶部组合筛选胶囊：符合条件的照片流畅保留高亮，不匹配卡片柔和退隐 · Space 组合演示"

    def _matches(self, i: int) -> bool:
        ph = self.assets.photos[i]
        if self._active[0] and not ph["classified"]:
            return False
        if self._active[1] and ph["burst"] <= 0:
            return False
        if self._active[2] and not ph["sharp"]:
            return False
        if self._active[3] and ph["year"] != 2026:
            return False
        return True

    def _sync(self) -> None:
        for i in range(8):
            self._alphas[i].set_target(1.0 if self._matches(i) else 0.16)
        self.wake()

    def replay(self) -> None:
        if not any(self._active):
            self._active = [False, True, False, False]
        elif self._active[1]:
            self._active = [True, False, True, True]
        else:
            self._active = [False, False, False, False]
        self._sync()

    def _pill_rects(self, r: QRectF) -> list[QRectF]:
        w, gap = 104.0, 10.0
        tot = w * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y = r.top() + 24.0
        return [QRectF(x0 + i * (w + gap), y, w, 30.0) for i in range(4)]

    def mousePressEvent(self, e) -> None:
        for i, pr in enumerate(self._pill_rects(QRectF(self.rect()))):
            if pr.contains(e.position()):
                self._active[i] = not self._active[i]
                self._sync()
                return

    def step(self, dt: float) -> bool:
        a = False
        for sp in self._alphas:
            a |= sp.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, pr in enumerate(self._pill_rects(rect)):
            draw_pill_button(painter, pr, self._filters[i][1], tok, active=self._active[i])

        cols = 4
        gap = 14.0
        cw = min(158.0, (rect.width() - 88.0 - gap * 3) / 4.0)
        ch = cw * 0.80
        tot_w = cols * cw + 3 * gap
        x0 = rect.center().x() - tot_w * 0.5
        y0 = rect.top() + 74.0
        matched = sum(1 for i in range(8) if self._matches(i))
        for i in range(8):
            al = clamp(self._alphas[i].value, 0.14, 1.0)
            sc = 0.94 + 0.06 * al
            base = QRectF(x0 + (i % cols) * (cw + gap), y0 + (i // cols) * (ch + gap), cw, ch)
            cr = QRectF(base.center().x() - cw * sc * 0.5, base.center().y() - ch * sc * 0.5, cw * sc, ch * sc)
            ph = self.assets.photos[i]
            painter.save()
            painter.setOpacity(al)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.primary_border if (al > 0.7 and any(self._active)) else tok.border_card), 1.2 if al > 0.7 else 1.0))
            painter.drawRoundedRect(cr, 10.0, 10.0)
            painter.drawPixmap(cr.adjusted(5, 5, -5, -22), ph["thumb"], QRectF(ph["thumb"].rect()))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(10)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(cr.left() + 6, cr.bottom() - 20, cr.width() - 12, 16), Qt.AlignmentFlag.AlignCenter, ph["name"])
            painter.restore()
        draw_badge(painter, QRectF(rect.center().x() - 62, y0 + 2 * ch + gap + 14, 124, 24), f"匹配 {matched} / 8 张", QColor(tok.primary_container), QColor(tok.on_primary_container))


# ------------------------------------------------------------------------------
# #50 Undo / Redo Timeline Snap & Metadata Row Pulse
# ------------------------------------------------------------------------------

class UndoRedoTimelineFeedbackStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._history = [
            ("普通翠鸟", "北京 · 圆明园", "飞羽 / 捕鱼"),
            ("蓝耳翠鸟", "北京 · 奥森", "飞羽 / 枝头"),
            ("待归类", "未填写观鸟点", "无标签"),
        ]
        self._hidx = 0
        self._pill_t = 0.0
        self._pill_msg = "↶ 已撤销鸟种修改（Ctrl+Z）"
        self._spin_dir = -1
        self._row_pulse = 0.0
        self._caption_hint = "点击「↶ 撤销」或「↷ 重做」：顶部提示胶囊带回旋微动效弹出，同时右侧元数据栏柔亮高亮提示变更字段 · Space 演示"

    def _trigger(self, delta: int) -> None:
        nxt = (self._hidx + delta) % len(self._history)
        self._hidx = nxt
        self._spin_dir = -1 if delta > 0 else 1
        self._pill_msg = "↶ 已撤销元数据修改 (Ctrl+Z)" if delta > 0 else "↷ 已重做元数据修改 (Ctrl+Y)"
        self._pill_t = 1.0
        self._row_pulse = 1.0
        self.wake()

    def replay(self) -> None:
        self._trigger(1)

    def _btns(self, r: QRectF) -> tuple[QRectF, QRectF]:
        y = r.bottom() - 86.0
        return QRectF(r.center().x() - 126, y, 118, 34), QRectF(r.center().x() + 8, y, 118, 34)

    def mousePressEvent(self, e) -> None:
        b0, b1 = self._btns(QRectF(self.rect()))
        if b0.contains(e.position()):
            self._trigger(1)
        elif b1.contains(e.position()):
            self._trigger(-1)
        else:
            self._trigger(1)

    def step(self, dt: float) -> bool:
        a = False
        if self._pill_t > 0.0:
            self._pill_t = max(0.0, self._pill_t - dt * 0.72)
            a = True
        if self._row_pulse > 0.0:
            self._row_pulse = max(0.0, self._row_pulse - dt * 1.45)
            a = True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        card = QRectF(rect.center().x() - 210.0, rect.center().y() - 78.0, 420.0, 154.0)
        draw_soft_shadow(painter, card, 14.0, elevation=0.5, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(card, 14.0, 14.0)

        draw_rounded_pixmap(painter, QRectF(card.left() + 14, card.top() + 18, 134, 118), self.assets.photos[0]["thumb"], 10.0)
        sp, loc, tags = self._history[self._hidx]
        rows = [("当前鸟种", sp), ("观鸟点", loc), ("特征标签", tags)]
        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(11)
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(12)
        f2.setWeight(QFont.Weight.DemiBold)
        for i, (k, v) in enumerate(rows):
            rr = QRectF(card.left() + 162, card.top() + 20 + i * 38, card.width() - 176, 32)
            if self._row_pulse > 0.02:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(alpha_color(tok.primary, int(round(self._row_pulse * 52))))
                painter.drawRoundedRect(rr, 7.0, 7.0)
            painter.setFont(f1)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(rr.left() + 8, rr.top(), 62, rr.height()), Qt.AlignmentFlag.AlignVCenter, k)
            painter.setFont(f2)
            painter.setPen(QColor(tok.primary if (i == 0 and self._row_pulse > 0.2) else tok.text_primary))
            painter.drawText(QRectF(rr.left() + 74, rr.top(), rr.width() - 80, rr.height()), Qt.AlignmentFlag.AlignVCenter, v)

        if self._pill_t > 0.02:
            appear = out_quart(min(1.0, (1.0 - self._pill_t) * 5.0))
            fade = min(1.0, self._pill_t * 3.0)
            al = appear * fade
            pr = QRectF(rect.center().x() - 134, rect.top() + 22.0 + (1.0 - appear) * -10.0, 268.0, 36.0)
            painter.save()
            painter.setOpacity(al)
            draw_soft_shadow(painter, pr, 18.0, elevation=0.8, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.popup_bg))
            painter.setPen(QPen(QColor(tok.primary_border), 1.1))
            painter.drawRoundedRect(pr, 18.0, 18.0)
            painter.setFont(f2)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(pr, Qt.AlignmentFlag.AlignCenter, self._pill_msg)
            painter.restore()

        b0, b1 = self._btns(rect)
        draw_pill_button(painter, b0, "↶ 撤销 Ctrl+Z", tok, primary=True)
        draw_pill_button(painter, b1, "↷ 重做 Ctrl+Y", tok)


def get_specs() -> list[EffectSpec]:
    cat = "鸟种图鉴与数据"
    return [
        EffectSpec(44, cat, "滚动数字翻牌计数", "Stripe / Apple Health", "图鉴点亮种数与总数", "每位数字独立机械滚轮垂直翻转，清爽利落", RollingOdometerCounterStage),
        EffectSpec(45, cat, "生涯图鉴径向点亮", "Editorial Lifer Unlock", "首次记录新鸟种点亮", "由画心向外径向恢复实拍色彩 + 淡入「已点亮」徽标", SubtleLiferUnlockStage),
        EffectSpec(46, cat, "圆形鸟种浮动索引轴", "macOS / Contacts Index", "照片墙右侧鸟种索引", "圆形鸟种图标气泡阻尼跟手滑动，精准跳转目·科", FloatingSpriteScrubberStage),
        EffectSpec(47, cat, "环形图鉴完成度进度", "Apple Activity Ring", "地区统计与年度报告", "圆头弧线平滑扫动与中央百分比同步滚动", RadialCompletionRingStage),
        EffectSpec(48, cat, "月度统计柱状弹性生长", "Linear Insights", "观鸟足迹年度图表", "12 个月记录柱弹簧跃升 + 悬停跟手读数气泡", StaggeredBarChartStage),
        EffectSpec(49, cat, "多条件筛选胶囊联动", "Craft / Eagle Filters", "网格顶部组合筛选条", "多条件即时联动，匹配照片聚焦、非匹配项柔和退隐", FilterPillCascadeStage),
        EffectSpec(50, cat, "撤销/重做时间轴高亮", "Linear / Figma Undo", "Ctrl+Z 元数据撤销", "顶部撤销提示胶囊 + 还原字段柔和脉冲高亮确认", UndoRedoTimelineFeedbackStage),
    ]
