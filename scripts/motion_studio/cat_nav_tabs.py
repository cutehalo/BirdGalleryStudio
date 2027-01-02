"""Category 3: Navigation, Tabs, Breadcrumbs & Lists (#16 - #22)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QRadialGradient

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
)


# ------------------------------------------------------------------------------
# #16 Spring Sliding Segmented Capsule with Velocity Stretch
# ------------------------------------------------------------------------------

class SpringSegmentedCapsuleStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._labels = ["网格工作台", "暗房大图", "鸟种图鉴", "足迹地图"]
        self._active = 0
        self._hovered = -1
        self._px = Spring(0.0, stiffness=340.0, damping=27.0)
        self._pw = Spring(100.0, stiffness=340.0, damping=27.0)
        self._init = False
        self._caption_hint = "点击不同视图胶囊切换：弹性胶囊高速横滑并带轻微速度拉伸与高光 · Space 循环切换"

    def _seg_rects(self, r: QRectF) -> tuple[QRectF, list[QRectF]]:
        w = min(520.0, r.width() - 80.0)
        h = 46.0
        cap = QRectF(r.center().x() - w * 0.5, r.center().y() - h * 0.5 - 8.0, w, h)
        pad = 4.0
        sw = (w - pad * 2.0) / len(self._labels)
        return cap, [QRectF(cap.left() + pad + i * sw, cap.top() + pad, sw, h - pad * 2.0) for i in range(len(self._labels))]

    def _select(self, idx: int) -> None:
        self._active = idx % len(self._labels)
        _, segs = self._seg_rects(QRectF(self.rect()))
        s = segs[self._active]
        self._px.set_target(s.x())
        self._pw.set_target(s.width())
        self.wake()

    def replay(self) -> None:
        self._select(self._active + 1)

    def mouseMoveEvent(self, e) -> None:
        _, segs = self._seg_rects(QRectF(self.rect()))
        hit = -1
        for i, s in enumerate(segs):
            if s.contains(e.position()):
                hit = i
                break
        if hit != self._hovered:
            self._hovered = hit
            self.update()

    def mousePressEvent(self, e) -> None:
        _, segs = self._seg_rects(QRectF(self.rect()))
        for i, s in enumerate(segs):
            if s.contains(e.position()):
                self._select(i)
                return

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._init = False

    def step(self, dt: float) -> bool:
        return self._px.step(dt) | self._pw.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        cap, segs = self._seg_rects(rect)
        if not self._init:
            self._px.snap(segs[self._active].x())
            self._pw.snap(segs[self._active].width())
            self._init = True

        draw_soft_shadow(painter, cap, 23.0, elevation=0.35, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.control_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(cap, 23.0, 23.0)

        stretch = min(14.0, abs(self._px.velocity) * 0.012)
        pill = QRectF(self._px.value - stretch * 0.5, cap.top() + 4.0, self._pw.value + stretch, cap.height() - 8.0)
        draw_soft_shadow(painter, pill, 19.0, elevation=0.55, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.primary))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(pill, 19.0, 19.0)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
        painter.drawLine(QPointF(pill.left() + 18, pill.top() + 1.2), QPointF(pill.right() - 18, pill.top() + 1.2))

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        for i, s in enumerate(segs):
            is_act = i == self._active
            f.setWeight(QFont.Weight.DemiBold if is_act else QFont.Weight.Medium)
            painter.setFont(f)
            painter.setPen(QColor(tok.on_primary if is_act else (tok.text_primary if i == self._hovered else tok.text_secondary)))
            painter.drawText(s, Qt.AlignmentFlag.AlignCenter, self._labels[i])


# ------------------------------------------------------------------------------
# #17 Fluid Morphing Underline Tab Bar (Variable-Width Tabs)
# ------------------------------------------------------------------------------

class FluidUnderlineTabsStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._tabs = ["全部", "雀形目", "鸻形目与鸥科", "猛禽", "水鸟湿地", "待归类"]
        self._active = 0
        self._ix = Spring(0.0, stiffness=380.0, damping=30.0)
        self._iw = Spring(40.0, stiffness=380.0, damping=30.0)
        self._init = False
        self._caption_hint = "点击不等宽分类标签：底部细线同时弹簧变形位置与宽度，精准贴合每个文字宽度 · Space 切换"

    def _tab_rects(self, r: QRectF) -> tuple[QRectF, list[QRectF]]:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        widths = [fm.horizontalAdvance(t) + 26.0 for t in self._tabs]
        gap = 8.0
        tot = sum(widths) + gap * (len(widths) - 1)
        x = r.center().x() - tot * 0.5
        y = r.center().y() - 32.0
        out = []
        for w in widths:
            out.append(QRectF(x, y, w, 38.0))
            x += w + gap
        bar = QRectF(out[0].left() - 16, y, tot + 32, 42.0)
        return bar, out

    def _select(self, idx: int) -> None:
        self._active = idx % len(self._tabs)
        _, rects = self._tab_rects(QRectF(self.rect()))
        t = rects[self._active]
        self._ix.set_target(t.left() + 8.0)
        self._iw.set_target(t.width() - 16.0)
        self.wake()

    def replay(self) -> None:
        self._select(self._active + 1)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._init = False

    def mousePressEvent(self, e) -> None:
        _, rects = self._tab_rects(QRectF(self.rect()))
        for i, tr in enumerate(rects):
            if tr.contains(e.position()):
                self._select(i)
                return

    def step(self, dt: float) -> bool:
        return self._ix.step(dt) | self._iw.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        bar, rects = self._tab_rects(rect)
        if not self._init:
            t = rects[self._active]
            self._ix.snap(t.left() + 8.0)
            self._iw.snap(t.width() - 16.0)
            self._init = True

        # Hairline track
        painter.setPen(QPen(QColor(tok.border_subtle), 1.0))
        painter.drawLine(QPointF(bar.left(), bar.bottom()), QPointF(bar.right(), bar.bottom()))
        # Fluid morphing indicator line
        ind = QRectF(self._ix.value, bar.bottom() - 2.6, max(12.0, self._iw.value), 3.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.primary))
        painter.drawRoundedRect(ind, 1.5, 1.5)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        for i, tr in enumerate(rects):
            is_act = i == self._active
            f.setWeight(QFont.Weight.DemiBold if is_act else QFont.Weight.Normal)
            painter.setFont(f)
            painter.setPen(QColor(tok.primary if is_act else tok.text_secondary))
            painter.drawText(tr, Qt.AlignmentFlag.AlignCenter, self._tabs[i])


# ------------------------------------------------------------------------------
# #18 Arc/Linear Fluid Sidebar Rail + Ink Bloom
# ------------------------------------------------------------------------------

class FluidSidebarRailStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._rows = [
            ("全部照片", "1,428"),
            ("已归类鸟片", "1,196"),
            ("待归类照片", "232"),
            ("北京 · 圆明园", "184"),
            ("福建 · 闽江湿地", "312"),
            ("云南 · 百花岭", "245"),
            ("精选壁纸相册", "68"),
        ]
        self._active = 0
        self._hy = Spring(0.0, stiffness=440.0, damping=33.0)
        self._ha = Spring(0.0, stiffness=280.0, damping=26.0, eps_x=0.01, eps_v=0.04)
        self._ay = Spring(0.0, stiffness=370.0, damping=28.0)
        self._bloom = 1.0
        self._bloom_x = 40.0
        self._init = False
        self._caption_hint = "在左侧导航栏上下滑动鼠标体验无断点滑行悬停底板；点击切换感受弹性指示条与青瓷墨晕 · Space 演示"

    def _rail_box(self, r: QRectF) -> QRectF:
        w = 276.0
        h = len(self._rows) * 38.0 + 24.0
        return QRectF(r.center().x() - w * 0.5, r.center().y() - h * 0.5 - 6.0, w, h)

    def _row_y(self, box: QRectF, i: int) -> float:
        return box.top() + 12.0 + i * 38.0

    def replay(self) -> None:
        self._select((self._active + 2) % len(self._rows), 60.0)

    def _select(self, i: int, rel_x: float) -> None:
        box = self._rail_box(QRectF(self.rect()))
        self._active = i
        self._ay.set_target(self._row_y(box, i))
        self._bloom = 0.0
        self._bloom_x = rel_x
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        box = self._rail_box(QRectF(self.rect()))
        if box.contains(e.position()):
            idx = int((e.position().y() - box.top() - 12.0) // 38.0)
            if 0 <= idx < len(self._rows):
                ty = self._row_y(box, idx)
                if self._ha.value < 0.05:
                    self._hy.snap(ty)
                else:
                    self._hy.set_target(ty)
                self._ha.set_target(1.0)
                self.wake()
                return
        self._ha.set_target(0.0)
        self.wake()

    def leaveEvent(self, e) -> None:
        self._ha.set_target(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        box = self._rail_box(QRectF(self.rect()))
        if box.contains(e.position()):
            idx = int((e.position().y() - box.top() - 12.0) // 38.0)
            if 0 <= idx < len(self._rows):
                self._select(idx, e.position().x() - box.left() - 10.0)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._init = False

    def step(self, dt: float) -> bool:
        a = self._hy.step(dt) | self._ha.step(dt) | self._ay.step(dt)
        if self._bloom < 1.0:
            self._bloom = min(1.0, self._bloom + dt * 2.5)
            a = True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box = self._rail_box(rect)
        if not self._init:
            self._ay.snap(self._row_y(box, self._active))
            self._init = True
        draw_soft_shadow(painter, box, 14.0, elevation=0.45, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.chrome_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 14.0, 14.0)

        # Continuous gliding hover plate behind text
        if self._ha.value > 0.02:
            hp = QRectF(box.left() + 10.0, self._hy.value + 2.0, box.width() - 20.0, 34.0)
            hc = QColor(255, 255, 255, int(18 * self._ha.value)) if tok.is_dark else QColor(15, 23, 42, int(15 * self._ha.value))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(hc)
            painter.drawRoundedRect(hp, 9.0, 9.0)

        # Active row fill + ink bloom
        ar = QRectF(box.left() + 10.0, self._row_y(box, self._active) + 2.0, box.width() - 20.0, 34.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.primary_container))
        painter.drawRoundedRect(ar, 9.0, 9.0)
        if self._bloom < 1.0:
            clip = QPainterPath()
            clip.addRoundedRect(ar, 9.0, 9.0)
            painter.save()
            painter.setClipPath(clip)
            eb = 1.0 - (1.0 - self._bloom) ** 3
            rg = QRadialGradient(QPointF(ar.left() + self._bloom_x, ar.center().y()), 20.0 + eb * ar.width())
            rg.setColorAt(0.0, alpha_color(tok.primary, int((1.0 - eb) * 70)))
            rg.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.fillRect(ar, rg)
            painter.restore()

        # Elastic velocity-stretching left accent bar
        stretch = min(14.0, abs(self._ay.velocity) * 0.016)
        bh = 18.0 + stretch
        by = self._ay.value + 19.0 - bh * 0.5
        painter.setBrush(QColor(tok.primary))
        painter.drawRoundedRect(QRectF(box.left() + 12.5, by, 3.0, bh), 1.5, 1.5)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        for i, (name, cnt) in enumerate(self._rows):
            rr = QRectF(box.left() + 24.0, self._row_y(box, i), box.width() - 40.0, 38.0)
            is_act = i == self._active
            f.setWeight(QFont.Weight.DemiBold if is_act else QFont.Weight.Normal)
            painter.setFont(f)
            painter.setPen(QColor(tok.on_primary_container if is_act else tok.text_primary))
            painter.drawText(rr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
            draw_badge(
                painter,
                QRectF(box.right() - 56, rr.center().y() - 9, 40, 18),
                cnt,
                alpha_color(tok.primary, 45) if is_act else QColor(tok.control_bg),
                QColor(tok.on_primary_container if is_act else tok.text_muted),
                pixel_size=10,
                bold=False,
            )


# ------------------------------------------------------------------------------
# #19 Animated Path Breadcrumbs Unfold
# ------------------------------------------------------------------------------

class AnimatedBreadcrumbsStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._full = ["本地磁盘 (D:)", "观鸟原片", "2026 春迁", "北京 · 圆明园", "普通翠鸟精选"]
        self._depth = 3
        self._anims = [Spring(1.0 if i < self._depth else 0.0, stiffness=310.0, damping=27.0, eps_x=0.008, eps_v=0.03) for i in range(len(self._full))]
        self._caption_hint = "点击路径任意层级回跳，或点击「进入子目录」：新层级从箭头右侧弹簧滑出展开 · Space 演示"

    def _set_depth(self, d: int) -> None:
        self._depth = max(1, min(len(self._full), d))
        for i in range(len(self._full)):
            self._anims[i].set_target(1.0 if i < self._depth else 0.0)
        self.wake()

    def replay(self) -> None:
        self._set_depth(1 if self._depth >= len(self._full) else self._depth + 1)

    def _layout(self, r: QRectF) -> tuple[list[QRectF], QRectF]:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        x = r.left() + 48.0
        y = r.center().y() - 26.0
        out = []
        for i, seg in enumerate(self._full):
            w = fm.horizontalAdvance(seg) + 22.0
            a = clamp(self._anims[i].value)
            out.append(QRectF(x, y, w, 32.0))
            x += (w + 18.0) * a
        btn = QRectF(r.center().x() - 78.0, y + 66.0, 156.0, 34.0)
        return out, btn

    def mousePressEvent(self, e) -> None:
        segs, btn = self._layout(QRectF(self.rect()))
        if btn.contains(e.position()):
            self.replay()
            return
        for i in range(self._depth):
            if segs[i].contains(e.position()):
                self._set_depth(i + 1)
                return

    def step(self, dt: float) -> bool:
        a = False
        for sp in self._anims:
            a |= sp.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        segs, btn = self._layout(rect)
        bar = QRectF(rect.left() + 34.0, rect.center().y() - 36.0, rect.width() - 68.0, 52.0)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(bar, 12.0, 12.0)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        for i, sr in enumerate(segs):
            a = clamp(self._anims[i].value)
            if a <= 0.02:
                continue
            painter.save()
            painter.setOpacity(a)
            slide_x = (1.0 - a) * -14.0
            dr = sr.translated(slide_x, 0.0)
            if i > 0:
                painter.setPen(QColor(tok.text_muted))
                painter.setFont(f)
                painter.drawText(QRectF(dr.left() - 16, dr.top(), 14, dr.height()), Qt.AlignmentFlag.AlignCenter, "›")
            is_last = i == self._depth - 1
            painter.setBrush(QColor(tok.primary_container if is_last else tok.control_bg))
            painter.setPen(QPen(QColor(tok.primary_border if is_last else tok.border_subtle), 1.0))
            painter.drawRoundedRect(dr, 8.0, 8.0)
            f.setWeight(QFont.Weight.DemiBold if is_last else QFont.Weight.Normal)
            painter.setFont(f)
            painter.setPen(QColor(tok.on_primary_container if is_last else tok.text_primary))
            painter.drawText(dr, Qt.AlignmentFlag.AlignCenter, self._full[i])
            painter.restore()

        lbl = "↩ 回到根目录" if self._depth >= len(self._full) else "进入下一级目录 ›"
        painter.setBrush(QColor(tok.primary))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(btn, 9.0, 9.0)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor(tok.on_primary))
        painter.drawText(btn, Qt.AlignmentFlag.AlignCenter, lbl)


# ------------------------------------------------------------------------------
# #20 Drag-to-Reorder Slot Parting
# ------------------------------------------------------------------------------

class DragReorderPartingStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        names = ["★ 精选数毛佳片", "2026 春迁记录", "翠鸟专题", "猛禽飞行版", "湿地涉禽合集"]
        self._items = [{"id": i, "name": n, "cnt": 24 + i * 17, "y": Spring(0.0, stiffness=340.0, damping=28.0), "init": False} for i, n in enumerate(names)]
        self._drag_idx = -1
        self._drag_y = 0.0
        self._drag_off = 0.0
        self._lift = Spring(0.0, stiffness=380.0, damping=28.0, eps_x=0.01, eps_v=0.04)
        self._caption_hint = "按住任意相册行上下拖动排序：拎起卡片浮现柔影，其余行丝滑弹簧让出空位 · Space 演示换位"

    def _slot_y(self, r: QRectF, slot: int) -> float:
        tot = len(self._items) * 50.0
        return r.center().y() - tot * 0.5 - 6.0 + slot * 50.0

    def _sync_slots(self, snap: bool = False) -> None:
        r = QRectF(self.rect())
        for slot, it in enumerate(self._items):
            ty = self._slot_y(r, slot)
            if snap or not it["init"]:
                it["y"].snap(ty)
                it["init"] = True
            elif slot != self._drag_idx:
                it["y"].set_target(ty)

    def replay(self) -> None:
        self._sync_slots(snap=False)
        first = self._items.pop(0)
        self._items.insert(3, first)
        self._sync_slots(snap=False)
        self.wake()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        for it in self._items:
            it["init"] = False

    def mousePressEvent(self, e) -> None:
        r = QRectF(self.rect())
        self._sync_slots(snap=False)
        x0 = r.center().x() - 180.0
        for slot, it in enumerate(self._items):
            rc = QRectF(x0, it["y"].value, 360.0, 42.0)
            if rc.contains(e.position()):
                self._drag_idx = slot
                self._drag_y = it["y"].value
                self._drag_off = e.position().y() - self._drag_y
                self._lift.set_target(1.0)
                self.wake()
                return

    def mouseMoveEvent(self, e) -> None:
        if self._drag_idx < 0:
            return
        r = QRectF(self.rect())
        self._drag_y = e.position().y() - self._drag_off
        y0 = self._slot_y(r, 0)
        new_slot = int(clamp(round((self._drag_y - y0) / 50.0), 0, len(self._items) - 1))
        if new_slot != self._drag_idx:
            it = self._items.pop(self._drag_idx)
            self._items.insert(new_slot, it)
            self._drag_idx = new_slot
            self._sync_slots(snap=False)
            self.wake()
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag_idx >= 0:
            self._items[self._drag_idx]["y"].snap(self._drag_y)
            self._drag_idx = -1
            self._lift.set_target(0.0)
            self._sync_slots(snap=False)
            self.wake()

    def step(self, dt: float) -> bool:
        a = self._lift.step(dt)
        for slot, it in enumerate(self._items):
            if slot != self._drag_idx:
                a |= it["y"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        self._sync_slots(snap=False)
        x0 = rect.center().x() - 180.0
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(13)
        order = [i for i in range(len(self._items)) if i != self._drag_idx]
        if self._drag_idx >= 0:
            order.append(self._drag_idx)
        for slot in order:
            it = self._items[slot]
            is_drag = slot == self._drag_idx
            lv = clamp(self._lift.value) if is_drag else 0.0
            y = self._drag_y if is_drag else it["y"].value
            sc = 1.0 + 0.025 * lv
            w = 360.0 * sc
            h = 42.0 * sc
            rc = QRectF(rect.center().x() - w * 0.5, y - (h - 42.0) * 0.5, w, h)
            draw_soft_shadow(painter, rc, 10.0, elevation=0.35 + 1.15 * lv, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.popup_bg if is_drag else tok.card_bg))
            painter.setPen(QPen(QColor(tok.primary if is_drag else tok.border_card), 1.4 if is_drag else 1.0))
            painter.drawRoundedRect(rc, 10.0, 10.0)
            f.setWeight(QFont.Weight.DemiBold if is_drag else QFont.Weight.Medium)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(rc.left() + 12, rc.top(), 20, rc.height()), Qt.AlignmentFlag.AlignCenter, "⋮⋮")
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(rc.left() + 36, rc.top(), rc.width() - 96, rc.height()), Qt.AlignmentFlag.AlignVCenter, it["name"])
            draw_badge(painter, QRectF(rc.right() - 56, rc.center().y() - 10, 44, 20), f"{it['cnt']} 张", QColor(tok.control_bg), QColor(tok.text_secondary), pixel_size=10, bold=False)


# ------------------------------------------------------------------------------
# #21 Smooth Tree Branch Expand / Collapse
# ------------------------------------------------------------------------------

class SmoothTreeBranchStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._groups = [
            {"title": "雀形目 (Passeriformes)", "children": ["红胁蓝尾鸲 · 42", "银喉长尾山雀 · 31", "暗绿绣眼鸟 · 19"], "open": True, "sp": Spring(1.0, stiffness=320.0, damping=31.0, eps_x=0.005, eps_v=0.02)},
            {"title": "佛法僧目 (Coraciiformes)", "children": ["普通翠鸟 · 86", "蓝喉蜂虎 · 27", "斑鱼狗 · 15"], "open": False, "sp": Spring(0.0, stiffness=320.0, damping=31.0, eps_x=0.005, eps_v=0.02)},
            {"title": "鹈形目 (Pelecaniformes)", "children": ["白鹭 · 64", "黑脸琵鹭 · 18", "苍鹭 · 22"], "open": False, "sp": Spring(0.0, stiffness=320.0, damping=31.0, eps_x=0.005, eps_v=0.02)},
        ]
        self._caption_hint = "点击任意鸟类目级节点：箭头旋转 90° 且子节点沿弹簧高度与错峰透明度顺滑展收 · Space 轮流展开"

    def _toggle(self, i: int) -> None:
        g = self._groups[i]
        g["open"] = not g["open"]
        g["sp"].set_target(1.0 if g["open"] else 0.0)
        self.wake()

    def replay(self) -> None:
        cur_open = next((i for i, g in enumerate(self._groups) if g["open"]), -1)
        nxt = (cur_open + 1) % len(self._groups)
        for i, g in enumerate(self._groups):
            g["open"] = i == nxt
            g["sp"].set_target(1.0 if g["open"] else 0.0)
        self.wake()

    def _header_rects(self, r: QRectF) -> tuple[QRectF, list[QRectF]]:
        box = QRectF(r.center().x() - 165.0, r.center().y() - 148.0, 330.0, 290.0)
        y = box.top() + 14.0
        out = []
        for g in self._groups:
            out.append(QRectF(box.left() + 12.0, y, box.width() - 24.0, 34.0))
            y += 36.0 + len(g["children"]) * 30.0 * clamp(g["sp"].value)
        return box, out

    def mousePressEvent(self, e) -> None:
        _, hdrs = self._header_rects(QRectF(self.rect()))
        for i, hr in enumerate(hdrs):
            if hr.contains(e.position()):
                self._toggle(i)
                return

    def step(self, dt: float) -> bool:
        a = False
        for g in self._groups:
            a |= g["sp"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        box, hdrs = self._header_rects(rect)
        draw_soft_shadow(painter, box, 14.0, elevation=0.45, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.chrome_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(box, 14.0, 14.0)

        f_h = QFont("Microsoft YaHei UI")
        f_h.setPixelSize(12)
        f_h.setWeight(QFont.Weight.DemiBold)
        f_c = QFont("Microsoft YaHei UI")
        f_c.setPixelSize(12)

        for i, g in enumerate(self._groups):
            hr = hdrs[i]
            p = clamp(g["sp"].value)
            painter.setBrush(QColor(tok.control_bg))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(hr, 8.0, 8.0)
            # Rotating triangle chevron
            painter.save()
            painter.translate(hr.left() + 16.0, hr.center().y())
            painter.rotate(90.0 * p)
            pen = QPen(QColor(tok.primary if p > 0.3 else tok.text_muted), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(-2.5, -4.0), QPointF(2.5, 0.0), QPointF(-2.5, 4.0)])
            painter.restore()
            painter.setFont(f_h)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(hr.left() + 30.0, hr.top(), hr.width() - 36.0, hr.height()), Qt.AlignmentFlag.AlignVCenter, g["title"])

            if p > 0.02:
                total_h = len(g["children"]) * 30.0 * p
                area = QRectF(hr.left(), hr.bottom() + 2.0, hr.width(), total_h)
                painter.save()
                painter.setClipRect(area)
                for j, child in enumerate(g["children"]):
                    cp = clamp((p - j * 0.14) / 0.72)
                    cy = area.top() + j * 30.0 - (1.0 - cp) * 6.0
                    painter.setOpacity(cp)
                    painter.setFont(f_c)
                    painter.setPen(QColor(tok.text_secondary))
                    painter.drawText(QRectF(hr.left() + 34.0, cy, hr.width() - 40.0, 28.0), Qt.AlignmentFlag.AlignVCenter, child)
                painter.restore()


# ------------------------------------------------------------------------------
# #22 Fluid Table Row Hover Tracker
# ------------------------------------------------------------------------------

class FluidTableRowTrackerStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._rows = [
            ("2026-04-12", "北京 · 圆明园", "普通翠鸟", "600mm f/4", "14 张"),
            ("2026-04-10", "北京 · 奥森北园", "红胁蓝尾鸲", "600mm f/5.6", "22 张"),
            ("2026-04-06", "河北 · 北戴河", "红隼", "600mm f/4", "9 张"),
            ("2026-03-28", "福建 · 闽江湿地", "白鹭", "600mm f/5.6", "31 张"),
            ("2026-03-21", "广东 · 深圳湾", "黑脸琵鹭", "600mm f/5.6", "18 张"),
            ("2026-03-14", "浙江 · 西湖", "鸳鸯", "600mm f/6.3", "27 张"),
        ]
        self._hy = Spring(0.0, stiffness=430.0, damping=33.0)
        self._ha = Spring(0.0, stiffness=280.0, damping=26.0, eps_x=0.01, eps_v=0.04)
        self._demo = -1
        self._demo_t = 0.0
        self._caption_hint = "在观鸟记录表格行间上下移动鼠标：圆角表格内柔光行高亮丝滑跟随，告别生硬跳帧 · Space 自动巡航"

    def _table_rect(self, r: QRectF) -> QRectF:
        w = min(640.0, r.width() - 80.0)
        h = 38.0 + len(self._rows) * 38.0 + 4.0
        return QRectF(r.center().x() - w * 0.5, r.center().y() - h * 0.5 - 6.0, w, h)

    def replay(self) -> None:
        tr = self._table_rect(QRectF(self.rect()))
        self._demo = 0
        self._demo_t = 0.0
        self._hy.snap(tr.top() + 38.0)
        self._ha.set_target(1.0)
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        self._demo = -1
        tr = self._table_rect(QRectF(self.rect()))
        body_top = tr.top() + 38.0
        if tr.contains(e.position()) and e.position().y() >= body_top:
            idx = int((e.position().y() - body_top) // 38.0)
            if 0 <= idx < len(self._rows):
                ty = body_top + idx * 38.0
                if self._ha.value < 0.05:
                    self._hy.snap(ty)
                else:
                    self._hy.set_target(ty)
                self._ha.set_target(1.0)
                self.wake()
                return
        self._ha.set_target(0.0)
        self.wake()

    def leaveEvent(self, e) -> None:
        self._ha.set_target(0.0)
        self.wake()

    def step(self, dt: float) -> bool:
        a = False
        if self._demo >= 0:
            self._demo_t += dt
            tr = self._table_rect(QRectF(self.rect()))
            idx = int(self._demo_t / 0.24)
            if idx >= len(self._rows):
                self._demo = -1
                self._ha.set_target(0.0)
            else:
                self._hy.set_target(tr.top() + 38.0 + idx * 38.0)
                a = True
        a |= self._hy.step(dt) | self._ha.step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        tr = self._table_rect(rect)
        draw_soft_shadow(painter, tr, 12.0, elevation=0.45, is_dark=tok.is_dark)
        clip = QPainterPath()
        clip.addRoundedRect(tr, 12.0, 12.0)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(tr, QColor(tok.card_bg))
        # Header band
        hdr_r = QRectF(tr.left(), tr.top(), tr.width(), 38.0)
        painter.fillRect(hdr_r, QColor(tok.sub_header_bg))

        # Gliding row highlight band
        if self._ha.value > 0.02:
            hr = QRectF(tr.left(), self._hy.value, tr.width(), 38.0)
            painter.fillRect(hr, alpha_color(tok.primary, int(round(self._ha.value * (36 if tok.is_dark else 26)))))
            painter.fillRect(QRectF(tr.left(), self._hy.value + 6.0, 3.0, 26.0), alpha_color(tok.primary, int(round(self._ha.value * 235))))

        cols = [0.0, 0.20, 0.46, 0.66, 0.86, 1.0]
        headers = ["日期", "观鸟点", "鸟种", "镜头", "数量"]
        fh = QFont("Microsoft YaHei UI")
        fh.setPixelSize(11)
        fh.setWeight(QFont.Weight.DemiBold)
        painter.setFont(fh)
        painter.setPen(QColor(tok.text_muted))
        for c in range(5):
            painter.drawText(QRectF(tr.left() + tr.width() * cols[c] + 14, tr.top(), tr.width() * (cols[c + 1] - cols[c]) - 18, 38.0), Qt.AlignmentFlag.AlignVCenter, headers[c])

        fr = QFont("Microsoft YaHei UI")
        fr.setPixelSize(12)
        painter.setFont(fr)
        for i, row in enumerate(self._rows):
            ry = tr.top() + 38.0 + i * 38.0
            painter.setPen(QPen(QColor(tok.border_subtle), 0.7))
            painter.drawLine(QPointF(tr.left(), ry), QPointF(tr.right(), ry))
            for c, val in enumerate(row):
                painter.setPen(QColor(tok.text_primary if c in (1, 2) else tok.text_secondary))
                painter.drawText(QRectF(tr.left() + tr.width() * cols[c] + 14, ry, tr.width() * (cols[c + 1] - cols[c]) - 18, 38.0), Qt.AlignmentFlag.AlignVCenter, val)
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.1))
        painter.drawRoundedRect(tr, 12.0, 12.0)


def get_specs() -> list[EffectSpec]:
    cat = "导航、标签与列表"
    return [
        EffectSpec(16, cat, "弹性胶囊分段切换器", "macOS / iOS", "顶部视图模式切换", "分段胶囊高速滑移带速度拉伸与顶部高光", SpringSegmentedCapsuleStage),
        EffectSpec(17, cat, "流体变宽下划线标签", "Linear / Stripe", "图鉴分类与设置子页", "底线同时弹簧插值位置与文字宽度", FluidUnderlineTabsStage),
        EffectSpec(18, cat, "侧栏磁性悬停滑轨", "Arc / Linear", "左侧图库与磁盘导航", "无断点滑行悬停底板 + 弹性指示条 + 青瓷墨晕", FluidSidebarRailStage),
        EffectSpec(19, cat, "面包屑路径弹性展开", "macOS Finder", "磁盘浏览路径栏", "深入目录时新层级从箭头处弹簧滑出展开", AnimatedBreadcrumbsStage),
        EffectSpec(20, cat, "列表拖拽重排让位", "Things 3 / Notion", "相册与观鸟点排序", "拎起行浮影抬升，邻行实时弹簧让出目标槽位", DragReorderPartingStage),
        EffectSpec(21, cat, "树形目录丝滑展收", "Craft / VS Code", "分类树与磁盘目录树", "箭头旋转 90° + 子项弹簧高度与错峰渐显", SmoothTreeBranchStage),
        EffectSpec(22, cat, "表格行丝滑高亮跟踪", "Linear Tables", "报告/观鸟点/导出表", "圆角表格内柔和行高亮条随指针无跳帧滑动", FluidTableRowTrackerStage),
    ]
