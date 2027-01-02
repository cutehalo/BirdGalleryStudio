"""Category 4: Cards, Panels, Drawers & View Transitions (#23 - #29)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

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
# #23 Hydraulic Critically-Damped Spring Accordion
# ------------------------------------------------------------------------------

class HydraulicAccordionStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._sections = [
            {"title": "光学参数与原片", "tag": "EXIF", "open": True, "full_h": 76.0, "h": Spring(76.0, stiffness=330.0, damping=33.0), "ang": Spring(90.0, stiffness=350.0, damping=28.0), "lines": ["Sony ILCE-1  ·  FE 600mm F4 GM OSS", "1/3200s  ·  f/4.0  ·  ISO 640  ·  50.1 MP"]},
            {"title": "鸟种图鉴归类", "tag": "郑四版", "open": True, "full_h": 72.0, "h": Spring(72.0, stiffness=330.0, damping=33.0), "ang": Spring(90.0, stiffness=350.0, damping=28.0), "lines": ["普通翠鸟 (Alcedo atthis)", "佛法僧目 · 翠鸟科 · 特征：飞羽 / 捕鱼"]},
            {"title": "离线 AI 鸟种识别", "tag": "BirdTrace", "open": False, "full_h": 68.0, "h": Spring(0.0, stiffness=330.0, damping=33.0), "ang": Spring(0.0, stiffness=350.0, damping=28.0), "lines": ["Top-1 普通翠鸟 98.6%  |  Top-2 蓝耳翠鸟 0.9%", "已同步北京地区常见种先验权重"]},
            {"title": "时间与观鸟点", "tag": "GPS", "open": False, "full_h": 68.0, "h": Spring(0.0, stiffness=330.0, damping=33.0), "ang": Spring(0.0, stiffness=350.0, damping=28.0), "lines": ["2026-04-12 07:18  ·  北京 · 圆明园福海", "39.9998° N, 116.3036° E"]},
        ]
        self._caption_hint = "点击任意卡片标题栏体验临界阻尼液压展开/收起（零反弹抖动 + 0°↔90° 丝滑旋转箭头） · Space 演示"

    def _toggle(self, i: int) -> None:
        s = self._sections[i]
        s["open"] = not s["open"]
        s["h"].set_target(s["full_h"] if s["open"] else 0.0)
        s["ang"].set_target(90.0 if s["open"] else 0.0)
        self.wake()

    def replay(self) -> None:
        for i in range(len(self._sections)):
            self._toggle(i)

    def _rects(self, r: QRectF) -> list[tuple[QRectF, QRectF]]:
        w = min(380.0, r.width() - 80.0)
        x = r.center().x() - w * 0.5
        tot = sum(44.0 + max(0.0, s["h"].value) + 10.0 for s in self._sections) - 10.0
        y = max(24.0, r.center().y() - tot * 0.5 - 6.0)
        out = []
        for s in self._sections:
            ch = 44.0 + max(0.0, s["h"].value)
            card = QRectF(x, y, w, ch)
            hdr = QRectF(x, y, w, 44.0)
            out.append((card, hdr))
            y += ch + 10.0
        return out

    def mousePressEvent(self, e) -> None:
        for i, (_card, hdr) in enumerate(self._rects(QRectF(self.rect()))):
            if hdr.contains(e.position()):
                self._toggle(i)
                return

    def step(self, dt: float) -> bool:
        a = False
        for s in self._sections:
            a |= s["h"].step(dt) | s["ang"].step(dt)
        return a

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        fh = QFont("Microsoft YaHei UI")
        fh.setPixelSize(12)
        fh.setWeight(QFont.Weight.DemiBold)
        fb = QFont("Microsoft YaHei UI")
        fb.setPixelSize(11)
        for i, (card, hdr) in enumerate(self._rects(rect)):
            s = self._sections[i]
            draw_soft_shadow(painter, card, 12.0, elevation=0.35, is_dark=tok.is_dark)
            painter.setBrush(QColor(tok.card_bg))
            painter.setPen(QPen(QColor(tok.border_card), 1.0))
            painter.drawRoundedRect(card, 12.0, 12.0)

            painter.save()
            painter.translate(hdr.left() + 18.0, hdr.center().y())
            painter.rotate(s["ang"].value)
            pen = QPen(QColor(tok.primary if s["open"] else tok.text_muted), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(-2.5, -4.0), QPointF(2.5, 0.0), QPointF(-2.5, 4.0)])
            painter.restore()

            painter.setFont(fh)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(hdr.left() + 32, hdr.top(), hdr.width() - 108, hdr.height()), Qt.AlignmentFlag.AlignVCenter, s["title"])
            draw_badge(painter, QRectF(hdr.right() - 72, hdr.center().y() - 10, 58, 20), s["tag"], QColor(tok.control_bg), QColor(tok.text_muted), pixel_size=10, bold=False)

            bh = max(0.0, s["h"].value)
            if bh > 2.0:
                frac = clamp(bh / s["full_h"])
                body = QRectF(card.left() + 14, hdr.bottom(), card.width() - 28, bh)
                painter.save()
                painter.setClipRect(body)
                painter.setOpacity(frac)
                painter.setPen(QPen(QColor(tok.border_subtle), 0.8))
                painter.drawLine(QPointF(body.left(), body.top() + 1.0), QPointF(body.right(), body.top() + 1.0))
                painter.setFont(fb)
                for j, line in enumerate(s["lines"]):
                    painter.setPen(QColor(tok.text_primary if j == 0 else tok.text_secondary))
                    painter.drawText(QRectF(body.left(), body.top() + 10.0 + j * 24.0 - (1.0 - frac) * 6.0, body.width(), 22.0), Qt.AlignmentFlag.AlignVCenter, line)
                painter.restore()


# ------------------------------------------------------------------------------
# #24 Spring Left/Right Sidebar Drawer Collapse (Zen Mode)
# ------------------------------------------------------------------------------

class SpringSidebarDrawerStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._left_open = True
        self._right_open = True
        self._lw = Spring(132.0, stiffness=290.0, damping=29.0)
        self._rw = Spring(152.0, stiffness=290.0, damping=29.0)
        self._caption_hint = "点击「收起左侧栏 / 沉浸模式 / 收起右侧栏」：双侧边栏弹簧滑隐，中央照片区平滑扩张重排 · Space 切换沉浸模式"

    def _btns(self, r: QRectF) -> list[QRectF]:
        y = r.top() + 18.0
        cx = r.center().x()
        return [QRectF(cx - 196, y, 118, 30), QRectF(cx - 64, y, 128, 30), QRectF(cx + 78, y, 118, 30)]

    def _sync(self) -> None:
        self._lw.set_target(132.0 if self._left_open else 0.0)
        self._rw.set_target(152.0 if self._right_open else 0.0)
        self.wake()

    def replay(self) -> None:
        zen = self._left_open or self._right_open
        self._left_open = not zen
        self._right_open = not zen
        self._sync()

    def mousePressEvent(self, e) -> None:
        b0, b1, b2 = self._btns(QRectF(self.rect()))
        if b0.contains(e.position()):
            self._left_open = not self._left_open
            self._sync()
        elif b1.contains(e.position()):
            self.replay()
        elif b2.contains(e.position()):
            self._right_open = not self._right_open
            self._sync()

    def step(self, dt: float) -> bool:
        return self._lw.step(dt) | self._rw.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        b0, b1, b2 = self._btns(rect)
        draw_pill_button(painter, b0, "左栏 [", tok, active=self._left_open)
        draw_pill_button(painter, b1, "沉浸看图 Tab", tok, primary=(not self._left_open and not self._right_open))
        draw_pill_button(painter, b2, "右栏 ]", tok, active=self._right_open)

        shell = rect.adjusted(36, 62, -36, -44)
        draw_soft_shadow(painter, shell, 12.0, elevation=0.45, is_dark=tok.is_dark)
        clip = QPainterPath()
        clip.addRoundedRect(shell, 12.0, 12.0)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(shell, QColor(tok.stage_bg))

        lw = max(0.0, self._lw.value)
        rw = max(0.0, self._rw.value)
        if lw > 1.0:
            lr = QRectF(shell.left(), shell.top(), lw, shell.height())
            painter.fillRect(lr, QColor(tok.chrome_bg))
            painter.setOpacity(clamp(lw / 132.0))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            for k, name in enumerate(("全部照片", "已归类鸟片", "鸟种图鉴", "本地磁盘")):
                painter.setPen(QColor(tok.primary if k == 0 else tok.text_secondary))
                painter.drawText(QRectF(lr.left() + 14 - (132.0 - lw) * 0.4, lr.top() + 18 + k * 30, 108, 22), Qt.AlignmentFlag.AlignVCenter, name)
            painter.setOpacity(1.0)
            painter.setPen(QPen(QColor(tok.border_subtle), 1.0))
            painter.drawLine(QPointF(lr.right(), lr.top()), QPointF(lr.right(), lr.bottom()))

        if rw > 1.0:
            rr = QRectF(shell.right() - rw, shell.top(), rw, shell.height())
            painter.fillRect(rr, QColor(tok.chrome_bg))
            painter.setOpacity(clamp(rw / 152.0))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(11)
            painter.setFont(f)
            for k, line in enumerate(("光学参数 EXIF", "600mm · f/4.0", "普通翠鸟", "圆明园湿地")):
                painter.setPen(QColor(tok.text_primary if k == 0 else tok.text_muted))
                painter.drawText(QRectF(rr.left() + 14 + (152.0 - rw) * 0.4, rr.top() + 18 + k * 28, 128, 22), Qt.AlignmentFlag.AlignVCenter, line)
            painter.setOpacity(1.0)
            painter.setPen(QPen(QColor(tok.border_subtle), 1.0))
            painter.drawLine(QPointF(rr.left(), rr.top()), QPointF(rr.left(), rr.bottom()))

        # Center photo stage dynamically reclaims full width
        center = QRectF(shell.left() + lw + 12.0, shell.top() + 12.0, max(60.0, shell.width() - lw - rw - 24.0), shell.height() - 24.0)
        cols = 3 if center.width() > 360 else 2
        gap = 10.0
        cw = (center.width() - gap * (cols - 1)) / cols
        ch = min(105.0, cw * 0.75)
        for idx in range(cols * 2):
            cr = QRectF(center.left() + (idx % cols) * (cw + gap), center.top() + (idx // cols) * (ch + gap), cw, ch)
            painter.drawPixmap(cr, self.assets.photos[idx]["thumb"], QRectF(self.assets.photos[idx]["thumb"].rect()))
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(shell, 12.0, 12.0)


# ------------------------------------------------------------------------------
# #25 macOS Modal Spring Scale Pop & Scrim Fade
# ------------------------------------------------------------------------------

class ModalSpringPopStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._open = False
        self._p = Spring(0.0, stiffness=360.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._caption_hint = "点击「打开设置弹窗」或点击遮罩关闭：0.93→1.0 弹簧浮现 + 10px 轻盈上浮与同步压暗遮罩 · Space 切换"

    def on_activate(self) -> None:
        self._open = True
        self._p.snap(0.0)
        self._p.set_target(1.0)
        self.wake()

    def replay(self) -> None:
        self._open = not self._open
        self._p.set_target(1.0 if self._open else 0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self.replay()

    def step(self, dt: float) -> bool:
        return self._p.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        # Mock workspace backdrop
        bg_box = rect.adjusted(44, 24, -44, -44)
        painter.setBrush(QColor(tok.chrome_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(bg_box, 12.0, 12.0)
        for i in range(6):
            cr = QRectF(bg_box.left() + 26 + (i % 3) * 190, bg_box.top() + 26 + (i // 3) * 145, 174, 126)
            if cr.right() < bg_box.right() - 12 and cr.bottom() < bg_box.bottom() - 12:
                painter.drawPixmap(cr, self.assets.photos[i]["thumb"], QRectF(self.assets.photos[i]["thumb"].rect()))

        p = clamp(self._p.value, 0.0, 1.15)
        if p <= 0.01:
            draw_pill_button(painter, QRectF(rect.center().x() - 78, rect.center().y() - 18, 156, 36), "打开设置弹窗", tok, primary=True)
            return

        clip = QPainterPath()
        clip.addRoundedRect(bg_box, 12.0, 12.0)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(bg_box, QColor(10, 14, 18, int(round(clamp(p) * (135 if tok.is_dark else 85)))))
        painter.restore()

        sc = 0.92 + 0.08 * p
        dy = (1.0 - clamp(p)) * 14.0
        mw, mh = 360.0 * sc, 218.0 * sc
        mr = QRectF(bg_box.center().x() - mw * 0.5, bg_box.center().y() - mh * 0.5 + dy, mw, mh)
        painter.save()
        painter.setOpacity(clamp(p))
        draw_soft_shadow(painter, mr, 16.0, elevation=1.4 * clamp(p), is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.1))
        painter.drawRoundedRect(mr, 16.0, 16.0)
        ft = QFont("Microsoft YaHei UI")
        ft.setPixelSize(14)
        ft.setWeight(QFont.Weight.DemiBold)
        painter.setFont(ft)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(mr.left() + 20, mr.top() + 18, mr.width() - 40, 24), Qt.AlignmentFlag.AlignVCenter, "偏好设置 · 宋韵工作台")
        fb = QFont("Microsoft YaHei UI")
        fb.setPixelSize(12)
        painter.setFont(fb)
        painter.setPen(QColor(tok.text_secondary))
        painter.drawText(QRectF(mr.left() + 20, mr.top() + 54, mr.width() - 40, 74), Qt.TextFlag.TextWordWrap, "鸟类分类体系：中国鸟类分类与分布名录（郑四版）\n外部修图软件：Adobe Photoshop 2026\n高帧率动效引擎：已启用（自动匹配显示器刷新率）")
        draw_pill_button(painter, QRectF(mr.right() - 96, mr.bottom() - 44, 76, 30), "完成", tok, primary=True)
        draw_pill_button(painter, QRectF(mr.right() - 180, mr.bottom() - 44, 76, 30), "取消", tok)
        painter.restore()


# ------------------------------------------------------------------------------
# #26 Anchored Corner-Origin Popover Unfold
# ------------------------------------------------------------------------------

class AnchoredPopoverUnfoldStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._active_btn = 1
        self._p = Spring(1.0, stiffness=400.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._labels = ["导出选项 ▾", "暗部提亮 ▾", "排序方式 ▾"]
        self._menus = [
            ["宋韵水印出图", "社媒隐私脱敏导出", "观鸟记录表 (.xls)", "eBird CSV"],
            ["+0.8 EV 轻度提亮", "+1.6 EV 逆光补光", "+2.4 EV 极暗识鸟", "重置为原片"],
            ["最新拍摄优先", "最早拍摄优先", "按文件名排序", "按鸟种分类 (目·科)"],
        ]
        self._caption_hint = "点击顶部任意工具栏按钮：菜单直接从按钮角点锚定缩放展开（非凭空闪现） · Space 轮换展开"

    def _btns(self, r: QRectF) -> list[QRectF]:
        cx = r.center().x()
        y = r.top() + 56.0
        return [QRectF(cx - 210, y, 124, 34), QRectF(cx - 62, y, 124, 34), QRectF(cx + 86, y, 124, 34)]

    def _open_menu(self, idx: int) -> None:
        if self._active_btn == idx and self._p.target > 0.5:
            self._p.set_target(0.0)
        else:
            self._active_btn = idx
            self._p.snap(0.0)
            self._p.set_target(1.0)
        self.wake()

    def replay(self) -> None:
        self._active_btn = (self._active_btn + 1) % len(self._labels)
        self._p.snap(0.0)
        self._p.set_target(1.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        for i, br in enumerate(self._btns(QRectF(self.rect()))):
            if br.contains(e.position()):
                self._open_menu(i)
                return
        self._p.set_target(0.0)
        self.wake()

    def step(self, dt: float) -> bool:
        return self._p.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        btns = self._btns(rect)
        for i, br in enumerate(btns):
            draw_pill_button(painter, br, self._labels[i], tok, active=(i == self._active_btn and self._p.target > 0.5))

        p = clamp(self._p.value, 0.0, 1.12)
        if p <= 0.02:
            return
        anchor = btns[self._active_btn]
        fw, fh = 216.0, 166.0
        sc = 0.84 + 0.16 * p
        w, h = fw * sc, fh * sc
        # Scale strictly from top-center anchor right below the trigger button!
        ax = anchor.center().x()
        ay = anchor.bottom() + 8.0
        pr = QRectF(ax - w * 0.5, ay, w, h)
        painter.save()
        painter.setOpacity(clamp(p))
        draw_soft_shadow(painter, pr, 12.0, elevation=1.0 * clamp(p), is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(pr, 12.0, 12.0)
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(12)
        painter.setFont(f)
        for j, item in enumerate(self._menus[self._active_btn]):
            ir = QRectF(pr.left() + 8, pr.top() + 10 + j * (h - 20) / 4.0, pr.width() - 16, (h - 20) / 4.0 - 2)
            if j == 1:
                painter.setBrush(QColor(tok.primary_container))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(ir, 7.0, 7.0)
            painter.setPen(QColor(tok.on_primary_container if j == 1 else tok.text_primary))
            painter.drawText(ir.adjusted(10, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, item)
        painter.restore()


# ------------------------------------------------------------------------------
# #27 Clean Editorial Card Flip (Front Photo <-> Back Taxonomy/GPS)
# ------------------------------------------------------------------------------

class EditorialCardFlipStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._flipped = False
        self._angle = Spring(0.0, stiffness=210.0, damping=23.0, eps_x=0.2, eps_v=0.8)
        self._caption_hint = "点击鸟种卡片体验纯 2D 透视挤压翻转（零 OpenGL 依赖、60–144 FPS），正面观图 / 背面查学名与经纬度 · Space 翻转"

    def replay(self) -> None:
        self._flipped = not self._flipped
        self._angle.set_target(180.0 if self._flipped else 0.0)
        self.wake()

    def mousePressEvent(self, e) -> None:
        self.replay()

    def step(self, dt: float) -> bool:
        return self._angle.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        ang = clamp(self._angle.value, 0.0, 180.0)
        rad = math.radians(ang)
        cos_v = math.cos(rad)
        show_back = ang > 90.0
        scale_x = max(0.03, abs(cos_v))
        # Subtle lift during mid-flip
        mid = math.sin(rad)
        w = 320.0 * scale_x
        h = 264.0 * (1.0 + 0.04 * mid)
        cr = QRectF(rect.center().x() - w * 0.5, rect.center().y() - h * 0.5 - 6.0 - 8.0 * mid, w, h)
        draw_soft_shadow(painter, cr, 14.0, elevation=0.55 + 0.9 * mid, is_dark=tok.is_dark)

        painter.save()
        painter.translate(rect.center().x(), cr.center().y())
        painter.scale(scale_x, 1.0 + 0.04 * mid)
        local = QRectF(-160.0, -132.0, 320.0, 264.0)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.primary_border if show_back else tok.border_card), 1.2))
        painter.drawRoundedRect(local, 14.0, 14.0)

        ph = self.assets.photos[6]
        if not show_back:
            draw_rounded_pixmap(painter, local.adjusted(10, 10, -10, -56), ph["hero"], 10.0)
            f1 = QFont("Microsoft YaHei UI")
            f1.setPixelSize(14)
            f1.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f1)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(QRectF(local.left() + 14, local.bottom() - 46, 200, 20), Qt.AlignmentFlag.AlignVCenter, ph["name"])
            f2 = QFont("Microsoft YaHei UI")
            f2.setPixelSize(11)
            painter.setFont(f2)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(local.left() + 14, local.bottom() - 25, 220, 16), Qt.AlignmentFlag.AlignVCenter, "点击翻面查看完整图鉴档案 ↻")
        else:
            f1 = QFont("Microsoft YaHei UI")
            f1.setPixelSize(15)
            f1.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f1)
            painter.setPen(QColor(tok.primary))
            painter.drawText(QRectF(local.left() + 20, local.top() + 20, 280, 24), Qt.AlignmentFlag.AlignVCenter, f"{ph['name']} · 博物志档案")
            fb = QFont("Microsoft YaHei UI")
            fb.setPixelSize(12)
            painter.setFont(fb)
            rows = [
                ("拉丁学名", ph["latin"]),
                ("分类阶元", ph["taxonomy"]),
                ("拍摄地点", ph["location"]),
                ("光学参数", ph["exif"]),
                ("生涯状态", "已点亮 · 2026 年首次记录"),
            ]
            for k, (lab, val) in enumerate(rows):
                y = local.top() + 60 + k * 34
                painter.setPen(QColor(tok.text_muted))
                painter.drawText(QRectF(local.left() + 20, y, 72, 24), Qt.AlignmentFlag.AlignVCenter, lab)
                painter.setPen(QColor(tok.text_primary))
                painter.drawText(QRectF(local.left() + 94, y, 208, 24), Qt.AlignmentFlag.AlignVCenter, val)
        painter.restore()


# ------------------------------------------------------------------------------
# #28 3-Detent Spring Bottom Action Sheet
# ------------------------------------------------------------------------------

class BottomSheetDetentStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._detents = [64.0, 166.0, 286.0]
        self._detent_idx = 1
        self._h = Spring(self._detents[1], stiffness=300.0, damping=28.0)
        self._dragging = False
        self._drag_y0 = 0.0
        self._drag_h0 = 0.0
        self._caption_hint = "拖动顶部把手或点击档位按钮：底部抽屉在「收起 / 预览 / 展开」三档间磁吸停靠 · Space 循环切档"

    def _set_detent(self, idx: int) -> None:
        self._detent_idx = idx % len(self._detents)
        self._h.set_target(self._detents[self._detent_idx])
        self.wake()

    def replay(self) -> None:
        self._set_detent(self._detent_idx + 1)

    def _frame(self, r: QRectF) -> QRectF:
        return r.adjusted(54, 24, -54, -42)

    def mousePressEvent(self, e) -> None:
        fr = self._frame(QRectF(self.rect()))
        top_y = fr.bottom() - self._h.value
        if abs(e.position().y() - top_y) < 36.0 and fr.left() <= e.position().x() <= fr.right():
            self._dragging = True
            self._drag_y0 = e.position().y()
            self._drag_h0 = self._h.value
            return
        self.replay()

    def mouseMoveEvent(self, e) -> None:
        if self._dragging:
            dy = self._drag_y0 - e.position().y()
            self._h.snap(clamp(self._drag_h0 + dy, 48.0, 310.0))
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging:
            self._dragging = False
            best = min(range(len(self._detents)), key=lambda i: abs(self._detents[i] - self._h.value))
            self._set_detent(best)

    def step(self, dt: float) -> bool:
        return self._h.step(dt)

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        fr = self._frame(rect)
        clip = QPainterPath()
        clip.addRoundedRect(fr, 14.0, 14.0)
        painter.save()
        painter.setClipPath(clip)
        draw_rounded_pixmap(painter, fr, self.assets.photos[7]["hero"], 14.0)
        h = clamp(self._h.value, 48.0, fr.height() - 16.0)
        frac = clamp((h - 64.0) / 222.0)
        painter.fillRect(fr, QColor(8, 12, 16, int(round(frac * 90))))

        sh = QRectF(fr.left(), fr.bottom() - h, fr.width(), h + 16.0)
        draw_soft_shadow(painter, sh, 16.0, elevation=1.0, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(sh, 16.0, 16.0)
        # Drag pill handle
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tok.text_muted))
        painter.drawRoundedRect(QRectF(sh.center().x() - 22.0, sh.top() + 9.0, 44.0, 4.0), 2.0, 2.0)

        ft = QFont("Microsoft YaHei UI")
        ft.setPixelSize(13)
        ft.setWeight(QFont.Weight.DemiBold)
        painter.setFont(ft)
        painter.setPen(QColor(tok.text_primary))
        names = ["收起档", "预览档", "完整展开档"]
        painter.drawText(QRectF(sh.left() + 20, sh.top() + 22, 240, 24), Qt.AlignmentFlag.AlignVCenter, f"批量导出抽屉  ·  {names[self._detent_idx]}")
        draw_badge(painter, QRectF(sh.right() - 96, sh.top() + 23, 76, 22), "已选 12 张", QColor(tok.primary_container), QColor(tok.on_primary_container))

        if h > 100.0:
            fb = QFont("Microsoft YaHei UI")
            fb.setPixelSize(12)
            painter.setFont(fb)
            painter.setPen(QColor(tok.text_secondary))
            painter.drawText(QRectF(sh.left() + 20, sh.top() + 62, sh.width() - 40, 24), Qt.AlignmentFlag.AlignVCenter, "画幅比例：小红书 3:4  ·  长边 2048px  ·  已移除 GPS 精确经纬度")
            draw_pill_button(painter, QRectF(sh.left() + 20, sh.top() + 98, 130, 32), "开始隐私脱敏导出", tok, primary=True)
        if h > 205.0:
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(QRectF(sh.left() + 20, sh.top() + 150, sh.width() - 40, 96), Qt.TextFlag.TextWordWrap, "高级选项：\n• 自动内嵌 sRGB 色彩配置文件防止微信压灰\n• 保留镜头与快门 EXIF，仅抹除位置坐标与设备序列号\n• 输出目录：Pictures/BirdGalleryExports/2026-04")
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(fr, 14.0, 14.0)


# ------------------------------------------------------------------------------
# #29 Directional Cross-Slide View Transition
# ------------------------------------------------------------------------------

class DirectionalViewSlideStage(BaseEffectStage):
    def __init__(self, assets: SharedAssets, parent=None) -> None:
        super().__init__(assets, parent)
        self._pages = ["外观与主题", "鸟类分类名录", "外部修图联动", "性能与缓存"]
        self._cur = 0
        self._prev = -1
        self._dir = 1
        self._t = 1.0
        self._caption_hint = "点击顶部子页签体验方向性内容淡移切换（旧页 -18px 淡出、新页 +18px 滑入） · Space 翻页"

    def _go(self, idx: int) -> None:
        idx = idx % len(self._pages)
        if idx == self._cur:
            return
        self._dir = 1 if idx > self._cur else -1
        self._prev = self._cur
        self._cur = idx
        self._t = 0.0
        self.wake()

    def replay(self) -> None:
        self._go(self._cur + 1)

    def _tabs(self, r: QRectF) -> list[QRectF]:
        w = 112.0
        gap = 8.0
        tot = w * 4 + gap * 3
        x0 = r.center().x() - tot * 0.5
        y = r.top() + 30.0
        return [QRectF(x0 + i * (w + gap), y, w, 30.0) for i in range(4)]

    def mousePressEvent(self, e) -> None:
        for i, tr in enumerate(self._tabs(QRectF(self.rect()))):
            if tr.contains(e.position()):
                self._go(i)
                return

    def step(self, dt: float) -> bool:
        if self._t < 1.0:
            self._t = min(1.0, self._t + dt / 0.22)
            return True
        return False

    def _draw_page(self, painter: QPainter, card: QRectF, page_idx: int, tok) -> None:
        titles = [
            ("宋韵主题体系", "支持青瓷、宣纸、松烟、玄墨四套高对比色板实时切换，并同步系统窗口标题栏。"),
            ("鸟类分类名录", "内置郑四版与中国鸟类名录及 AviList 双轨映射，导出观鸟记录自动兼容主流平台。"),
            ("外部修图闭环", "支持 Ctrl+E 一键发送原片至 Photoshop / DxO / Lightroom，导出精修 JPG 自动继承鸟种。"),
            ("5 万+ 图库加速引擎", "单通道 O(1) 虚拟网格与按需窗口 LRU 缩略图解码，保障超大目录流畅滚动。"),
        ]
        t, desc = titles[page_idx]
        ft = QFont("Microsoft YaHei UI")
        ft.setPixelSize(15)
        ft.setWeight(QFont.Weight.DemiBold)
        painter.setFont(ft)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(QRectF(card.left() + 26, card.top() + 28, card.width() - 52, 26), Qt.AlignmentFlag.AlignVCenter, t)
        fb = QFont("Microsoft YaHei UI")
        fb.setPixelSize(12)
        painter.setFont(fb)
        painter.setPen(QColor(tok.text_secondary))
        painter.drawText(QRectF(card.left() + 26, card.top() + 66, card.width() - 52, 88), Qt.TextFlag.TextWordWrap, desc)
        draw_badge(painter, QRectF(card.left() + 26, card.bottom() - 48, 122, 24), f"设置分区 {page_idx + 1} / 4", QColor(tok.primary_container), QColor(tok.on_primary_container))

    def paint_stage(self, painter: QPainter, rect: QRectF, tok) -> None:
        for i, tr in enumerate(self._tabs(rect)):
            draw_pill_button(painter, tr, self._pages[i], tok, active=(i == self._cur))

        card = QRectF(rect.center().x() - 235.0, rect.top() + 78.0, 470.0, 224.0)
        draw_soft_shadow(painter, card, 14.0, elevation=0.45, is_dark=tok.is_dark)
        painter.setBrush(QColor(tok.card_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(card, 14.0, 14.0)

        clip = QPainterPath()
        clip.addRoundedRect(card, 14.0, 14.0)
        painter.save()
        painter.setClipPath(clip)
        e = out_quart(self._t)
        if self._prev >= 0 and self._t < 1.0:
            painter.save()
            painter.setOpacity(1.0 - e)
            painter.translate(-self._dir * 22.0 * e, 0.0)
            self._draw_page(painter, card, self._prev, tok)
            painter.restore()
        painter.save()
        painter.setOpacity(e)
        painter.translate(self._dir * 22.0 * (1.0 - e), 0.0)
        self._draw_page(painter, card, self._cur, tok)
        painter.restore()
        painter.restore()


def get_specs() -> list[EffectSpec]:
    cat = "卡片、面板与抽屉"
    return [
        EffectSpec(23, cat, "液压临界阻尼手风琴", "macOS Inspector", "右侧检视栏折叠卡片", "零反弹平滑展收高度 + 0°↔90° 丝滑旋转箭头", HydraulicAccordionStage),
        EffectSpec(24, cat, "侧栏抽屉弹性收展", "Arc / Lightroom Zen", "沉浸模式左右侧栏", "左右侧栏弹簧滑隐，中央照片区平滑扩张重排", SpringSidebarDrawerStage),
        EffectSpec(25, cat, "居中弹窗弹簧浮现", "macOS Modal", "设置/水印/分享弹窗", "0.93→1.0 缩放 + 轻盈上浮 + 同步背景遮罩压暗", ModalSpringPopStage),
        EffectSpec(26, cat, "锚点角点气泡展开", "macOS Popover", "工具栏菜单与曝光浮窗", "从触发按钮精确角点原点缩放展开，空间关系清晰", AnchoredPopoverUnfoldStage),
        EffectSpec(27, cat, "博物志卡片正反翻面", "Editorial / Craft", "图鉴卡片正反面详情", "纯 2D 透视翻转查看正面美图与背面完整学名/GPS", EditorialCardFlipStage),
        EffectSpec(28, cat, "底部抽屉三档磁吸", "Apple Maps Sheet", "批量导出/标签抽屉", "可拖可点在「收起/预览/展开」三档间磁吸停靠", BottomSheetDetentStage),
        EffectSpec(29, cat, "设置分页方向淡移", "iOS / Linear Settings", "设置页签与地图切换", "根据左右方向执行 22px 交叉滑动淡入淡出", DirectionalViewSlideStage),
    ]
