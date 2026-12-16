"""Interactive Field Guide cover crop dialog with draggable/resizable selection and live card preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme

COVER_CARD_W = 210
COVER_CARD_H = 166
COVER_ASPECT = COVER_CARD_W / COVER_CARD_H


def _load_crop_source_qimage(photo_path: str | Path, max_edge: int = 1600) -> QImage:
    """Load an EXIF-oriented QImage suitable for interactive cropping (supports standard images & RAW)."""
    src = Path(photo_path)
    if not src.exists():
        return QImage()

    reader = QImageReader(str(src))
    reader.setAutoTransform(True)
    raw_sz = reader.size()
    if raw_sz.isValid() and raw_sz.width() > 0 and raw_sz.height() > 0:
        if max(raw_sz.width(), raw_sz.height()) > max_edge:
            scaled = raw_sz.scaled(max_edge, max_edge, Qt.AspectRatioMode.KeepAspectRatio)
            if scaled.width() > 0 and scaled.height() > 0:
                reader.setScaledSize(scaled)
    qimg = reader.read()
    if not qimg.isNull():
        return qimg

    try:
        from bird_gallery.image_io import load_preview_image

        pil_img = load_preview_image(src, max_edge=max_edge)
        rgb = pil_img.convert("RGB")
        raw_bytes = rgb.tobytes("raw", "RGB")
        return QImage(
            raw_bytes,
            rgb.width,
            rgb.height,
            rgb.width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
    except Exception:
        return QImage()


def _render_live_card_preview(
    source_qimg: QImage,
    crop_norm: tuple[float, float, float, float] | None,
    *,
    species_cn: str = "",
    scientific_name: str = "",
    family_cn: str = "",
    width: int = COVER_CARD_W,
    height: int = COVER_CARD_H,
) -> QPixmap:
    """Render an in-memory 60fps Field Guide card preview directly from *source_qimg* without disk I/O."""
    tok = get_active_theme()
    canvas = QPixmap(width, height)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    rect = QRectF(1.0, 1.0, width - 2.0, height - 2.0)
    radius = 11.0 if tok.is_nordic else 9.0
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)

    bg_grad = QLinearGradient(0, 0, width, height)
    if tok.is_dark:
        bg_grad.setColorAt(0.0, QColor("#203129" if tok.is_nordic else "#102422"))
        bg_grad.setColorAt(1.0, QColor("#1D2621" if tok.is_nordic else "#111A28"))
    else:
        bg_grad.setColorAt(0.0, QColor(tok.primary_container))
        bg_grad.setColorAt(1.0, QColor(tok.secondary_container))
    painter.fillPath(clip, bg_grad)

    if not source_qimg.isNull():
        iw, ih = source_qimg.width(), source_qimg.height()
        if crop_norm is not None:
            cx, cy, cw, ch = crop_norm
            px = max(0, min(iw - 1, int(round(cx * iw))))
            py = max(0, min(ih - 1, int(round(cy * ih))))
            pw = max(1, min(iw - px, int(round(cw * iw))))
            ph = max(1, min(ih - py, int(round(ch * ih))))
            sub = source_qimg.copy(px, py, pw, ph)
        else:
            sub = source_qimg

        pix = QPixmap.fromImage(sub).scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = max(0, (pix.width() - width) // 2)
        sy = max(0, (pix.height() - height) // 2)
        painter.save()
        painter.setClipPath(clip)
        painter.drawPixmap(0, 0, pix, sx, sy, width, height)
        top_scrim = QLinearGradient(0, 0, 0, 40)
        top_scrim.setColorAt(0.0, QColor(8, 12, 18, 130))
        top_scrim.setColorAt(1.0, QColor(8, 12, 18, 0))
        painter.fillRect(QRectF(0, 0, width, 40), top_scrim)
        if species_cn:
            bot_h = min(float(height) * 0.56, 78.0)
            bot_scrim = QLinearGradient(0, height - bot_h, 0, height)
            bot_scrim.setColorAt(0.0, QColor(8, 12, 18, 0))
            bot_scrim.setColorAt(0.55, QColor(8, 12, 18, 175))
            bot_scrim.setColorAt(1.0, QColor(8, 12, 18, 232))
            painter.fillRect(QRectF(0, height - bot_h, width, bot_h), bot_scrim)
        painter.restore()

    if species_cn:
        from PySide6.QtGui import QFont, QFontMetrics
        from PySide6.QtWidgets import QApplication

        app_inst = QApplication.instance()
        ui_font_family = (
            app_inst.font().family() if app_inst is not None and app_inst.font().family() else "Microsoft YaHei UI"
        )
        pad_x = 11
        avail_w = max(40, width - pad_x * 2)
        f_cn = QFont(ui_font_family, 11)
        f_cn.setBold(True)
        fm_cn = QFontMetrics(f_cn)
        cn_txt = fm_cn.elidedText(species_cn, Qt.TextElideMode.ElideRight, avail_w)

        sub_raw = scientific_name
        f_sub = QFont(ui_font_family, 8)
        f_sub.setItalic(bool(scientific_name))
        fm_sub = QFontMetrics(f_sub)
        sub_txt = fm_sub.elidedText(sub_raw, Qt.TextElideMode.ElideRight, avail_w) if sub_raw else ""

        painter.setFont(f_cn)
        painter.setPen(QColor("#F8FAFC"))
        cn_y = height - (32 if sub_txt else 20)
        painter.drawText(QRect(pad_x, cn_y - 16, avail_w, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, cn_txt)

        if sub_txt:
            painter.setFont(f_sub)
            painter.setPen(QColor(226, 232, 240, 215))
            painter.drawText(QRect(pad_x, height - 22, avail_w, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_txt)

    border_col = QColor(tok.primary_border) if tok.is_dark else QColor(15, 23, 42, 42)
    painter.setPen(QPen(border_col, 1.1))
    painter.drawPath(clip)
    painter.end()
    return canvas


class _CoverCropCanvas(QWidget):
    """Interactive image crop canvas with 8 resize handles, drag-to-move, drag-to-draw, and aspect-ratio lock."""

    crop_changed = Signal(object)  # tuple[float, float, float, float] | None
    double_clicked_accept = Signal()

    _HANDLE_R = 9.0
    _MIN_NORM = 0.04

    def __init__(
        self,
        source_qimg: QImage,
        *,
        initial_crop: tuple[float, float, float, float] | None = None,
        lock_aspect: bool = True,
        target_aspect: float = COVER_ASPECT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._qimg = source_qimg
        self._pixmap = QPixmap.fromImage(source_qimg) if not source_qimg.isNull() else QPixmap()
        self._lock_aspect = bool(lock_aspect)
        self._target_aspect = float(target_aspect)
        self._crop: tuple[float, float, float, float] = self._build_initial_crop(initial_crop)

        self._drag_mode: str = ""  # "", "move", "new", "tl", "tr", "bl", "br", "l", "r", "t", "b"
        self._drag_origin_norm = QPointF(0.0, 0.0)
        self._drag_start_crop = self._crop

        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)

    def _img_aspect(self) -> float:
        if self._qimg.isNull() or self._qimg.height() <= 0:
            return 1.5
        return float(self._qimg.width()) / float(self._qimg.height())

    def _norm_aspect(self) -> float:
        """Ratio (cw / ch) in normalized [0..1] image coordinates needed to achieve *self._target_aspect* in pixels."""
        return self._target_aspect / max(0.05, self._img_aspect())

    def _build_initial_crop(
        self, initial_crop: tuple[float, float, float, float] | None
    ) -> tuple[float, float, float, float]:
        if initial_crop is not None and len(initial_crop) == 4:
            cx, cy, cw, ch = (float(initial_crop[0]), float(initial_crop[1]), float(initial_crop[2]), float(initial_crop[3]))
            cx = max(0.0, min(1.0 - self._MIN_NORM, cx))
            cy = max(0.0, min(1.0 - self._MIN_NORM, cy))
            cw = max(self._MIN_NORM, min(1.0 - cx, cw))
            ch = max(self._MIN_NORM, min(1.0 - cy, ch))
            return (cx, cy, cw, ch)
        return self._centered_aspect_crop(fill=0.88)

    def _centered_aspect_crop(self, fill: float = 0.88) -> tuple[float, float, float, float]:
        na = self._norm_aspect()
        if na >= 1.0:
            cw = fill
            ch = cw / na
        else:
            ch = fill
            cw = ch * na
        cw = min(1.0, max(self._MIN_NORM, cw))
        ch = min(1.0, max(self._MIN_NORM, ch))
        return ((1.0 - cw) * 0.5, (1.0 - ch) * 0.5, cw, ch)

    def crop_norm(self) -> tuple[float, float, float, float]:
        return self._crop

    def is_full_frame(self) -> bool:
        cx, cy, cw, ch = self._crop
        return cx <= 0.002 and cy <= 0.002 and cw >= 0.996 and ch >= 0.996

    def set_crop_norm(self, crop: tuple[float, float, float, float]) -> None:
        cx, cy, cw, ch = crop
        cx = max(0.0, min(1.0 - self._MIN_NORM, float(cx)))
        cy = max(0.0, min(1.0 - self._MIN_NORM, float(cy)))
        cw = max(self._MIN_NORM, min(1.0 - cx, float(cw)))
        ch = max(self._MIN_NORM, min(1.0 - cy, float(ch)))
        self._crop = (cx, cy, cw, ch)
        self.update()
        self.crop_changed.emit(None if self.is_full_frame() else self._crop)

    def set_lock_aspect(self, locked: bool) -> None:
        self._lock_aspect = bool(locked)
        if self._lock_aspect:
            cx, cy, cw, ch = self._crop
            center_x = cx + cw * 0.5
            center_y = cy + ch * 0.5
            na = self._norm_aspect()
            if cw / max(ch, 1e-6) > na:
                cw = ch * na
            else:
                ch = cw / na
            if cw > 1.0:
                cw = 1.0
                ch = cw / na
            if ch > 1.0:
                ch = 1.0
                cw = ch * na
            nx = max(0.0, min(1.0 - cw, center_x - cw * 0.5))
            ny = max(0.0, min(1.0 - ch, center_y - ch * 0.5))
            self.set_crop_norm((nx, ny, cw, ch))

    def reset_full_frame(self) -> None:
        if self._lock_aspect:
            self.set_crop_norm(self._centered_aspect_crop(fill=1.0))
        else:
            self.set_crop_norm((0.0, 0.0, 1.0, 1.0))

    def _image_display_rect(self) -> QRectF:
        pad = 12.0
        avail = QRectF(pad, pad, max(10.0, self.width() - pad * 2), max(10.0, self.height() - pad * 2))
        if self._pixmap.isNull() or self._pixmap.height() <= 0:
            return avail
        img_r = self._pixmap.width() / float(self._pixmap.height())
        avail_r = avail.width() / float(avail.height())
        if img_r >= avail_r:
            w = avail.width()
            h = w / img_r
        else:
            h = avail.height()
            w = h * img_r
        return QRectF(avail.center().x() - w * 0.5, avail.center().y() - h * 0.5, w, h)

    def _crop_widget_rect(self, img_rect: QRectF | None = None) -> QRectF:
        ir = img_rect if img_rect is not None else self._image_display_rect()
        cx, cy, cw, ch = self._crop
        return QRectF(
            ir.left() + cx * ir.width(),
            ir.top() + cy * ir.height(),
            cw * ir.width(),
            ch * ir.height(),
        )

    def _widget_to_norm(self, pos: QPointF, img_rect: QRectF) -> QPointF:
        nx = (pos.x() - img_rect.left()) / max(1.0, img_rect.width())
        ny = (pos.y() - img_rect.top()) / max(1.0, img_rect.height())
        return QPointF(max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny)))

    def _hit_test(self, pos: QPointF) -> str:
        ir = self._image_display_rect()
        cr = self._crop_widget_rect(ir)
        r = self._HANDLE_R
        corners = [
            ("tl", cr.topLeft()),
            ("tr", cr.topRight()),
            ("bl", cr.bottomLeft()),
            ("br", cr.bottomRight()),
        ]
        for code, pt in corners:
            if abs(pos.x() - pt.x()) <= r and abs(pos.y() - pt.y()) <= r:
                return code
        edges = [
            ("t", QPointF(cr.center().x(), cr.top())),
            ("b", QPointF(cr.center().x(), cr.bottom())),
            ("l", QPointF(cr.left(), cr.center().y())),
            ("r", QPointF(cr.right(), cr.center().y())),
        ]
        for code, pt in edges:
            if abs(pos.x() - pt.x()) <= r and abs(pos.y() - pt.y()) <= r:
                return code
        if cr.contains(pos):
            return "move"
        if ir.contains(pos):
            return "new"
        return ""

    def _cursor_for_mode(self, mode: str) -> Qt.CursorShape:
        if mode in ("tl", "br"):
            return Qt.CursorShape.SizeFDiagCursor
        if mode in ("tr", "bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if mode in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        if mode in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        if mode == "move":
            return Qt.CursorShape.OpenHandCursor
        if mode == "new":
            return Qt.CursorShape.CrossCursor
        return Qt.CursorShape.ArrowCursor

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        ir = self._image_display_rect()
        mode = self._hit_test(pos)
        if not mode:
            return
        self._drag_mode = mode
        self._drag_origin_norm = self._widget_to_norm(pos, ir)
        self._drag_start_crop = self._crop
        if mode == "move":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._crop_widget_rect().contains(event.position()):
            self.double_clicked_accept.emit()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        ir = self._image_display_rect()
        if not self._drag_mode:
            self.setCursor(self._cursor_for_mode(self._hit_test(pos)))
            return

        cur = self._widget_to_norm(pos, ir)
        sx, sy, sw, sh = self._drag_start_crop
        x1, y1, x2, y2 = sx, sy, sx + sw, sy + sh
        dx = cur.x() - self._drag_origin_norm.x()
        dy = cur.y() - self._drag_origin_norm.y()
        m = self._MIN_NORM
        na = self._norm_aspect()

        if self._drag_mode == "move":
            nx = max(0.0, min(1.0 - sw, sx + dx))
            ny = max(0.0, min(1.0 - sh, sy + dy))
            self.set_crop_norm((nx, ny, sw, sh))
            return

        if self._drag_mode == "new":
            ox, oy = self._drag_origin_norm.x(), self._drag_origin_norm.y()
            nx1, ny1 = min(ox, cur.x()), min(oy, cur.y())
            nw = max(m, abs(cur.x() - ox))
            nh = max(m, abs(cur.y() - oy))
            if self._lock_aspect:
                nh = nw / na
                if cur.y() < oy:
                    ny1 = max(0.0, oy - nh)
                    nh = oy - ny1
                    nw = nh * na
                    if cur.x() < ox:
                        nx1 = max(0.0, ox - nw)
                else:
                    if oy + nh > 1.0:
                        nh = 1.0 - oy
                        nw = nh * na
                    if cur.x() < ox:
                        nx1 = max(0.0, ox - nw)
                        nw = ox - nx1
                        nh = nw / na
            nw = max(m, min(1.0 - nx1, nw))
            nh = max(m, min(1.0 - ny1, nh))
            self.set_crop_norm((nx1, ny1, nw, nh))
            return

        # Resize edges or corners
        mode = self._drag_mode
        if not self._lock_aspect:
            if "l" in mode:
                x1 = max(0.0, min(x2 - m, sx + dx))
            if "r" in mode:
                x2 = min(1.0, max(x1 + m, sx + sw + dx))
            if "t" in mode:
                y1 = max(0.0, min(y2 - m, sy + dy))
            if "b" in mode:
                y2 = min(1.0, max(y1 + m, sy + sh + dy))
            self.set_crop_norm((x1, y1, x2 - x1, y2 - y1))
            return

        # Aspect-locked resize keeping opposite anchor fixed
        if mode in ("l", "r"):
            cy_mid = (y1 + y2) * 0.5
            if mode == "r":
                nw = max(m, min(1.0 - x1, sw + dx))
                nh = nw / na
                if nh > 1.0:
                    nh = 1.0
                    nw = nh * na
                ny1 = max(0.0, min(1.0 - nh, cy_mid - nh * 0.5))
                self.set_crop_norm((x1, ny1, nw, nh))
            else:
                nw = max(m, min(x2, sw - dx))
                nh = nw / na
                if nh > 1.0:
                    nh = 1.0
                    nw = nh * na
                nx1 = x2 - nw
                ny1 = max(0.0, min(1.0 - nh, cy_mid - nh * 0.5))
                self.set_crop_norm((nx1, ny1, nw, nh))
            return

        if mode in ("t", "b"):
            cx_mid = (x1 + x2) * 0.5
            if mode == "b":
                nh = max(m, min(1.0 - y1, sh + dy))
                nw = nh * na
                if nw > 1.0:
                    nw = 1.0
                    nh = nw / na
                nx1 = max(0.0, min(1.0 - nw, cx_mid - nw * 0.5))
                self.set_crop_norm((nx1, y1, nw, nh))
            else:
                nh = max(m, min(y2, sh - dy))
                nw = nh * na
                if nw > 1.0:
                    nw = 1.0
                    nh = nw / na
                ny1 = y2 - nh
                nx1 = max(0.0, min(1.0 - nw, cx_mid - nw * 0.5))
                self.set_crop_norm((nx1, ny1, nw, nh))
            return

        # Corner aspect-locked resize
        anchor_x = x2 if "l" in mode else x1
        anchor_y = y2 if "t" in mode else y1
        max_w = anchor_x if "l" in mode else (1.0 - anchor_x)
        max_h = anchor_y if "t" in mode else (1.0 - anchor_y)
        raw_w = max(m, min(max_w, abs(cur.x() - anchor_x)))
        raw_h = max(m, min(max_h, abs(cur.y() - anchor_y)))
        # Choose tighter dimension so box stays strictly inside bounds
        if raw_w / na <= max_h and raw_w >= raw_h * na:
            nw = raw_w
            nh = nw / na
        else:
            nh = min(raw_h, max_h)
            nw = nh * na
            if nw > max_w:
                nw = max_w
                nh = nw / na
        nw = max(m, min(max_w, nw))
        nh = max(m, min(max_h, nh))
        nx1 = (anchor_x - nw) if "l" in mode else anchor_x
        ny1 = (anchor_y - nh) if "t" in mode else anchor_y
        self.set_crop_norm((nx1, ny1, nw, nh))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode:
            self._drag_mode = ""
            self.setCursor(self._cursor_for_mode(self._hit_test(event.position())))
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        tok = get_active_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        painter.fillRect(self.rect(), QColor("#11161C" if tok.is_dark else "#E8ECEF"))
        ir = self._image_display_rect()

        if self._pixmap.isNull():
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "无法读取照片预览")
            painter.end()
            return

        painter.drawPixmap(ir, self._pixmap, QRectF(0, 0, self._pixmap.width(), self._pixmap.height()))

        cr = self._crop_widget_rect(ir)
        # Dark translucent overlay strictly outside the crop box
        outer = QPainterPath()
        outer.addRect(ir)
        inner = QPainterPath()
        inner.addRect(cr)
        painter.fillPath(outer.subtracted(inner), QColor(0, 0, 0, 145))

        # Subtle rule-of-thirds lines inside crop box
        grid_pen = QPen(QColor(255, 255, 255, 90), 1.0, Qt.PenStyle.DashLine)
        painter.setPen(grid_pen)
        for frac in (1.0 / 3.0, 2.0 / 3.0):
            gx = cr.left() + cr.width() * frac
            gy = cr.top() + cr.height() * frac
            painter.drawLine(QPointF(gx, cr.top()), QPointF(gx, cr.bottom()))
            painter.drawLine(QPointF(cr.left(), gy), QPointF(cr.right(), gy))

        # Crisp border & corner brackets
        accent = QColor(tok.primary)
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.6))
        painter.drawRect(cr)

        bracket = min(14.0, cr.width() * 0.25, cr.height() * 0.25)
        painter.setPen(QPen(accent, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        # Top-left
        painter.drawLine(cr.topLeft(), QPointF(cr.left() + bracket, cr.top()))
        painter.drawLine(cr.topLeft(), QPointF(cr.left(), cr.top() + bracket))
        # Top-right
        painter.drawLine(cr.topRight(), QPointF(cr.right() - bracket, cr.top()))
        painter.drawLine(cr.topRight(), QPointF(cr.right(), cr.top() + bracket))
        # Bottom-left
        painter.drawLine(cr.bottomLeft(), QPointF(cr.left() + bracket, cr.bottom()))
        painter.drawLine(cr.bottomLeft(), QPointF(cr.left(), cr.bottom() - bracket))
        # Bottom-right
        painter.drawLine(cr.bottomRight(), QPointF(cr.right() - bracket, cr.bottom()))
        painter.drawLine(cr.bottomRight(), QPointF(cr.right(), cr.bottom() - bracket))

        # Edge midpoint pill handles
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 220))
        for pt in (
            QPointF(cr.center().x(), cr.top()),
            QPointF(cr.center().x(), cr.bottom()),
            QPointF(cr.left(), cr.center().y()),
            QPointF(cr.right(), cr.center().y()),
        ):
            painter.drawEllipse(pt, 3.5, 3.5)

        painter.end()


class CoverCropDialog(QDialog):
    """Modal dialog allowing the user to drag/resize a crop region when setting a species Field Guide cover."""

    def __init__(
        self,
        parent: QWidget | None,
        photo_path: str | Path,
        species_cn: str,
        *,
        scientific_name: str = "",
        family_cn: str = "",
        initial_crop: tuple[float, float, float, float] | None = None,
    ) -> None:
        super().__init__(parent)
        self._photo_path = Path(photo_path)
        self._species_cn = species_cn
        self._scientific_name = scientific_name
        self._family_cn = family_cn
        self._source_qimg = _load_crop_source_qimage(self._photo_path)
        self._result_crop: tuple[float, float, float, float] | None = initial_crop

        self.setWindowTitle(f"裁切图鉴封面 · {species_cn}")
        self.resize(900, 580)
        self.setMinimumSize(740, 480)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel(f"拖动选区或四角手柄，为「{species_cn}」裁切最佳图鉴封面区域")
        hdr.setObjectName("CardTitle")
        root.addWidget(hdr)

        body = QHBoxLayout()
        body.setSpacing(14)

        # Left: interactive crop canvas + controls
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        self.canvas = _CoverCropCanvas(
            self._source_qimg,
            initial_crop=initial_crop,
            lock_aspect=True,
            parent=self,
        )
        self.canvas.crop_changed.connect(self._on_crop_changed)
        self.canvas.double_clicked_accept.connect(self._on_accept_cropped)
        left_col.addWidget(self.canvas, 1)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(10)
        self.chk_lock_aspect = QCheckBox("锁定图鉴封面比例 (210:166)")
        self.chk_lock_aspect.setChecked(True)
        self.chk_lock_aspect.toggled.connect(self.canvas.set_lock_aspect)
        ctrl_row.addWidget(self.chk_lock_aspect)

        self.btn_reset_crop = QPushButton("↺ 重置选区")
        self.btn_reset_crop.setObjectName("SubtleActionBtn")
        self.btn_reset_crop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_crop.clicked.connect(self.canvas.reset_full_frame)
        ctrl_row.addWidget(self.btn_reset_crop)

        ctrl_row.addStretch(1)
        self.lbl_crop_info = QLabel("")
        self.lbl_crop_info.setObjectName("MutedHintLabel")
        ctrl_row.addWidget(self.lbl_crop_info)
        left_col.addLayout(ctrl_row)

        body.addLayout(left_col, 1)

        # Right: live Field Guide card preview plaque
        preview_card = QFrame()
        preview_card.setObjectName("InspectorCard")
        preview_card.setFixedWidth(246)
        pv_lay = QVBoxLayout(preview_card)
        pv_lay.setContentsMargins(16, 14, 16, 14)
        pv_lay.setSpacing(10)

        lbl_pv_title = QLabel("图鉴卡片实时效果")
        lbl_pv_title.setObjectName("CardSectionTitle")
        pv_lay.addWidget(lbl_pv_title)

        self.lbl_live_preview = QLabel()
        self.lbl_live_preview.setFixedSize(COVER_CARD_W, COVER_CARD_H)
        self.lbl_live_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pv_lay.addWidget(self.lbl_live_preview, 0, Qt.AlignmentFlag.AlignHCenter)

        lbl_tip = QLabel(
            "• 拖动框内可移动选区\n"
            "• 拖动四角/边中点可缩放\n"
            "• 在框外拖拽可重新画框\n"
            "• 仅作用于图鉴封面显示，不修改原图"
        )
        lbl_tip.setObjectName("MutedHintLabel")
        lbl_tip.setWordWrap(True)
        pv_lay.addWidget(lbl_tip)
        pv_lay.addStretch(1)

        body.addWidget(preview_card, 0)
        root.addLayout(body, 1)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_use_full = QPushButton("使用整张原图（不裁切）")
        self.btn_use_full.setObjectName("SubtleActionBtn")
        self.btn_use_full.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_use_full.clicked.connect(self._on_use_full_photo)
        btn_row.addWidget(self.btn_use_full)

        btn_row.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("SubtleActionBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        self.btn_confirm = QPushButton("✓ 确认设为封面")
        self.btn_confirm.setObjectName("PrimaryButton")
        self.btn_confirm.setMinimumWidth(128)
        self.btn_confirm.setMinimumHeight(32)
        self.btn_confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm.clicked.connect(self._on_accept_cropped)
        btn_row.addWidget(self.btn_confirm)

        root.addLayout(btn_row)

        self._on_crop_changed(None if self.canvas.is_full_frame() else self.canvas.crop_norm())

    def selected_crop(self) -> tuple[float, float, float, float] | None:
        return self._result_crop

    def _on_crop_changed(self, crop: tuple[float, float, float, float] | None) -> None:
        eff_crop = crop
        if eff_crop is None:
            self.lbl_crop_info.setText("选区：100% × 100%（整图）")
        else:
            _x, _y, cw, ch = eff_crop
            self.lbl_crop_info.setText(f"选区：{int(round(cw * 100))}% × {int(round(ch * 100))}%")
        pix = _render_live_card_preview(
            self._source_qimg,
            eff_crop,
            species_cn=self._species_cn,
            scientific_name=self._scientific_name,
            family_cn=self._family_cn,
        )
        self.lbl_live_preview.setPixmap(pix)

    def _on_use_full_photo(self) -> None:
        self._result_crop = None
        self.accept()

    def _on_accept_cropped(self) -> None:
        self._result_crop = None if self.canvas.is_full_frame() else self.canvas.crop_norm()
        self.accept()
