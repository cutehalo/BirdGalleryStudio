"""Bird-Safe Stealth Share Studio Dialog:
- Left: Interactive manual crop canvas with Rule-of-Thirds, 8 resize handles, aspect locks & Smart Bird Auto-Frame.
- Middle: Live Mobile Feed Simulator for Xiaohongshu (Note Detail + 2-Column Discovery Cover) & WeChat Moments (Single / 2x2 / 3x3 9-Grid 1:1 crop!).
- Right: Privacy Shield (100% GPS/Serial strip + sRGB + subtle corner signature) & Anti-Compression real-time tone/sharpen controls + Clipboard Copy & Batch Export.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.focus_eval import norm_photo_key
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme
from bird_gallery.models import PhotoRecord
from bird_gallery.stealth_share import (
    CROP_RATIOS,
    SHARE_PRESETS,
    StealthShareOptions,
    clamp_crop_norm,
    compute_smart_bird_crop_norm,
    encode_stealth_jpeg_bytes,
    export_stealth_share_photo,
    fit_crop_to_aspect,
    load_source_pil_for_share,
    process_stealth_image,
)


def _pil_rgb_to_qpixmap(pil_rgb: Image.Image) -> QPixmap:
    rgb = pil_rgb.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qim = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qim)


def _crop_center_square_pixmap(pm: QPixmap) -> QPixmap:
    """Exact 1:1 center-crop simulating WeChat Moments 9-grid / Xiaohongshu square preview."""
    if pm.isNull():
        return pm
    w, h = pm.width(), pm.height()
    side = min(w, h)
    x = (w - side) // 2
    y = (h - side) // 2
    return pm.copy(x, y, side, side)


class InteractiveCropCanvas(QWidget):
    """Tactile manual crop canvas with dimmed outer veil, Rule-of-Thirds grid, and 8 drag/resize handles."""

    crop_changed = Signal(tuple)  # Emits normalized (x, y, w, h)

    HANDLE_HIT = 11.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(360, 320)
        self.setMouseTracking(True)

        self._pixmap: QPixmap = QPixmap()
        self._orig_size: tuple[int, int] = (1, 1)
        self._crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._aspect_lock: float | None = None  # width / height, or None for free
        self._drag_mode: str = ""  # "move" | "tl"|"tr"|"bl"|"br"|"l"|"r"|"t"|"b"
        self._drag_start_pos = QPointF()
        self._drag_start_crop = (0.0, 0.0, 1.0, 1.0)

    def set_image(self, pm: QPixmap, orig_size: tuple[int, int], crop_norm: tuple[float, float, float, float]) -> None:
        self._pixmap = pm
        self._orig_size = (max(1, int(orig_size[0])), max(1, int(orig_size[1])))
        self._crop_norm = clamp_crop_norm(crop_norm)
        self.update()

    def set_crop_norm(self, crop_norm: tuple[float, float, float, float], *, emit: bool = False) -> None:
        self._crop_norm = clamp_crop_norm(crop_norm)
        self.update()
        if emit:
            self.crop_changed.emit(self._crop_norm)

    def set_aspect_lock(self, aspect_w_over_h: float | None) -> None:
        self._aspect_lock = aspect_w_over_h

    def crop_norm(self) -> tuple[float, float, float, float]:
        return self._crop_norm

    def _image_draw_rect(self) -> QRectF:
        if self._pixmap.isNull():
            return QRectF()
        pad = 16.0
        aw = max(16.0, float(self.width()) - pad * 2.0)
        ah = max(16.0, float(self.height()) - pad * 2.0)
        pw = max(1.0, float(self._pixmap.width()))
        ph = max(1.0, float(self._pixmap.height()))
        scale = min(aw / pw, ah / ph)
        dw = pw * scale
        dh = ph * scale
        return QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)

    def _crop_pixel_rect(self, img_r: QRectF) -> QRectF:
        x, y, w, h = self._crop_norm
        return QRectF(
            img_r.left() + x * img_r.width(),
            img_r.top() + y * img_r.height(),
            w * img_r.width(),
            h * img_r.height(),
        )

    def _hit_test(self, pos: QPointF) -> str:
        img_r = self._image_draw_rect()
        if img_r.isEmpty():
            return ""
        cr = self._crop_pixel_rect(img_r)
        r = self.HANDLE_HIT
        corners = {
            "tl": cr.topLeft(),
            "tr": cr.topRight(),
            "bl": cr.bottomLeft(),
            "br": cr.bottomRight(),
        }
        for name, pt in corners.items():
            if abs(pos.x() - pt.x()) <= r and abs(pos.y() - pt.y()) <= r:
                return name
        if abs(pos.x() - cr.left()) <= r and cr.top() <= pos.y() <= cr.bottom():
            return "l"
        if abs(pos.x() - cr.right()) <= r and cr.top() <= pos.y() <= cr.bottom():
            return "r"
        if abs(pos.y() - cr.top()) <= r and cr.left() <= pos.x() <= cr.right():
            return "t"
        if abs(pos.y() - cr.bottom()) <= r and cr.left() <= pos.x() <= cr.right():
            return "b"
        if cr.contains(pos):
            return "move"
        return ""

    def _cursor_for_hit(self, hit: str) -> Qt.CursorShape:
        return {
            "tl": Qt.CursorShape.SizeFDiagCursor,
            "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor,
            "bl": Qt.CursorShape.SizeBDiagCursor,
            "l": Qt.CursorShape.SizeHorCursor,
            "r": Qt.CursorShape.SizeHorCursor,
            "t": Qt.CursorShape.SizeVerCursor,
            "b": Qt.CursorShape.SizeVerCursor,
            "move": Qt.CursorShape.OpenHandCursor,
        }.get(hit, Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            hit = self._hit_test(pos)
            if hit:
                self._drag_mode = hit
                self._drag_start_pos = pos
                self._drag_start_crop = self._crop_norm
                if hit == "move":
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
        if not self._drag_mode:
            self.setCursor(self._cursor_for_hit(self._hit_test(pos)))
            return

        img_r = self._image_draw_rect()
        if img_r.width() < 10 or img_r.height() < 10:
            return
        dx = (pos.x() - self._drag_start_pos.x()) / img_r.width()
        dy = (pos.y() - self._drag_start_pos.y()) / img_r.height()
        sx, sy, sw, sh = self._drag_start_crop

        if self._drag_mode == "move":
            nx = max(0.0, min(1.0 - sw, sx + dx))
            ny = max(0.0, min(1.0 - sh, sy + dy))
            self._crop_norm = (nx, ny, sw, sh)
        else:
            x1, y1, x2, y2 = sx, sy, sx + sw, sy + sh
            min_s = 0.08
            if "l" in self._drag_mode:
                x1 = max(0.0, min(x2 - min_s, sx + dx))
            if "r" in self._drag_mode:
                x2 = min(1.0, max(x1 + min_s, sx + sw + dx))
            if "t" in self._drag_mode:
                y1 = max(0.0, min(y2 - min_s, sy + dy))
            if "b" in self._drag_mode:
                y2 = min(1.0, max(y1 + min_s, sy + sh + dy))

            nw = max(min_s, x2 - x1)
            nh = max(min_s, y2 - y1)

            if self._aspect_lock is not None and self._aspect_lock > 0:
                img_ar = float(self._orig_size[0]) / max(1.0, float(self._orig_size[1]))
                target_norm_ar = self._aspect_lock / img_ar  # desired nw / nh
                if self._drag_mode in ("t", "b"):
                    nw = nh * target_norm_ar
                    cx = (sx + sx + sw) * 0.5
                    x1 = max(0.0, min(1.0 - nw, cx - nw * 0.5))
                    if nw > 1.0:
                        nw = 1.0
                        nh = nw / target_norm_ar
                        x1 = 0.0
                    x2 = x1 + nw
                else:
                    nh = nw / target_norm_ar
                    if "t" in self._drag_mode:
                        y1 = y2 - nh
                    else:
                        y2 = y1 + nh
                    if y1 < 0.0:
                        y1 = 0.0
                        nh = y2 - y1
                        nw = nh * target_norm_ar
                        if "l" in self._drag_mode:
                            x1 = x2 - nw
                        else:
                            x2 = x1 + nw
                    elif y2 > 1.0:
                        y2 = 1.0
                        nh = y2 - y1
                        nw = nh * target_norm_ar
                        if "l" in self._drag_mode:
                            x1 = x2 - nw
                        else:
                            x2 = x1 + nw
                    if x1 < 0.0:
                        x1 = 0.0
                        nw = x2 - x1
                        nh = nw / target_norm_ar
                    elif x2 > 1.0:
                        x2 = 1.0
                        nw = x2 - x1
                        nh = nw / target_norm_ar

                if "l" in self._drag_mode:
                    x1 = max(0.0, x2 - nw)
                if "t" in self._drag_mode:
                    y1 = max(0.0, y2 - nh)

            self._crop_norm = clamp_crop_norm((x1, y1, nw, nh))

        self.update()
        self.crop_changed.emit(self._crop_norm)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_mode:
            self._drag_mode = ""
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            self.setCursor(self._cursor_for_hit(self._hit_test(pos)))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Darkroom canvas surface
        bg = QColor(tok.loupe_stage_bg if tok.mode == "dark" else tok.stage_bg)
        painter.fillRect(self.rect(), bg)
        painter.setPen(QPen(QColor(tok.border_subtle), 1.0))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10.0, 10.0)

        img_r = self._image_draw_rect()
        if img_r.isEmpty() or self._pixmap.isNull():
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "正在加载照片…")
            return

        # 1. Draw image
        painter.drawPixmap(img_r.toRect(), self._pixmap)

        # 2. Darkened veil outside crop box
        cr = self._crop_pixel_rect(img_r)
        veil = QPainterPath()
        veil.addRect(img_r)
        hole = QPainterPath()
        hole.addRect(cr)
        painter.fillPath(veil.subtracted(hole), QColor(0, 0, 0, 148))

        # 3. Rule-of-Thirds subtle grid inside crop box
        painter.setPen(QPen(QColor(255, 255, 255, 88), 0.9, Qt.PenStyle.SolidLine))
        for k in (1.0 / 3.0, 2.0 / 3.0):
            gx = cr.left() + cr.width() * k
            gy = cr.top() + cr.height() * k
            painter.drawLine(QPointF(gx, cr.top()), QPointF(gx, cr.bottom()))
            painter.drawLine(QPointF(cr.left(), gy), QPointF(cr.right(), gy))

        # 4. Crisp crop outline + tactile L-shaped corner brackets
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(cr)

        arm = min(14.0, cr.width() * 0.18, cr.height() * 0.18)
        accent = QColor(tok.primary)
        painter.setPen(QPen(accent, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        # TL, TR, BL, BR corner grips
        painter.drawLine(cr.topLeft(), QPointF(cr.left() + arm, cr.top()))
        painter.drawLine(cr.topLeft(), QPointF(cr.left(), cr.top() + arm))
        painter.drawLine(cr.topRight(), QPointF(cr.right() - arm, cr.top()))
        painter.drawLine(cr.topRight(), QPointF(cr.right(), cr.top() + arm))
        painter.drawLine(cr.bottomLeft(), QPointF(cr.left() + arm, cr.bottom()))
        painter.drawLine(cr.bottomLeft(), QPointF(cr.left(), cr.bottom() - arm))
        painter.drawLine(cr.bottomRight(), QPointF(cr.right() - arm, cr.bottom()))
        painter.drawLine(cr.bottomRight(), QPointF(cr.right(), cr.bottom() - arm))


class SocialFeedPreviewWidget(QWidget):
    """Live iPhone-framed Xiaohongshu (Detail / Discovery Feed) & WeChat Moments (Single / 9-Grid) Preview."""

    photo_clicked = Signal(int)  # Emits 0-based photo index when user clicks a Moments grid cell or carousel arrow

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(318, 520)
        self.setMouseTracking(True)

        self._platform = "xiaohongshu"  # "xiaohongshu" | "wechat_moments"
        self._xhs_submode = "detail"    # "detail" | "discovery"
        self._pixmaps: list[QPixmap] = []
        self._active_index: int = 0
        self._title_text: str = "今日观鸟记录 🪶"
        self._caption_text: str = "600mm · 自然原光记录"
        self._gps_stripped: bool = True
        self._clickable_cells: list[tuple[QRectF, int]] = []

    def set_platform(self, platform: str) -> None:
        if platform in ("xiaohongshu", "wechat_moments"):
            self._platform = platform
            self.update()

    def set_xhs_submode(self, submode: str) -> None:
        if submode in ("detail", "discovery"):
            self._xhs_submode = submode
            self.update()

    def set_preview_data(
        self,
        *,
        pixmaps: list[QPixmap],
        active_index: int,
        title: str,
        caption: str,
        gps_stripped: bool,
    ) -> None:
        self._pixmaps = list(pixmaps)
        self._active_index = max(0, min(max(0, len(self._pixmaps) - 1), int(active_index)))
        self._title_text = title
        self._caption_text = caption
        self._gps_stripped = gps_stripped
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            for rect, idx in self._clickable_cells:
                if rect.contains(pos):
                    self.photo_clicked.emit(idx)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._clickable_cells.clear()
        tok = get_active_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Compute realistic phone chassis rect centered inside widget
        pad_x = 12.0
        pad_y = 8.0
        max_w = min(334.0, float(self.width()) - pad_x * 2.0)
        max_h = float(self.height()) - pad_y * 2.0
        phone_w = min(max_w, max_h * 0.54)
        phone_h = min(max_h, phone_w / 0.50)
        px = (self.width() - phone_w) * 0.5
        py = (self.height() - phone_h) * 0.5
        outer_r = QRectF(px, py, phone_w, phone_h)

        # Phone outer titanium bezel & soft shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 62 if tok.mode == "dark" else 34))
        painter.drawRoundedRect(outer_r.adjusted(-2, 4, 2, 6), 30.0, 30.0)

        painter.setBrush(QColor("#1A1D24"))
        painter.setPen(QPen(QColor("#3A404E"), 1.6))
        painter.drawRoundedRect(outer_r, 28.0, 28.0)

        # Inner phone screen
        screen = outer_r.adjusted(8.0, 8.0, -8.0, -8.0)
        screen_path = QPainterPath()
        screen_path.addRoundedRect(screen, 22.0, 22.0)
        painter.save()
        painter.setClipPath(screen_path)

        # Clean realistic light mobile feed surface (matches authentic XHS & WeChat visual reality!)
        painter.fillRect(screen, QColor("#FFFFFF"))

        # Status bar + dynamic island pill
        island_w = min(76.0, screen.width() * 0.28)
        island_r = QRectF(screen.center().x() - island_w * 0.5, screen.top() + 7.0, island_w, 16.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#111318"))
        painter.drawRoundedRect(island_r, 8.0, 8.0)

        f_sys = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        painter.setFont(f_sys)
        painter.setPen(QColor("#22252A"))
        painter.drawText(QRectF(screen.left() + 14, screen.top() + 6, 42, 18), Qt.AlignmentFlag.AlignVCenter, "9:41")

        content = screen.adjusted(0.0, 28.0, 0.0, -14.0)
        if self._platform == "xiaohongshu":
            if self._xhs_submode == "discovery":
                self._paint_xhs_discovery(painter, content)
            else:
                self._paint_xhs_detail(painter, content)
        else:
            self._paint_wechat_moments(painter, content)

        # Home indicator bar
        ind_w = screen.width() * 0.34
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1E2024"))
        painter.drawRoundedRect(
            QRectF(screen.center().x() - ind_w * 0.5, screen.bottom() - 8.0, ind_w, 3.5),
            1.8,
            1.8,
        )
        painter.restore()

    def _draw_cover_pixmap(self, painter: QPainter, target: QRectF, pm: QPixmap, *, radius: float = 0.0) -> None:
        if pm.isNull():
            painter.fillRect(target, QColor("#EAECEF"))
            return
        painter.save()
        if radius > 0:
            clip = QPainterPath()
            clip.addRoundedRect(target, radius, radius)
            painter.setClipPath(clip)
        else:
            painter.setClipRect(target)
        pw = max(1.0, float(pm.width()))
        ph = max(1.0, float(pm.height()))
        scale = max(target.width() / pw, target.height() / ph)
        dw = pw * scale
        dh = ph * scale
        draw_r = QRectF(target.center().x() - dw * 0.5, target.center().y() - dh * 0.5, dw, dh)
        painter.drawPixmap(draw_r, pm, QRectF(0.0, 0.0, pw, ph))
        painter.restore()

    def _paint_xhs_detail(self, painter: QPainter, rect: QRectF) -> None:
        # Top app bar (author avatar + name + red follow pill)
        bar_h = 34.0
        painter.setPen(QColor("#333333"))
        f_b = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        painter.setFont(f_b)
        painter.drawText(QRectF(rect.left() + 10, rect.top(), 18, bar_h), Qt.AlignmentFlag.AlignVCenter, "‹")

        av = QRectF(rect.left() + 26, rect.top() + 7, 20, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2D6A5B"))
        painter.drawEllipse(av)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold))
        painter.drawText(av, Qt.AlignmentFlag.AlignCenter, "羽")

        painter.setPen(QColor("#222222"))
        painter.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold))
        painter.drawText(QRectF(av.right() + 6, rect.top(), 110, bar_h), Qt.AlignmentFlag.AlignVCenter, "鸟羽集观鸟手记")

        # Red follow pill
        fol_r = QRectF(rect.right() - 56, rect.top() + 7, 46, 20)
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#FF2442"), 1.0))
        painter.drawRoundedRect(fol_r, 10.0, 10.0)
        painter.setPen(QColor("#FF2442"))
        painter.setFont(QFont("Microsoft YaHei UI", 7, QFont.Weight.DemiBold))
        painter.drawText(fol_r, Qt.AlignmentFlag.AlignCenter, "关注")

        # Main media viewport (clamped accurately like Xiaohongshu: max 3:4 tall, max 4:3 wide!)
        pm = self._pixmaps[self._active_index] if self._pixmaps else QPixmap()
        media_top = rect.top() + bar_h
        max_media_h = rect.height() * 0.62
        if not pm.isNull():
            ar = float(pm.width()) / max(1.0, float(pm.height()))
            clamped_ar = max(0.75, min(1.333, ar))  # XHS exact 3:4 .. 4:3 display window!
            media_h = min(max_media_h, rect.width() / clamped_ar)
        else:
            media_h = min(max_media_h, rect.width() * 4.0 / 3.0)
        media_r = QRectF(rect.left(), media_top, rect.width(), media_h)
        self._draw_cover_pixmap(painter, media_r, pm, radius=0.0)

        # Page counter pill & clickable next/prev zones if multiple photos
        total = len(self._pixmaps)
        if total > 1:
            cnt_r = QRectF(media_r.right() - 40, media_r.top() + 10, 30, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 128))
            painter.drawRoundedRect(cnt_r, 9.0, 9.0)
            painter.setPen(QColor("#FFFFFF"))
            painter.setFont(QFont("Microsoft YaHei UI", 7, QFont.Weight.DemiBold))
            painter.drawText(cnt_r, Qt.AlignmentFlag.AlignCenter, f"{self._active_index + 1}/{total}")

            # Click left/right edges of image to flip carousel
            self._clickable_cells.append(
                (QRectF(media_r.left(), media_r.top(), media_r.width() * 0.35, media_r.height()), (self._active_index - 1) % total)
            )
            self._clickable_cells.append(
                (QRectF(media_r.right() - media_r.width() * 0.35, media_r.top(), media_r.width() * 0.35, media_r.height()), (self._active_index + 1) % total)
            )

            # Carousel indicator dots below image
            dot_y = media_r.bottom() + 7.0
            dot_span = total * 8.0
            start_x = rect.center().x() - dot_span * 0.5
            for i in range(total):
                c = QColor("#FF2442") if i == self._active_index else QColor("#D6D9DF")
                painter.setBrush(c)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(start_x + i * 8.0 + 3.0, dot_y), 2.3, 2.3)
            text_y = dot_y + 10.0
        else:
            text_y = media_r.bottom() + 10.0

        # Title + caption + privacy indicator
        f_title = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
        painter.setFont(f_title)
        painter.setPen(QColor("#1F2329"))
        fm_t = QFontMetrics(f_title)
        tw = int(rect.width() - 24)
        painter.drawText(
            QRectF(rect.left() + 12, text_y, tw, 18),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_t.elidedText(self._title_text, Qt.TextElideMode.ElideRight, tw),
        )

        f_cap = QFont("Microsoft YaHei UI", 7)
        painter.setFont(f_cap)
        painter.setPen(QColor("#555B66"))
        painter.drawText(
            QRectF(rect.left() + 12, text_y + 20, tw, 28),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
            self._caption_text,
        )

        # Privacy pill + XHS bottom engagement strip
        foot_y = rect.bottom() - 26.0
        painter.setPen(QPen(QColor("#F0F1F4"), 1.0))
        painter.drawLine(QPointF(rect.left(), foot_y - 4), QPointF(rect.right(), foot_y - 4))
        painter.setFont(QFont("Microsoft YaHei UI", 7))
        painter.setPen(QColor("#10B981" if self._gps_stripped else "#D97706"))
        painter.drawText(
            QRectF(rect.left() + 12, foot_y, 128, 22),
            Qt.AlignmentFlag.AlignVCenter,
            "🔒 GPS已脱敏" if self._gps_stripped else "⚠ 未剥离GPS",
        )
        painter.setPen(QColor("#4E535E"))
        painter.drawText(
            QRectF(rect.right() - 120, foot_y, 108, 22),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            "♡ 168   ☆ 64   💬 18",
        )

    def _paint_xhs_discovery(self, painter: QPainter, rect: QRectF) -> None:
        # Xiaohongshu 2-column discovery feed simulation (checks cover impact & crop!)
        painter.fillRect(rect, QColor("#F6F7F9"))
        f_tab = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        painter.setFont(f_tab)
        painter.setPen(QColor("#8C929D"))
        painter.drawText(QRectF(rect.left(), rect.top(), rect.width(), 28), Qt.AlignmentFlag.AlignCenter, "关注     发现     附近")
        painter.setPen(QPen(QColor("#FF2442"), 2.0))
        painter.drawLine(QPointF(rect.center().x() - 10, rect.top() + 24), QPointF(rect.center().x() + 10, rect.top() + 24))

        gap = 6.0
        col_w = (rect.width() - gap * 3.0) * 0.5
        left_x = rect.left() + gap
        right_x = left_x + col_w + gap
        top_y = rect.top() + 34.0

        # Active user note card on top-left (real cover crop ratio 3:4 .. 4:3)
        pm = self._pixmaps[self._active_index] if self._pixmaps else QPixmap()
        if not pm.isNull():
            ar = max(0.75, min(1.333, float(pm.width()) / max(1.0, float(pm.height()))))
            img_h = col_w / ar
        else:
            img_h = col_w * 4.0 / 3.0
        card_r = QRectF(left_x, top_y, col_w, img_h + 44.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(card_r, 8.0, 8.0)
        self._draw_cover_pixmap(painter, QRectF(left_x, top_y, col_w, img_h), pm, radius=8.0)

        f_t = QFont("Microsoft YaHei UI", 7, QFont.Weight.DemiBold)
        painter.setFont(f_t)
        painter.setPen(QColor("#22252A"))
        fm = QFontMetrics(f_t)
        painter.drawText(
            QRectF(left_x + 6, top_y + img_h + 5, col_w - 12, 16),
            Qt.AlignmentFlag.AlignVCenter,
            fm.elidedText(self._title_text, Qt.TextElideMode.ElideRight, int(col_w - 12)),
        )
        painter.setFont(QFont("Microsoft YaHei UI", 6))
        painter.setPen(QColor("#8C929D"))
        painter.drawText(
            QRectF(left_x + 6, top_y + img_h + 23, col_w - 12, 14),
            Qt.AlignmentFlag.AlignVCenter,
            "鸟羽集 · ♡ 168",
        )

        # Muted neighbor placeholder cards so user immediately feels how their cover pops in the feed!
        placeholders = [
            (right_x, top_y, col_w, col_w * 1.15, "湿地晨雾记录"),
            (right_x, top_y + col_w * 1.15 + 48, col_w, col_w * 0.92, "长焦打鸟心得"),
            (left_x, card_r.bottom() + gap, col_w, max(60.0, rect.bottom() - card_r.bottom() - gap - 42), "春季候鸟迁徙"),
        ]
        for px, py, pw, ph, label in placeholders:
            if py + 40 > rect.bottom():
                continue
            cr = QRectF(px, py, pw, min(ph + 36, rect.bottom() - py))
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(cr, 8.0, 8.0)
            painter.setBrush(QColor("#E6E9EF"))
            painter.drawRoundedRect(QRectF(px, py, pw, max(24.0, cr.height() - 34)), 8.0, 8.0)
            painter.setPen(QColor("#9AA0AA"))
            painter.setFont(QFont("Microsoft YaHei UI", 7))
            painter.drawText(QRectF(px + 6, cr.bottom() - 28, pw - 12, 22), Qt.AlignmentFlag.AlignVCenter, label)

    def _paint_wechat_moments(self, painter: QPainter, rect: QRectF) -> None:
        # WeChat Moments header
        painter.setPen(QColor("#1F2329"))
        painter.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.DemiBold))
        painter.drawText(QRectF(rect.left(), rect.top(), rect.width(), 30), Qt.AlignmentFlag.AlignCenter, "朋友圈")
        painter.setPen(QPen(QColor("#EFEFEF"), 1.0))
        painter.drawLine(QPointF(rect.left(), rect.top() + 30), QPointF(rect.right(), rect.top() + 30))

        top_y = rect.top() + 42.0
        # Avatar + Nickname + Post Text
        av = QRectF(rect.left() + 12, top_y, 32, 32)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2F5E51"))
        painter.drawRoundedRect(av, 5.0, 5.0)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        painter.drawText(av, Qt.AlignmentFlag.AlignCenter, "羽")

        col_x = av.right() + 9.0
        col_w = rect.right() - col_x - 12.0

        painter.setPen(QColor("#576B95"))
        painter.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold))
        painter.drawText(QRectF(col_x, top_y - 1, col_w, 16), Qt.AlignmentFlag.AlignVCenter, "观鸟摄影笔记")

        painter.setPen(QColor("#1F2329"))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.drawText(
            QRectF(col_x, top_y + 17, col_w, 32),
            Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            f"{self._title_text}\n{self._caption_text}",
        )

        media_y = top_y + 54.0
        n = min(9, len(self._pixmaps))
        if n <= 1:
            # WeChat single-photo adaptive aspect clamping
            pm = self._pixmaps[0] if self._pixmaps else QPixmap()
            max_side = min(col_w * 0.86, 178.0)
            if not pm.isNull():
                ar = float(pm.width()) / max(1.0, float(pm.height()))
                if ar >= 1.0:
                    w = max_side
                    h = max(max_side * 0.42, min(max_side, w / ar))
                else:
                    h = max_side
                    w = max(max_side * 0.45, min(max_side, h * ar))
            else:
                w, h = max_side, max_side * 0.75
            mr = QRectF(col_x, media_y, w, h)
            self._draw_cover_pixmap(painter, mr, pm, radius=2.0)
            bottom_y = mr.bottom()
        else:
            # Authentic WeChat 2x2 (for 4 photos) or 3x3 1:1 center-crop grid!
            cols = 2 if n == 4 else 3
            gap = 4.0
            tile = min(66.0, (col_w - gap * (cols - 1)) / float(cols))
            rows_used = (n + cols - 1) // cols
            for idx in range(n):
                r_i = idx // cols
                c_i = idx % cols
                tr = QRectF(col_x + c_i * (tile + gap), media_y + r_i * (tile + gap), tile, tile)
                sq = _crop_center_square_pixmap(self._pixmaps[idx])
                self._draw_cover_pixmap(painter, tr, sq, radius=2.0)
                if idx == self._active_index:
                    painter.setPen(QPen(QColor("#07C160"), 2.0))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(tr.adjusted(1, 1, -1, -1))
                self._clickable_cells.append((tr, idx))
            bottom_y = media_y + rows_used * (tile + gap) - gap

        # Privacy location line & WeChat timestamp/comment pill
        meta_y = bottom_y + 10.0
        painter.setFont(QFont("Microsoft YaHei UI", 7))
        if self._gps_stripped:
            painter.setPen(QColor("#07C160"))
            painter.drawText(QRectF(col_x, meta_y, col_w, 15), Qt.AlignmentFlag.AlignVCenter, "🔒 已隐藏精准 GPS 位置（保护鸟点）")
        else:
            painter.setPen(QColor("#D97706"))
            painter.drawText(QRectF(col_x, meta_y, col_w, 15), Qt.AlignmentFlag.AlignVCenter, "⚠ 原图可能保留 GPS 坐标")

        painter.setPen(QColor("#999999"))
        painter.drawText(QRectF(col_x, meta_y + 18, 90, 16), Qt.AlignmentFlag.AlignVCenter, "刚刚")

        # WeChat light-grey "••" action pill
        act_r = QRectF(col_x + col_w - 28, meta_y + 18, 28, 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#F3F4F6"))
        painter.drawRoundedRect(act_r, 3.0, 3.0)
        painter.setPen(QColor("#576B95"))
        painter.drawText(act_r, Qt.AlignmentFlag.AlignCenter, "••")

        if n > 1:
            painter.setPen(QColor("#8A9099"))
            painter.setFont(QFont("Microsoft YaHei UI", 7))
            painter.drawText(
                QRectF(rect.left() + 12, rect.bottom() - 28, rect.width() - 24, 20),
                Qt.AlignmentFlag.AlignCenter,
                "💡 点击九宫格任意方图，可在左侧实时调整裁切构图",
            )


class StealthShareDialog(QDialog):
    """Bird-Safe Stealth Share Studio with interactive manual crop & live Xiaohongshu/WeChat preview."""

    def __init__(
        self,
        parent: QWidget,
        photos: list[PhotoRecord],
        *,
        existing_bird_boxes: dict[str, tuple[tuple[float, float, float, float], float]] | None = None,
        initial_preset: str = "xiaohongshu",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StealthShareDialog")
        self.setWindowTitle("社媒分享导出 · 裁切 · 小红书/朋友圈实时预览")
        self.resize(1320, 820)
        self.setMinimumSize(1120, 690)

        self._photos = list(photos[:9])  # Cap at 9 photos for 9-grid Moments & Xiaohongshu carousel
        self._bird_boxes = existing_bird_boxes or {}
        self._active_idx = 0
        self._source_pils: dict[int, Image.Image] = {}
        self._orig_sizes: dict[int, tuple[int, int]] = {}
        self._per_photo_crops: dict[int, tuple[float, float, float, float]] = {}
        self._per_photo_ratios: dict[int, str] = {}
        self._preview_pixmaps: list[QPixmap] = [QPixmap() for _ in self._photos]
        self._exported_paths: list[Path] = []

        preset = SHARE_PRESETS.get(initial_preset, SHARE_PRESETS["xiaohongshu"])
        self._options = StealthShareOptions(
            preset_key=preset.key,
            max_long_edge=preset.max_long_edge,
            jpeg_quality=preset.jpeg_quality,
            max_file_mb=preset.max_file_mb,
            sharpen_amount=preset.sharpen_amount,
        )

        self._refresh_all_pending = False
        self._preview_debounce = QTimer(self)
        self._preview_debounce.setSingleShot(True)
        self._preview_debounce.setInterval(25)
        self._preview_debounce.timeout.connect(self._on_preview_debounce_timeout)

        self._build_ui()
        apply_window_theme_chrome(self)
        self._load_all_working_buffers()
        self._select_preset(preset.key, reset_crop=True)
        self._select_photo(0)

    @property
    def exported_paths(self) -> list[Path]:
        return list(self._exported_paths)

    def _build_ui(self) -> None:
        tok = get_active_theme()
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ---- Top Header Bar ----
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        lbl_title = QLabel("社媒分享导出")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hdr.addWidget(lbl_title)

        lbl_sub = QLabel(f"共 {len(self._photos)} 张待发照片 · 纯本地处理 · 零修改原图")
        lbl_sub.setObjectName("MutedHintLabel")
        hdr.addWidget(lbl_sub)
        hdr.addStretch(1)

        self.preset_buttons: dict[str, QPushButton] = {}
        for pkey, preset in SHARE_PRESETS.items():
            btn = QPushButton(preset.label)
            btn.setObjectName("SegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(preset.subtitle)
            btn.clicked.connect(lambda _c=False, k=pkey: self._select_preset(k, reset_crop=True))
            hdr.addWidget(btn)
            self.preset_buttons[pkey] = btn
        root.addLayout(hdr)

        # ---- Main 3-Column Studio Body ----
        body = QHBoxLayout()
        body.setSpacing(12)

        # === Column 1: Interactive Manual Crop Workspace ===
        col_left = QFrame()
        col_left.setObjectName("InspectorCard")
        cl_lay = QVBoxLayout(col_left)
        cl_lay.setContentsMargins(10, 10, 10, 10)
        cl_lay.setSpacing(8)

        ratio_row = QHBoxLayout()
        ratio_row.setSpacing(4)
        self.ratio_buttons: dict[str, QPushButton] = {}
        for rkey, rlabel, _val in CROP_RATIOS:
            rb = QPushButton(rlabel)
            rb.setObjectName("SubtleActionBtn")
            rb.setCheckable(True)
            rb.setFixedHeight(26)
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            rb.clicked.connect(lambda _c=False, k=rkey: self._apply_aspect_ratio(k))
            ratio_row.addWidget(rb)
            self.ratio_buttons[rkey] = rb

        ratio_row.addStretch(1)
        self.btn_smart_bird = QPushButton("✨ 框鸟")
        self.btn_smart_bird.setObjectName("SubtleActionBtn")
        self.btn_smart_bird.setFixedHeight(26)
        self.btn_smart_bird.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_smart_bird.setToolTip("根据鸟体定位自动居中裁切（之后仍可自由手调）")
        self.btn_smart_bird.clicked.connect(self._auto_frame_bird)
        ratio_row.addWidget(self.btn_smart_bird)

        self.btn_reset_crop = QPushButton("重置")
        self.btn_reset_crop.setObjectName("SubtleActionBtn")
        self.btn_reset_crop.setFixedHeight(26)
        self.btn_reset_crop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_crop.clicked.connect(self._reset_current_crop)
        ratio_row.addWidget(self.btn_reset_crop)
        cl_lay.addLayout(ratio_row)

        self.crop_canvas = InteractiveCropCanvas(col_left)
        self.crop_canvas.crop_changed.connect(self._on_manual_crop_changed)
        cl_lay.addWidget(self.crop_canvas, 1)

        # Telemetry + multi-photo switcher strip
        self.lbl_crop_telemetry = QLabel("裁切尺寸：—")
        self.lbl_crop_telemetry.setObjectName("MutedHintLabel")
        cl_lay.addWidget(self.lbl_crop_telemetry)

        self.photo_strip_buttons: list[QPushButton] = []
        if len(self._photos) > 1:
            strip_row = QHBoxLayout()
            strip_row.setSpacing(6)
            lbl_s = QLabel("组图切换：")
            lbl_s.setObjectName("MutedHintLabel")
            strip_row.addWidget(lbl_s)
            for idx, ph in enumerate(self._photos):
                pb = QPushButton(f"{idx + 1:02d}")
                pb.setObjectName("CompactIconBtn")
                pb.setCheckable(True)
                pb.setFixedSize(34, 26)
                pb.setToolTip(ph.file_name)
                pb.setCursor(Qt.CursorShape.PointingHandCursor)
                pb.clicked.connect(lambda _c=False, i=idx: self._select_photo(i))
                strip_row.addWidget(pb)
                self.photo_strip_buttons.append(pb)
            strip_row.addStretch(1)
            cl_lay.addLayout(strip_row)

        body.addWidget(col_left, 5)

        # === Column 2: Live Mobile Social Feed Preview ===
        col_mid = QFrame()
        col_mid.setObjectName("InspectorCard")
        cm_lay = QVBoxLayout(col_mid)
        cm_lay.setContentsMargins(10, 10, 10, 10)
        cm_lay.setSpacing(8)

        prev_hdr = QHBoxLayout()
        prev_hdr.setSpacing(6)
        self.btn_prev_xhs = QPushButton("📕 小红书预览")
        self.btn_prev_wc = QPushButton("💬 朋友圈预览")
        for b in (self.btn_prev_xhs, self.btn_prev_wc):
            b.setObjectName("SubtleActionBtn")
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            prev_hdr.addWidget(b, 1)
        self.btn_prev_xhs.setChecked(True)
        self.btn_prev_xhs.clicked.connect(lambda: self._switch_social_preview("xiaohongshu"))
        self.btn_prev_wc.clicked.connect(lambda: self._switch_social_preview("wechat_moments"))
        cm_lay.addLayout(prev_hdr)

        # Sub-toggle for Xiaohongshu Detail vs Discovery 2-column cover
        self.xhs_sub_row = QWidget()
        xs_lay = QHBoxLayout(self.xhs_sub_row)
        xs_lay.setContentsMargins(0, 0, 0, 0)
        xs_lay.setSpacing(6)
        self.btn_xhs_detail = QPushButton("笔记详情页")
        self.btn_xhs_disc = QPushButton("发现页双列封面")
        for b in (self.btn_xhs_detail, self.btn_xhs_disc):
            b.setObjectName("SubtleActionBtn")
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            xs_lay.addWidget(b, 1)
        self.btn_xhs_detail.setChecked(True)
        self.btn_xhs_detail.clicked.connect(lambda: self._switch_xhs_submode("detail"))
        self.btn_xhs_disc.clicked.connect(lambda: self._switch_xhs_submode("discovery"))
        cm_lay.addWidget(self.xhs_sub_row)

        self.social_preview = SocialFeedPreviewWidget(col_mid)
        self.social_preview.photo_clicked.connect(self._select_photo)
        cm_lay.addWidget(self.social_preview, 1)

        # Editable preview title so user sees their real title in the mockup
        self.edit_preview_title = QLineEdit(self._default_preview_title())
        self.edit_preview_title.setPlaceholderText("预览标题（仅用于手机效果模拟）")
        self.edit_preview_title.textChanged.connect(lambda _t: self._sync_social_preview())
        cm_lay.addWidget(self.edit_preview_title)

        body.addWidget(col_mid, 4)

        # === Column 3: Privacy Shield & Anti-Compression Controls ===
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setFixedWidth(332)

        col_right = QFrame()
        col_right.setObjectName("InspectorCard")
        cr_lay = QVBoxLayout(col_right)
        cr_lay.setContentsMargins(12, 12, 12, 12)
        cr_lay.setSpacing(10)

        lbl_priv = QLabel("隐私与元数据脱敏")
        lbl_priv.setStyleSheet("font-size: 13px; font-weight: 700;")
        cr_lay.addWidget(lbl_priv)

        self.chk_strip_gps = QCheckBox("彻底清除精确 GPS 经纬度坐标")
        self.chk_strip_gps.setChecked(True)
        self.chk_strip_gps.toggled.connect(self._on_option_changed)
        cr_lay.addWidget(self.chk_strip_gps)

        self.chk_strip_serial = QCheckBox("清除机身 / 镜头序列号与 MakerNote")
        self.chk_strip_serial.setChecked(True)
        self.chk_strip_serial.toggled.connect(self._on_option_changed)
        cr_lay.addWidget(self.chk_strip_serial)

        self.chk_keep_exif = QCheckBox("仅保留安全光学参数（机型/焦段/光圈/快门）")
        self.chk_keep_exif.setChecked(True)
        self.chk_keep_exif.toggled.connect(self._on_option_changed)
        cr_lay.addWidget(self.chk_keep_exif)

        self.chk_srgb = QCheckBox("强制转换标准 sRGB（防手机偏色发灰）")
        self.chk_srgb.setChecked(True)
        self.chk_srgb.toggled.connect(self._on_option_changed)
        cr_lay.addWidget(self.chk_srgb)

        div_a = QFrame()
        div_a.setFixedHeight(1)
        div_a.setStyleSheet(f"background-color: {tok.border_subtle};")
        cr_lay.addWidget(div_a)

        lbl_tune = QLabel("✨ 抗压缩画质与微调（实时生效）")
        lbl_tune.setStyleSheet("font-size: 13px; font-weight: 700;")
        cr_lay.addWidget(lbl_tune)

        self.sl_sharpen, self.lbl_sharpen_val = self._add_slider(cr_lay, "羽质抗压锐化", 0, 100, self._options.sharpen_amount, "%")
        self.sl_bright, self.lbl_bright_val = self._add_slider(cr_lay, "暗部 / 亮度微调", -30, 30, 0, "")
        self.sl_contrast, self.lbl_contrast_val = self._add_slider(cr_lay, "通透 / 对比度", -25, 25, 0, "")
        self.sl_sat, self.lbl_sat_val = self._add_slider(cr_lay, "自然饱和度", -25, 25, 0, "")

        div_b = QFrame()
        div_b.setFixedHeight(1)
        div_b.setStyleSheet(f"background-color: {tok.border_subtle};")
        cr_lay.addWidget(div_b)

        lbl_out = QLabel("📦 输出规格与防盗署名")
        lbl_out.setStyleSheet("font-size: 13px; font-weight: 700;")
        cr_lay.addWidget(lbl_out)

        edge_row = QHBoxLayout()
        edge_row.addWidget(QLabel("长边上限"))
        self.combo_edge = QComboBox()
        for label, px in (
            ("1600 px (记录中心)", 1600),
            ("1920 px (小红书/朋友圈)", 1920),
            ("2560 px (超清大图)", 2560),
            ("裁切后原分辨率", 0),
        ):
            self.combo_edge.addItem(label, px)
        self.combo_edge.setCurrentIndex(1)
        self.combo_edge.currentIndexChanged.connect(self._on_option_changed)
        edge_row.addWidget(self.combo_edge, 1)
        cr_lay.addLayout(edge_row)

        self.sl_quality, self.lbl_quality_val = self._add_slider(cr_lay, "JPEG 品质上限", 75, 98, self._options.jpeg_quality, "")

        self.edit_signature = QLineEdit()
        self.edit_signature.setPlaceholderText("可选角落防盗署名（留空则不加）")
        self.edit_signature.textChanged.connect(self._on_option_changed)
        cr_lay.addWidget(self.edit_signature)

        sig_row = QHBoxLayout()
        self.combo_sig_corner = QComboBox()
        for lbl, key in (("右下角", "bottom_right"), ("左下角", "bottom_left"), ("右上角", "top_right"), ("左上角", "top_left")):
            self.combo_sig_corner.addItem(lbl, key)
        self.combo_sig_corner.currentIndexChanged.connect(self._on_option_changed)
        sig_row.addWidget(self.combo_sig_corner, 1)
        self.sl_sig_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_sig_opacity.setRange(15, 75)
        self.sl_sig_opacity.setValue(36)
        self.sl_sig_opacity.setToolTip("署名透明度")
        self.sl_sig_opacity.valueChanged.connect(self._on_option_changed)
        sig_row.addWidget(self.sl_sig_opacity, 1)
        cr_lay.addLayout(sig_row)

        cr_lay.addStretch(1)
        right_scroll.setWidget(col_right)
        body.addWidget(right_scroll, 0)
        root.addLayout(body, 1)

        # ---- Bottom Action Bar ----
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.lbl_export_summary = QLabel("准备就绪 · 脱敏后将生成全新无 GPS 的 sRGB 图像")
        self.lbl_export_summary.setObjectName("MutedHintLabel")
        foot.addWidget(self.lbl_export_summary, 1)

        self.btn_copy_clipboard = QPushButton("复制当前图到剪贴板")
        self.btn_copy_clipboard.setObjectName("SubtleActionBtn")
        self.btn_copy_clipboard.setIcon(get_svg_icon("export", size=14))
        self.btn_copy_clipboard.setFixedHeight(32)
        self.btn_copy_clipboard.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_clipboard.clicked.connect(self._copy_current_to_clipboard)
        foot.addWidget(self.btn_copy_clipboard)

        self.btn_export = QPushButton(f"导出全部 ({len(self._photos)} 张)...")
        self.btn_export.setObjectName("PrimaryButton")
        self.btn_export.setFixedHeight(32)
        self.btn_export.setMinimumWidth(160)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._export_all_photos)
        foot.addWidget(self.btn_export)

        btn_cancel = QPushButton("关闭")
        btn_cancel.setObjectName("SubtleActionBtn")
        btn_cancel.setFixedHeight(32)
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        foot.addWidget(btn_cancel)
        root.addLayout(foot)

    def _add_slider(
        self,
        layout: QVBoxLayout,
        title: str,
        lo: int,
        hi: int,
        val: int,
        suffix: str,
    ) -> tuple[QSlider, QLabel]:
        row = QHBoxLayout()
        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 12px;")
        val_lbl = QLabel(f"{val}{suffix}")
        val_lbl.setObjectName("MutedHintLabel")
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(lbl)
        row.addStretch(1)
        row.addWidget(val_lbl)
        layout.addLayout(row)

        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(val)
        sl.valueChanged.connect(lambda v, l=val_lbl, s=suffix: (l.setText(f"{v}{s}"), self._on_option_changed()))
        layout.addWidget(sl)
        return sl, val_lbl

    def _default_preview_title(self) -> str:
        names: list[str] = []
        for p in self._photos:
            for sp in p.all_species_cn:
                clean = sp.strip()
                if clean and clean != "未知鸟种" and clean not in names:
                    names.append(clean)
        if names:
            return f"今日份的{' · '.join(names[:2])} 🪶"
        return "山野观鸟实拍记录 🪶"

    def _active_caption_text(self) -> str:
        if not (0 <= self._active_idx < len(self._photos)):
            return ""
        ph = self._photos[self._active_idx]
        parts: list[str] = []
        if ph.exif.camera_model:
            parts.append(ph.exif.camera_model)
        if ph.exif.focal_length_mm:
            parts.append(f"{int(round(ph.exif.focal_length_mm))}mm")
        if ph.exif.aperture:
            parts.append(f"f/{ph.exif.aperture:g}")
        if ph.exif.shutter_speed:
            parts.append(f"{ph.exif.shutter_speed}s")
        if ph.exif.iso:
            parts.append(f"ISO {ph.exif.iso}")
        return " · ".join(parts) if parts else "长焦生态实拍 · 鸟羽集整理"

    def _load_all_working_buffers(self) -> None:
        """Load fast working RGB buffers (<= 1400px) so dragging crop & tone sliders stays <15ms real-time."""
        for idx, ph in enumerate(self._photos):
            try:
                src = load_source_pil_for_share(ph.file_path)
                self._orig_sizes[idx] = src.size
                work = src.copy()
                if max(work.width, work.height) > 1280:
                    work.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                self._source_pils[idx] = work
            except Exception:
                fallback = Image.new("RGB", (800, 600), (42, 48, 56))
                self._orig_sizes[idx] = (800, 600)
                self._source_pils[idx] = fallback
            self._per_photo_crops[idx] = (0.0, 0.0, 1.0, 1.0)
            self._per_photo_ratios[idx] = "free"

    def _select_preset(self, preset_key: str, *, reset_crop: bool = False) -> None:
        preset = SHARE_PRESETS.get(preset_key, SHARE_PRESETS["xiaohongshu"])
        self._options.preset_key = preset.key
        for k, btn in self.preset_buttons.items():
            btn.setChecked(k == preset.key)

        self.sl_sharpen.blockSignals(True)
        self.sl_sharpen.setValue(preset.sharpen_amount)
        self.lbl_sharpen_val.setText(f"{preset.sharpen_amount}%")
        self.sl_sharpen.blockSignals(False)

        self.sl_quality.blockSignals(True)
        self.sl_quality.setValue(preset.jpeg_quality)
        self.lbl_quality_val.setText(str(preset.jpeg_quality))
        self.sl_quality.blockSignals(False)

        self.combo_edge.blockSignals(True)
        for i in range(self.combo_edge.count()):
            if self.combo_edge.itemData(i) == preset.max_long_edge:
                self.combo_edge.setCurrentIndex(i)
                break
        self.combo_edge.blockSignals(False)

        self._options.max_file_mb = preset.max_file_mb
        if preset.key == "wechat_moments":
            self._switch_social_preview("wechat_moments")
        elif preset.key == "xiaohongshu":
            self._switch_social_preview("xiaohongshu")

        if reset_crop:
            for i in range(len(self._photos)):
                w, h = self._orig_sizes.get(i, (1, 1))
                ar = self._aspect_value_for_key(preset.default_ratio, w, h)
                self._per_photo_ratios[i] = preset.default_ratio
                self._per_photo_crops[i] = fit_crop_to_aspect(w, h, ar)
            self._sync_ratio_buttons()
            self._refresh_crop_canvas_for_active()
            self._recompute_all_previews()
        else:
            self._on_option_changed()

    def _aspect_value_for_key(self, ratio_key: str, img_w: int, img_h: int) -> float | None:
        for k, _lbl, val in CROP_RATIOS:
            if k == ratio_key:
                if val is not None and val < 0:
                    return float(img_w) / max(1.0, float(img_h))
                return val
        return None

    def _sync_ratio_buttons(self) -> None:
        cur = self._per_photo_ratios.get(self._active_idx, "free")
        for k, btn in self.ratio_buttons.items():
            btn.setChecked(k == cur)

    def _apply_aspect_ratio(self, ratio_key: str) -> None:
        w, h = self._orig_sizes.get(self._active_idx, (1, 1))
        ar = self._aspect_value_for_key(ratio_key, w, h)
        self._per_photo_ratios[self._active_idx] = ratio_key
        self._sync_ratio_buttons()
        self.crop_canvas.set_aspect_lock(ar)
        if ar is not None:
            cx, cy, cw, ch = self._per_photo_crops.get(self._active_idx, (0.0, 0.0, 1.0, 1.0))
            new_crop = fit_crop_to_aspect(w, h, ar, center_norm=(cx + cw * 0.5, cy + ch * 0.5))
            self._per_photo_crops[self._active_idx] = new_crop
            self.crop_canvas.set_crop_norm(new_crop, emit=False)
        self._schedule_preview_refresh()

    def _reset_current_crop(self) -> None:
        self._per_photo_ratios[self._active_idx] = "free"
        self._per_photo_crops[self._active_idx] = (0.0, 0.0, 1.0, 1.0)
        self._sync_ratio_buttons()
        self.crop_canvas.set_aspect_lock(None)
        self.crop_canvas.set_crop_norm((0.0, 0.0, 1.0, 1.0), emit=False)
        self._schedule_preview_refresh()

    def _auto_frame_bird(self) -> None:
        ph = self._photos[self._active_idx]
        key = norm_photo_key(ph.file_path)
        w, h = self._orig_sizes.get(self._active_idx, (1, 1))
        cur_ratio = self._per_photo_ratios.get(self._active_idx, "free")
        ar = self._aspect_value_for_key(cur_ratio, w, h)
        box_entry = self._bird_boxes.get(key)
        bbox = box_entry[0] if box_entry is not None else None
        if bbox is None:
            # Subtle graceful center crop fallback if no bird detection cached yet
            bbox = (0.28, 0.25, 0.72, 0.75)
        new_crop = compute_smart_bird_crop_norm(w, h, bbox, target_aspect=ar)
        self._per_photo_crops[self._active_idx] = new_crop
        self.crop_canvas.set_crop_norm(new_crop, emit=False)
        self._schedule_preview_refresh()

    def _select_photo(self, idx: int) -> None:
        if not (0 <= idx < len(self._photos)):
            return
        self._active_idx = idx
        for i, btn in enumerate(self.photo_strip_buttons):
            btn.setChecked(i == idx)
        self._sync_ratio_buttons()
        self._refresh_crop_canvas_for_active()
        self._recompute_active_preview()

    def _refresh_crop_canvas_for_active(self) -> None:
        work = self._source_pils.get(self._active_idx)
        orig_sz = self._orig_sizes.get(self._active_idx, (1, 1))
        crop = self._per_photo_crops.get(self._active_idx, (0.0, 0.0, 1.0, 1.0))
        ratio_key = self._per_photo_ratios.get(self._active_idx, "free")
        ar = self._aspect_value_for_key(ratio_key, orig_sz[0], orig_sz[1])
        self.crop_canvas.set_aspect_lock(ar)
        if work is not None:
            # Show live tone preview right on the crop canvas too!
            tone_opts = self._current_options_for(self._active_idx)
            tone_opts = replace(tone_opts, crop_norm=(0.0, 0.0, 1.0, 1.0), signature_text="")
            preview_full = process_stealth_image(work, tone_opts, preview_max_edge=960)
            self.crop_canvas.set_image(_pil_rgb_to_qpixmap(preview_full), orig_sz, crop)

    def _on_manual_crop_changed(self, crop_norm: tuple) -> None:
        self._per_photo_crops[self._active_idx] = clamp_crop_norm(crop_norm)
        self._schedule_preview_refresh()

    def _on_option_changed(self) -> None:
        self._sync_options_from_widgets()
        self._refresh_crop_canvas_for_active()
        self._refresh_all_pending = True
        self._schedule_preview_refresh()

    def _sync_options_from_widgets(self) -> None:
        self._options.strip_gps = self.chk_strip_gps.isChecked()
        self._options.strip_serial = self.chk_strip_serial.isChecked()
        self._options.keep_safe_exif = self.chk_keep_exif.isChecked()
        self._options.convert_srgb = self.chk_srgb.isChecked()
        self._options.sharpen_amount = self.sl_sharpen.value()
        self._options.brightness = self.sl_bright.value()
        self._options.contrast = self.sl_contrast.value()
        self._options.saturation = self.sl_sat.value()
        self._options.max_long_edge = int(self.combo_edge.currentData() or 0)
        self._options.jpeg_quality = self.sl_quality.value()
        self._options.signature_text = self.edit_signature.text().strip()
        self._options.signature_opacity = self.sl_sig_opacity.value()
        self._options.signature_corner = str(self.combo_sig_corner.currentData() or "bottom_right")

    def _current_options_for(self, idx: int) -> StealthShareOptions:
        self._sync_options_from_widgets()
        return replace(
            self._options,
            crop_norm=self._per_photo_crops.get(idx, (0.0, 0.0, 1.0, 1.0)),
        )

    def _schedule_preview_refresh(self) -> None:
        self._preview_debounce.start()

    def _on_preview_debounce_timeout(self) -> None:
        if self._refresh_all_pending and len(self._photos) > 1:
            self._refresh_all_pending = False
            self._recompute_all_previews()
            return
        self._refresh_all_pending = False
        self._recompute_active_preview()

    def _recompute_all_previews(self) -> None:
        for idx in range(len(self._photos)):
            work = self._source_pils.get(idx)
            if work is None:
                continue
            opts = self._current_options_for(idx)
            proc = process_stealth_image(work, opts, preview_max_edge=640)
            self._preview_pixmaps[idx] = _pil_rgb_to_qpixmap(proc)
        self._update_telemetry()
        self._sync_social_preview()

    def _recompute_active_preview(self) -> None:
        idx = self._active_idx
        work = self._source_pils.get(idx)
        if work is not None:
            opts = self._current_options_for(idx)
            proc = process_stealth_image(work, opts, preview_max_edge=640)
            self._preview_pixmaps[idx] = _pil_rgb_to_qpixmap(proc)
        self._update_telemetry()
        self._sync_social_preview()

    def _update_telemetry(self) -> None:
        idx = self._active_idx
        ow, oh = self._orig_sizes.get(idx, (1, 1))
        cx, cy, cw, ch = self._per_photo_crops.get(idx, (0.0, 0.0, 1.0, 1.0))
        crop_w = max(2, int(round(cw * ow)))
        crop_h = max(2, int(round(ch * oh)))
        mp = (crop_w * crop_h) / 1_000_000.0

        cap = self._options.max_long_edge
        out_w, out_h = crop_w, crop_h
        if cap > 0 and max(crop_w, crop_h) > cap:
            sc = cap / float(max(crop_w, crop_h))
            out_w = max(2, int(round(crop_w * sc)))
            out_h = max(2, int(round(crop_h * sc)))

        # Fast visual estimate of JPEG byte size (bpp ~ 0.16..0.42 depending on quality)
        bpp = 0.14 + max(0.0, (self._options.jpeg_quality - 75) / 23.0) * 0.28
        est_mb = min(self._options.max_file_mb, max(0.15, (out_w * out_h * bpp) / (1024.0 * 1024.0)))
        gps_txt = "🔒 GPS 已脱敏" if self._options.strip_gps else "⚠ 未清除 GPS"
        self.lbl_crop_telemetry.setText(
            f"裁切有效像素：{crop_w} × {crop_h} ({mp:.1f} MP)  →  导出规格：{out_w} × {out_h} · 约 {est_mb:.1f} MB  ·  {gps_txt}"
        )

    def _switch_social_preview(self, platform: str) -> None:
        self.btn_prev_xhs.setChecked(platform == "xiaohongshu")
        self.btn_prev_wc.setChecked(platform == "wechat_moments")
        self.xhs_sub_row.setVisible(platform == "xiaohongshu")
        self.social_preview.set_platform(platform)

    def _switch_xhs_submode(self, submode: str) -> None:
        self.btn_xhs_detail.setChecked(submode == "detail")
        self.btn_xhs_disc.setChecked(submode == "discovery")
        self.social_preview.set_xhs_submode(submode)

    def _sync_social_preview(self) -> None:
        self.social_preview.set_preview_data(
            pixmaps=self._preview_pixmaps,
            active_index=self._active_idx,
            title=self.edit_preview_title.text().strip() or "观鸟实拍记录",
            caption=self._active_caption_text(),
            gps_stripped=self._options.strip_gps,
        )

    def _copy_current_to_clipboard(self) -> None:
        ph = self._photos[self._active_idx]
        try:
            src = load_source_pil_for_share(ph.file_path)
            opts = self._current_options_for(self._active_idx)
            processed = process_stealth_image(src, opts)
            pm = _pil_rgb_to_qpixmap(processed)
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setPixmap(pm)
            self.lbl_export_summary.setText(
                f"✓ 已复制「{ph.file_name}」（{processed.width}×{processed.height} 无 GPS 纯净像素）到剪贴板，可直接 Ctrl+V 粘贴发布！"
            )
        except Exception as exc:
            QMessageBox.warning(self, "复制失败", f"处理图像时出错：{exc}")

    def _export_all_photos(self) -> None:
        out_dir = QFileDialog.getExistingDirectory(self, "选择社媒分享导出目录")
        if not out_dir:
            return
        self.export_to_directory(Path(out_dir), interactive=True)

    def export_to_directory(self, dest_dir: Path, *, interactive: bool = False) -> list[Path]:
        """Export all photos in the studio with per-photo crops & sanitized EXIF into *dest_dir*."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        preset_tag = self._options.preset_key
        exported: list[Path] = []
        total_bytes = 0
        errors: list[str] = []

        for idx, ph in enumerate(self._photos):
            opts = self._current_options_for(idx)
            stem = Path(ph.file_path).stem
            sp = ph.all_species_cn[0].strip() if ph.all_species_cn else ""
            safe_sp = "".join(c for c in sp if c not in r'\/:*?"<>|') if sp and sp != "未知鸟种" else ""
            base_name = f"{idx + 1:02d}_{safe_sp}_{stem}_{preset_tag}" if safe_sp else f"{idx + 1:02d}_{stem}_{preset_tag}"
            dst = dest_dir / f"{base_name}.jpg"
            counter = 1
            while dst.exists():
                dst = dest_dir / f"{base_name}_{counter}.jpg"
                counter += 1
            try:
                out_p, _sz, nbytes, _q = export_stealth_share_photo(ph.file_path, dst, opts)
                exported.append(out_p)
                total_bytes += nbytes
            except Exception as exc:
                errors.append(f"{ph.file_name}: {exc}")

        self._exported_paths = exported
        mb = total_bytes / (1024.0 * 1024.0)
        self.lbl_export_summary.setText(f"✓ 已导出 {len(exported)} 张无 GPS 分享图（共 {mb:.1f} MB）至 {dest_dir}")

        if interactive:
            if errors:
                QMessageBox.warning(
                    self,
                    "部分导出失败",
                    f"成功导出 {len(exported)} 张，失败 {len(errors)} 张：\n" + "\n".join(errors[:5]),
                )
            else:
                ans = QMessageBox.information(
                    self,
                    "社媒分享导出完成",
                    f"已导出 {len(exported)} 张防压糊且清除 GPS 的成片（总计 {mb:.1f} MB）。\n\n"
                    f"输出目录：{dest_dir}\n是否立即打开导出文件夹？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest_dir)))
        return exported
