"""Category 6: Overlays, Toasts, Command Island & Progress Feedback (#37 - #43)."""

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
    draw_pill_button,
    draw_rounded_pixmap,
    draw_soft_shadow,
    out_cubic,
    out_quart,
)


# ------------------------------------------------------------------------------
# #37 Dynamic Island Morphing Status Pill
# ------------------------------------------------------------------------------

class DynamicIslandPillStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._modes = [
            ("idle", 142.0, 34.0, "鸟羽集 · 就绪", ""),
            ("import", 296.0, 46.0, "正在导入本地照片…", "84 / 128 张"),
            ("ai", 336.0, 56.0, "BirdTrace 离线识鸟中", "已识别 普通翠鸟 · 98.4%"),
            ("done", 244.0, 40.0, "✓ 已归档入仓 128 张", ""),
        ]
        self._idx = 0
        self._w = Spring(142.0, stiffness=300.0, damping=25.0)
        self._h = Spring(34.0, stiffness=300.0, damping=25.0)
        self._prog = Spring(0.0, stiffness=180.0, damping=24.0, eps_x=0.005, eps_v=0.02)
        self._pulse = 0.0
        self._caption_hint = "点击下方状态按钮切换任务态：顶部灵动岛胶囊平滑弹性变形宽高、圆角与内容 · Space 顺序演示"

    def _set_mode(self, idx: int) -> None:
        self._idx = idx % len(self._modes)
        key, tw, th, _, _ = self._modes[self._idx]
        self._w.set_target(tw)
        self._h.set_target(th)
        self._prog.set_target(0.66 if key == "import" else (0.86 if key == "ai" else (1.0 if key == "done" else 0.0)))
        self.wake()

    def replay(self) -> None:
        self._set_mode(self._idx + 1)

    def _btns(self, r: QRectF) -> list[QRectF]:
        labels = ["待机态", "导入进度", "AI 识鸟", "完成提示"]
        w, gap = 94.0, 10.0
        tot = w * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y = r.bottom() - 88.0
        return [QRectF(x0 + i * (w + gap), y, w, 32.0) for i in range(len(labels))]

    def mousePressEvent(self, e) -> None:
        for i, br in enumerate(self._btns(QRectF(self.rect()))):
            if br.contains(e.position()):
                self._set_mode(i)
                return
        self.replay()

    def step(self, dt: float) -> bool:
        a = self._w.step(dt) | self._h.step(dt) | self._prog.step(dt)
        if self._modes[self._idx][0] in ("import", "ai"):
            self._pulse = (self._pulse + dt * 3.0) % (math.pi * 2.0)
            return True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        key, _tw, _th, title, sub = self._modes[self._idx]
        w, h = max(80.0, self._w.value), max(28.0, self._h.value)
        pr = QRectF(rect.center().x() - w * 0.5, rect.center().y() - h * 0.5 - 32.0, w, h)
        rad = min(24.0, h * 0.5)
        draw_soft_shadow(painter, pr, rad, elevation=0.95, is_dark=True)

        bg = QColor("#11171D") if not tok.is_dark else QColor("#0B1015")
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.drawRoundedRect(pr, rad, rad)

        clip = QPainterPath()
        clip.addRoundedRect(pr, rad, rad)
        painter.save()
        painter.setClipPath(clip)
        dot_c = QColor("#10B981") if key == "done" else (QColor(tok.primary) if key != "idle" else QColor("#94A3B8"))
        dot_r = 4.2 + (0.9 * math.sin(self._pulse) if key in ("import", "ai") else 0.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_c)
        painter.drawEllipse(QPointF(pr.left() + 18.0, pr.center().y()), dot_r, dot_r)

        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(12)
        f1.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f1)
        painter.setPen(QColor("#F8FAFC"))
        if sub:
            painter.drawText(QRectF(pr.left() + 32, pr.top() + 7, pr.width() - 48, 18), Qt.AlignmentFlag.AlignVCenter, title)
            f2 = QFont("Microsoft YaHei UI")
            f2.setPixelSize(10)
            painter.setFont(f2)
            painter.setPen(QColor("#94A3B8"))
            painter.drawText(QRectF(pr.left() + 32, pr.top() + 25, pr.width() - 48, 16), Qt.AlignmentFlag.AlignVCenter, sub)
        else:
            painter.drawText(QRectF(pr.left() + 32, pr.top(), pr.width() - 44, pr.height()), Qt.AlignmentFlag.AlignVCenter, title)

        if key in ("import", "ai"):
            bar_w = (pr.width() - 40.0) * clamp(self._prog.value)
            painter.setBrush(QColor(255, 255, 255, 28))
            painter.drawRoundedRect(QRectF(pr.left() + 20, pr.bottom() - 6.0, pr.width() - 40, 3.0), 1.5, 1.5)
            painter.setBrush(QColor(tok.primary))
            painter.drawRoundedRect(QRectF(pr.left() + 20, pr.bottom() - 6.0, bar_w, 3.0), 1.5, 1.5)
        painter.restore()

        labels = ["待机态", "导入进度", "AI 识鸟", "完成提示"]
        for i, br in enumerate(self._btns(rect)):
            draw_pill_button(painter, br, labels[i], tok, active=(i == self._idx))


# ------------------------------------------------------------------------------
# #38 Sonner-Style Depth-Stacking Toast Notifications
# ------------------------------------------------------------------------------

class SonnerStackingToastsStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._msgs = [
            ("✓ 已归类 6 张普通翠鸟", "鸟种图鉴已自动点亮新记录"),
            ("✓ 元数据已复制", "含鸟种 / 观鸟点 / 特征标签 / 相册"),
            ("✓ 社媒脱敏导出完成", "已移除 GPS 精确坐标 · 2048px"),
            ("✓ 外部精修成片已回流", "自动继承原片鸟种与拍摄日期"),
            ("↶ 已撤销上一步入仓", "4 张照片已还原至原目录"),
        ]
        self._seq = 0
        self._toasts: list[dict] = []
        self._hovered_stack = False
        self._expand = Spring(0.0, stiffness=320.0, damping=28.0, eps_x=0.01, eps_v=0.04)
        self._push_toast()
        self._push_toast()
        self._caption_hint = "点击「发送通知」连续叠放吐司卡片；鼠标移入右下角通知栈自动丝滑展开查看全部 · Space 发送"

    def _push_toast(self) -> None:
        title, sub = self._msgs[self._seq % len(self._msgs)]
        self._seq += 1
        self._toasts.insert(0, {"title": title, "sub": sub, "y": Spring(30.0, stiffness=340.0, damping=27.0), "sc": Spring(0.92, stiffness=340.0, damping=27.0, eps_x=0.005, eps_v=0.02), "a": Spring(0.0, stiffness=280.0, damping=25.0, eps_x=0.01, eps_v=0.04)})
        if len(self._toasts) > 4:
            self._toasts = self._toasts[:4]
        self._sync_targets()
        self.wake()

    def _sync_targets(self) -> None:
        exp = self._hovered_stack
        for i, t in enumerate(self._toasts):
            t["y"].set_target(-i * (66.0 if exp else 11.0))
            t["sc"].set_target(1.0 if exp else max(0.86, 1.0 - i * 0.048))
            t["a"].set_target(1.0 if (exp or i < 3) else 0.0)

    def replay(self) -> None:
        self._push_toast()

    def _stack_hit_area(self, r: QRectF) -> QRectF:
        return QRectF(r.right() - 344.0, r.bottom() - 310.0, 320.0, 265.0)

    def _btn_rect(self, r: QRectF) -> QRectF:
        return QRectF(r.left() + 44.0, r.center().y() - 18.0, 154.0, 36.0)

    def mouseMoveEvent(self, e) -> None:
        hov = self._stack_hit_area(QRectF(self.rect())).contains(e.position())
        if hov != self._hovered_stack:
            self._hovered_stack = hov
            self._expand.set_target(1.0 if hov else 0.0)
            self._sync_targets()
            self.wake()

    def leaveEvent(self, e) -> None:
        if self._hovered_stack:
            self._hovered_stack = False
            self._expand.set_target(0.0)
            self._sync_targets()
            self.wake()

    def mousePressEvent(self, e) -> None:
        if self._btn_rect(QRectF(self.rect())).contains(e.position()):
            self._push_toast()
            return
        if self._toasts and self._stack_hit_area(QRectF(self.rect())).contains(e.position()):
            self._toasts.pop(0)
            self._sync_targets()
            self.wake()
            return
        self._push_toast()

    def step(self, dt: float) -> bool:
        a = self._expand.step(dt)
        for t in self._toasts:
            a |= t["y"].step(dt) | t["sc"].step(dt) | t["a"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        draw_pill_button(painter, self._btn_rect(rect), "+ 触发一条新通知", tok, primary=True)

        base_x = rect.right() - 328.0
        base_y = rect.bottom() - 104.0
        tw, th = 296.0, 56.0
        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(12)
        f1.setWeight(QFont.Weight.DemiBold)
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(11)
        # Draw back-to-front so newest toast sits cleanly on top
        for t in reversed(self._toasts):
            al = clamp(t["a"].value)
            if al <= 0.02:
                continue
            sc = clamp(t["sc"].value, 0.7, 1.05)
            w, h = tw * sc, th * sc
            cr = QRectF(base_x + (tw - w) * 0.5, base_y + t["y"].value + (th - h) * 0.5, w, h)
            painter.save()
            painter.setOpacity(al)
            draw_soft_shadow(painter, cr, 12.0, elevation=0.65, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.popup_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 12.0, 12.0)
            painter.setFont(f1)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(cr.left() + 14, cr.top() + 9, cr.width() - 28, 18), Qt.AlignmentFlag.AlignVCenter, t["title"])
            painter.setFont(f2)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(cr.left() + 14, cr.top() + 29, cr.width() - 28, 16), Qt.AlignmentFlag.AlignVCenter, t["sub"])
            painter.restore()


# ------------------------------------------------------------------------------
# #39 Raycast Fluid Mercury-Gliding Command Island
# ------------------------------------------------------------------------------

class FluidCommandIslandStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._rows = [
            ("自动识鸟（BirdTrace AI）", "离线定位鸟体并按概率分层", "AI"),
            ("跳转鸟种：普通翠鸟", "佛法僧目 · 翠鸟科 · 86 张", "鸟种"),
            ("社媒隐私脱敏导出", "小红书/朋友圈裁切并抹除 GPS", "导出"),
            ("双图 200% 同步对比", "并排数毛检视选中照片", "C"),
            ("切换主题：宣纸浅色", "宋韵宣纸暖白工作台", "主题"),
        ]
        self._cur = 0
        self._py = Spring(0.0, stiffness=440.0, damping=32.0)
        self._open = Spring(1.0, stiffness=340.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._init = False
        self._caption_hint = "上下移动鼠标或按 ↑/↓：选中胶囊如水银般拉伸滑移；按 Space 重播 Ctrl+K 浮岛弹簧入场"

    def _card(self, r: QRectF) -> QRectF:
        w = min(490.0, r.width() - 80.0)
        return QRectF(r.center().x() - w * 0.5, r.center().y() - 152.0, w, 292.0)

    def _row_y(self, card: QRectF, i: int) -> float:
        return card.top() + 56.0 + i * 44.0

    def replay(self) -> None:
        self._open.snap(0.0)
        self._open.set_target(1.0)
        self._cur = (self._cur + 2) % len(self._rows)
        self._py.set_target(self._row_y(self._card(QRectF(self.rect())), self._cur))
        self.wake()

    def mouseMoveEvent(self, e) -> None:
        card = self._card(QRectF(self.rect()))
        idx = int((e.position().y() - (card.top() + 56.0)) // 44.0)
        if card.contains(e.position()) and 0 <= idx < len(self._rows) and idx != self._cur:
            self._cur = idx
            self._py.set_target(self._row_y(card, idx))
            self.wake()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Down:
            self._cur = (self._cur + 1) % len(self._rows)
            self._py.set_target(self._row_y(self._card(QRectF(self.rect())), self._cur))
            self.wake()
        elif e.key() == Qt.Key.Key_Up:
            self._cur = (self._cur - 1) % len(self._rows)
            self._py.set_target(self._row_y(self._card(QRectF(self.rect())), self._cur))
            self.wake()
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._init = False

    def step(self, dt: float) -> bool:
        return self._py.step(dt) | self._open.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        base = self._card(rect)
        if not self._init:
            self._py.snap(self._row_y(base, self._cur))
            self._init = True
        op = clamp(self._open.value, 0.0, 1.1)
        dy = (1.0 - clamp(op)) * -12.0
        card = base.translated(0.0, dy)
        painter.save()
        painter.setOpacity(clamp(op))
        draw_soft_shadow(painter, card, 14.0, elevation=1.15 * clamp(op), is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.1))
        painter.drawRoundedRect(card, 14.0, 14.0)

        # Search input header
        f_in = QFont("Microsoft YaHei UI")
        f_in.setPixelSize(13)
        painter.setFont(f_in)
        painter.setPen(QColor(tok.text_muted))
        painter.drawText(QRectF(card.left() + 18, card.top() + 8, card.width() - 80, 36), Qt.AlignmentFlag.AlignVCenter, "⌘  搜索命令、鸟种拼音（如 ptcn）、观鸟点...")
        draw_badge(painter, QRectF(card.right() - 52, card.top() + 15, 36, 20), "ESC", QColor(tok.control_bg), QColor(tok.text_muted), border=QColor(tok.border_card), pixel_size=10)
        painter.setPen(QPen(QColor(tok.border_subtle), 1.0))
        painter.drawLine(QPointF(card.left(), card.top() + 48), QPointF(card.right(), card.top() + 48))

        # Mercury-gliding selection pill
        stretch = min(7.0, abs(self._py.velocity) * 0.008)
        pill = QRectF(card.left() + 8.0, self._py.value + dy + 2.0 - stretch * 0.25, card.width() - 16.0, 40.0 + stretch * 0.5)
        painter.setBrush(QColor(tok.primary_container))
        painter.setPen(QPen(QColor(tok.primary_border), 1.0))
        painter.drawRoundedRect(pill, 9.0, 9.0)
        bar_h = 20.0 + stretch * 0.7
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.primary))
        painter.drawRoundedRect(QRectF(pill.left() + 2.5, pill.center().y() - bar_h * 0.5, 3.0, bar_h), 1.5, 1.5)

        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(12)
        f2 = QFont("Microsoft YaHei UI")
        f2.setPixelSize(10)
        for i, (t, sub, key) in enumerate(self._rows):
            ry = self._row_y(card, i)
            is_act = i == self._cur
            f1.setWeight(QFont.Weight.DemiBold if is_act else QFont.Weight.Medium)
            painter.setFont(f1)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(card.left() + 24, ry + 4, card.width() - 96, 18), Qt.AlignmentFlag.AlignVCenter, t)
            painter.setFont(f2)
            painter.setPen(QColor(tok.text_secondary if is_act else tok.text_muted))
            painter.drawText(QRectF(card.left() + 24, ry + 22, card.width() - 96, 16), Qt.AlignmentFlag.AlignVCenter, sub)
            draw_badge(painter, QRectF(card.right() - 58, ry + 11, 42, 20), key, QColor(tok.card_bg if is_act else tok.control_bg), QColor(tok.text_secondary), border=QColor(tok.border_card), pixel_size=10, bold=False)
        painter.restore()


# ------------------------------------------------------------------------------
# #40 Contextual Bottom Multi-Select Floating Action Dock
# ------------------------------------------------------------------------------

class ContextualFloatingDockStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._sel = [True, True, False, False]
        self._show = Spring(1.0, stiffness=330.0, damping=26.0, eps_x=0.005, eps_v=0.02)
        self._pair_hl = Spring(1.0, stiffness=300.0, damping=25.0, eps_x=0.01, eps_v=0.04)
        self._caption_hint = "点击上方照片切换已选张数（0 / 1 / 2 / 4）：选中 ≥2 张时底部悬浮坞弹起，恰好 2 张高亮「对比」 · Space 演示"

    def _cards(self, r: QRectF) -> list[QRectF]:
        w, h, gap = 136.0, 100.0, 14.0
        tot = w * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y = r.center().y() - 96.0
        return [QRectF(x0 + i * (w + gap), y, w, h) for i in range(4)]

    def _sync(self) -> None:
        cnt = sum(self._sel)
        self._show.set_target(1.0 if cnt >= 2 else 0.0)
        self._pair_hl.set_target(1.0 if cnt == 2 else 0.0)
        self.wake()

    def replay(self) -> None:
        cnt = sum(self._sel)
        if cnt == 0:
            self._sel = [True, True, False, False]
        elif cnt == 2:
            self._sel = [True, True, True, True]
        else:
            self._sel = [False, False, False, False]
        self._sync()

    def mousePressEvent(self, e) -> None:
        for i, cr in enumerate(self._cards(QRectF(self.rect()))):
            if cr.contains(e.position()):
                self._sel[i] = not self._sel[i]
                self._sync()
                return

    def step(self, dt: float) -> bool:
        return self._show.step(dt) | self._pair_hl.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, cr in enumerate(self._cards(rect)):
            is_s = self._sel[i]
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.primary if is_s else tok.border_card), 2.0 if is_s else 1.0))
            painter.drawRoundedRect(cr, 10.0, 10.0)
            painter.drawPixmap(cr.adjusted(5, 5, -5, -5), self.assets.photos[i + 8]["thumb"], QRectF(self.assets.photos[i + 8]["thumb"].rect()))
            if is_s:
                draw_badge(painter, QRectF(cr.right() - 24, cr.top() + 8, 16, 16), "✓", QColor(tok.primary), QColor(tok.on_primary), pixel_size=10)

        p = clamp(self._show.value, 0.0, 1.12)
        if p <= 0.02:
            return
        cnt = max(2, sum(self._sel))
        dw, dh = 418.0, 46.0
        dy = (1.0 - clamp(p)) * 22.0
        dr = QRectF(rect.center().x() - dw * 0.5, rect.bottom() - 96.0 + dy, dw, dh)
        painter.save()
        painter.setOpacity(clamp(p))
        draw_soft_shadow(painter, dr, 23.0, elevation=1.1 * clamp(p), is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.05))
        painter.drawRoundedRect(dr, 23.0, 23.0)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Bold)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(dr.left() + 18, dr.top(), 84, dh), Qt.AlignmentFlag.AlignVCenter, f"●  已选 {cnt} 张")
        actions = [("识鸟", False), ("测焦", False), ("对比", self._pair_hl.value > 0.5), ("入仓", False)]
        ax = dr.left() + 108.0
        for label, hl in actions:
            ar = QRectF(ax, dr.center().y() - 14.0, 58.0, 28.0)
            draw_pill_button(painter, ar, label, tok, active=hl, radius=9.0, pixel_size=11)
            ax += 64.0
        draw_badge(painter, QRectF(dr.right() - 40, dr.center().y() - 13, 26, 26), "×", QColor(tok.control_bg), QColor(tok.text_secondary), pixel_size=12)
        painter.restore()


# ------------------------------------------------------------------------------
# #41 Editorial Shimmer Skeleton Loader -> Cross-Fade
# ------------------------------------------------------------------------------

class EditorialShimmerSkeletonStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._loading = True
        self._phase = 0.0
        self._reveal = Spring(0.0, stiffness=220.0, damping=25.0, eps_x=0.008, eps_v=0.03)
        self._timer_s = 0.0
        self._caption_hint = "点击画面或按 Space 重新模拟大目录骨架屏 18° 柔和扫光加载并无缝淡入真实鸟片"

    def on_activate(self) -> None:
        self.replay()

    def replay(self) -> None:
        self._loading = True
        self._timer_s = 0.0
        self._phase = -0.3
        self._reveal.snap(0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self.replay()

    def step(self, dt: float) -> bool:
        if self._loading:
            self._timer_s += dt
            self._phase = (self._phase + dt * 1.15) % 1.6
            if self._timer_s >= 1.25:
                self._loading = False
                self._reveal.set_target(1.0)
            return True
        return self._reveal.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        cols, rows = 3, 2
        gap = 18.0
        cw = min(204.0, (rect.width() - 96.0 - gap * 2) / 3.0)
        ch = cw * 0.80
        tot_w = cols * cw + 2 * gap
        tot_h = rows * ch + gap
        x0 = rect.center().x() - tot_w * 0.5
        y0 = rect.center().y() - tot_h * 0.5 - 6.0

        rv = clamp(self._reveal.value)
        for i in range(6):
            cr = QRectF(x0 + (i % cols) * (cw + gap), y0 + (i // cols) * (ch + gap), cw, ch)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(cr, 11.0, 11.0)
            img_r = cr.adjusted(7, 7, -7, -34)
            bar1 = QRectF(cr.left() + 10, cr.bottom() - 25, cr.width() * 0.55, 10)
            bar2 = QRectF(cr.left() + 10, cr.bottom() - 12, cr.width() * 0.34, 7)

            if rv < 0.99:
                painter.save()
                painter.setOpacity(1.0 - rv)
                base_c = QColor(255, 255, 255, 14) if tok.is_dark else QColor(15, 23, 42, 16)
                hi_c = QColor(255, 255, 255, 36) if tok.is_dark else QColor(255, 255, 255, 155)
                sx = cr.left() + (self._phase - 0.3) * (cr.width() * 1.4)
                g = QLinearGradient(sx - 55, cr.top(), sx + 55, cr.bottom())
                g.setColorAt(0.0, base_c)
                g.setColorAt(0.5, hi_c)
                g.setColorAt(1.0, base_c)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(g)
                painter.drawRoundedRect(img_r, 8.0, 8.0)
                painter.drawRoundedRect(bar1, 4.0, 4.0)
                painter.drawRoundedRect(bar2, 3.5, 3.5)
                painter.restore()

            if rv > 0.01:
                ph = self.assets.photos[i + 4]
                painter.save()
                painter.setOpacity(rv)
                painter.drawPixmap(img_r, ph["thumb"], QRectF(ph["thumb"].rect()))
                f = QFont("Microsoft YaHei UI")
                f.setPixelSize(11)
                f.setWeight(QFont.Weight.DemiBold)
                painter.setFont(f)
                painter.setPen(QColor(tok.text_primary))
                painter.drawText(QRectF(cr.left() + 10, cr.bottom() - 28, cr.width() - 20, 22), Qt.AlignmentFlag.AlignVCenter, ph["name"])
                painter.restore()


# ------------------------------------------------------------------------------
# #42 Fluid Ribbon Progress Bar with Traveling Specular Sheen
# ------------------------------------------------------------------------------

class FluidRibbonProgressStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._steps = [0.22, 0.54, 0.82, 1.0]
        self._sidx = 1
        self._p = Spring(0.54, stiffness=170.0, damping=24.0, eps_x=0.002, eps_v=0.01)
        self._sheen = 0.0
        self._caption_hint = "点击进度条任意位置或按 Space 推进阶段：平滑弹簧填充 + 柔和丝带扫光与顺滑百分比读数"

    def replay(self) -> None:
        self._sidx = (self._sidx + 1) % len(self._steps)
        self._p.set_target(self._steps[self._sidx])
        self.wake()

    def _bar_rect(self, r: QRectF) -> QRectF:
        w = min(440.0, r.width() - 100.0)
        return QRectF(r.center().x() - w * 0.5, r.center().y() - 6.0, w, 12.0)

    def mousePressEvent(self, e) -> None:
        br = self._bar_rect(QRectF(self.rect()))
        if br.adjusted(-10, -30, 10, 30).contains(e.position()):
            self._p.set_target(clamp((e.position().x() - br.left()) / max(1.0, br.width()), 0.04, 1.0))
            self.wake()
        else:
            self.replay()

    def step(self, dt: float) -> bool:
        a = self._p.step(dt)
        if self._p.value < 0.995:
            self._sheen = (self._sheen + dt * 0.95) % 1.4
            return True
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        br = self._bar_rect(rect)
        p = clamp(self._p.value)
        done = p >= 0.995

        f1 = QFont("Microsoft YaHei UI")
        f1.setPixelSize(13)
        f1.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f1)
        painter.setPen(QColor(tok.text_primary))
        lbl = "✓ 批量对焦评估已完成" if done else "正在双依据评估 128 张连拍锐度…"
        painter.drawText(QRectF(br.left(), br.top() - 34, br.width() - 70, 22), Qt.AlignmentFlag.AlignVCenter, lbl)
        painter.setPen(QColor("#10B981" if done else tok.primary))
        painter.drawText(QRectF(br.right() - 70, br.top() - 34, 70, 22), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{int(round(p * 100))}%")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.control_bg))
        painter.drawRoundedRect(br, 6.0, 6.0)

        fw = max(12.0, br.width() * p)
        fill = QRectF(br.left(), br.top(), fw, br.height())
        painter.setBrush(QColor("#10B981" if done else tok.primary))
        painter.drawRoundedRect(fill, 6.0, 6.0)

        if not done:
            clip = QPainterPath()
            clip.addRoundedRect(fill, 6.0, 6.0)
            painter.save()
            painter.setClipPath(clip)
            sx = fill.left() + (self._sheen - 0.2) * fill.width()
            g = QLinearGradient(sx - 44, fill.top(), sx + 44, fill.bottom())
            g.setColorAt(0.0, QColor(255, 255, 255, 0))
            g.setColorAt(0.5, QColor(255, 255, 255, 110))
            g.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(fill, g)
            painter.restore()


# ------------------------------------------------------------------------------
# #43 Smart Gliding & Morphing Toolbar Tooltip
# ------------------------------------------------------------------------------

class SmartTooltipMorphStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._tools = [
            ("导入", "导入本地观鸟照片目录"),
            ("识鸟", "自动框选鸟体 + BirdTrace 离线识别"),
            ("测焦", "双依据评估鸟眼锐度与对焦点命中"),
            ("对比", "双图 200% 同步数毛对比 (C)"),
            ("水印", "宋韵博物志画框与朱砂印章出图"),
            ("分享", "社媒裁切与隐私脱敏导出"),
        ]
        self._hov = 0
        self._tx = Spring(0.0, stiffness=380.0, damping=30.0)
        self._tw = Spring(160.0, stiffness=380.0, damping=30.0)
        self._alpha = Spring(1.0, stiffness=300.0, damping=26.0, eps_x=0.01, eps_v=0.04)
        self._init = False
        self._caption_hint = "在下方工具栏图标间连续扫过鼠标：唯一气泡提示丝滑平移并自适应变形宽度，零重复闪烁 · Space 切换"

    def _btns(self, r: QRectF) -> list[QRectF]:
        w, h, gap = 64.0, 42.0, 14.0
        tot = w * len(self._tools) + gap * (len(self._tools) - 1)
        x0 = r.center().x() - tot * 0.5
        y = r.center().y() + 6.0
        return [QRectF(x0 + i * (w + gap), y, w, h) for i in range(len(self._tools))]

    def _tip_width(self, idx: int) -> float:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        return QFontMetrics(f).horizontalAdvance(self._tools[idx][1]) + 28.0

    def _focus_tool(self, idx: int) -> None:
        self._hov = idx % len(self._tools)
        br = self._btns(QRectF(self.rect()))[self._hov]
        tw = self._tip_width(self._hov)
        if self._alpha.value < 0.05:
            self._tx.snap(br.center().x())
            self._tw.snap(tw)
        else:
            self._tx.set_target(br.center().x())
            self._tw.set_target(tw)
        self._alpha.set_target(1.0)
        self.wake()

    def replay(self) -> None:
        self._focus_tool((self._hov + 1) % len(self._tools))

    def mouseMoveEvent(self, e) -> None:
        for i, br in enumerate(self._btns(QRectF(self.rect()))):
            if br.contains(e.position()):
                if i != self._hov or self._alpha.target < 0.5:
                    self._focus_tool(i)
                return
        self._alpha.set_target(0.0)
        self.wake()

    def leaveEvent(self, e) -> None:
        self._alpha.set_target(0.0)
        self.wake()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._init = False

    def step(self, dt: float) -> bool:
        return self._tx.step(dt) | self._tw.step(dt) | self._alpha.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        btns = self._btns(rect)
        if not self._init:
            self._tx.snap(btns[self._hov].center().x())
            self._tw.snap(self._tip_width(self._hov))
            self._init = True

        for i, br in enumerate(btns):
            draw_pill_button(painter, br, self._tools[i][0], tok, active=(i == self._hov and self._alpha.value > 0.2))

        al = clamp(self._alpha.value)
        if al > 0.02:
            tw = max(80.0, self._tw.value)
            th = 32.0
            cx = self._tx.value
            ty = btns[0].top() - th - 14.0 + (1.0 - al) * 6.0
            tr = QRectF(cx - tw * 0.5, ty, tw, th)
            painter.save()
            painter.setOpacity(al)
            draw_soft_shadow(painter, tr, 9.0, elevation=0.75, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.popup_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(tr, 9.0, 9.0)
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(tr, Qt.AlignmentFlag.AlignCenter, self._tools[self._hov][1])
            painter.restore()


def get_specs() -> list[EffectSpec]:
    cat = "浮层、通知与进度"
    return [
        EffectSpec(37, cat, "灵动岛状态胶囊变形", "iOS Dynamic Island", "全局后台任务指示", "宽高与圆角弹簧无缝变形承载待机/导入/AI/完成态", DynamicIslandPillStage),
        EffectSpec(38, cat, "Sonner 深度堆叠吐司", "Sonner / Linear Toast", "连续操作反馈通知", "多条通知纵深缩放堆叠，悬停平滑展开逐条浏览", SonnerStackingToastsStage),
        EffectSpec(39, cat, "水银滑块命令浮岛", "Raycast / Linear Ctrl+K", "Ctrl+K 全局命令浮岛", "弹簧微降入场 + 选中胶囊水银拉伸跟手滑移", FluidCommandIslandStage),
        EffectSpec(40, cat, "上下文多选悬浮坞", "Apple Photos / Figma", "网格底部多选操作坞", "多选 ≥2 张弹起，恰好 2 张高亮对比按钮", ContextualFloatingDockStage),
        EffectSpec(41, cat, "骨架屏柔光加载淡入", "Editorial Skeleton", "大目录/图鉴封面加载", "18° 柔和扫光占位卡加载后平滑淡入实拍照片", EditorialShimmerSkeletonStage),
        EffectSpec(42, cat, "流体丝带进度条", "macOS / Stripe Progress", "批量导入与对焦进度", "弹簧插值进度推进 + 半透明流动高光丝带", FluidRibbonProgressStage),
        EffectSpec(43, cat, "智能跟手变形气泡提示", "Radix / Linear Tooltip", "工具栏图标提示", "跨图标移动时单个气泡平移变形宽度，零重复闪现", SmartTooltipMorphStage),
    ]
