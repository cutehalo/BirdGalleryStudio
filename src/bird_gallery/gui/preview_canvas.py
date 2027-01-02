"""Lightroom-style Loupe single-image full-resolution HiDPI zoom/pan preview widget."""

from __future__ import annotations

import os
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QWheelEvent
from PySide6.QtWidgets import (
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.exposure_boost import (
    IDENTITY_EXPOSURE,
    ExposureBoostParams,
    apply_exposure_boost_qimage,
    estimate_dark_subject_boost_from_qimage,
)
from bird_gallery.focus_point import (
    FOCUS_SIZE_MULTIPLIERS,
    FOCUS_SIZE_SMALL,
    FOCUS_STYLE_AUTO,
    FOCUS_STYLE_CANON,
    FOCUS_STYLE_NIKON,
    FocusPointInfo,
    extract_focus_points,
    normalize_focus_point_size,
    normalize_focus_point_style,
    resolve_focus_brand_style,
)
from bird_gallery.gui.exposure_overlay import ExposureBoostOverlay
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.theme import get_active_theme
from bird_gallery.gui.workers import HighResPreviewWorker, WorkerTracker
from bird_gallery.image_io import is_raw_file
from bird_gallery.models import PhotoRecord


class _LoupeSideNavZone(QWidget):
    """Windows Photos-style transparent edge hit-zone that reveals a 10x20px arrow badge on hover."""

    clicked = Signal()

    _ZONE_WIDTH = 68
    _BADGE_W = 10.0
    _BADGE_H = 20.0

    def __init__(self, direction: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._direction = direction  # "prev" | "next"
        self._hovered = False
        self._pressed = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("上一张照片 (←)" if direction == "prev" else "下一张照片 (→)")

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        # Let scroll-wheel zoom pass straight through to the underlying canvas
        parent = self.parentWidget()
        if parent is not None:
            parent.wheelEvent(event)
            return
        super().wheelEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._hovered:
            return
        tok = get_active_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bx = 12.0 if self._direction == "prev" else float(self.width()) - 12.0 - self._BADGE_W
        by = (float(self.height()) - self._BADGE_H) / 2.0
        badge_rect = QRectF(bx, by, self._BADGE_W, self._BADGE_H)

        if tok.is_dark:
            bg = QColor(24, 30, 40, 225 if self._pressed else 190)
            border = QColor(255, 255, 255, 70 if self._pressed else 48)
            arrow_col = QColor("#FFFFFF")
        else:
            bg = QColor(255, 255, 255, 240 if self._pressed else 215)
            border = QColor(24, 37, 32, 68 if self._pressed else 48)
            arrow_col = QColor(tok.text_primary)

        path = QPainterPath()
        path.addRoundedRect(badge_rect, 4.5, 4.5)
        painter.fillPath(path, bg)
        painter.setPen(QPen(border, 1.0))
        painter.drawPath(path)

        # Crisp centered chevron inside the 10x20 badge
        cx = badge_rect.center().x()
        cy = badge_rect.center().y()
        pen = QPen(arrow_col, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if self._direction == "prev":
            painter.drawPolyline([QPointF(cx + 1.8, cy - 3.6), QPointF(cx - 1.8, cy), QPointF(cx + 1.8, cy + 3.6)])
        else:
            painter.drawPolyline([QPointF(cx - 1.8, cy - 3.6), QPointF(cx + 1.8, cy), QPointF(cx - 1.8, cy + 3.6)])


class _ImageGraphicsView(QGraphicsView):
    """HiDPI-aware Loupe canvas with area-averaged fit-to-window and true 1:1 physical pixel zoom."""

    zoom_changed = Signal(float)
    crop_region_changed = Signal(object)   # tuple[float, float, float, float] | None (normalized 0..1)
    crop_region_finished = Signal(object)  # tuple[float, float, float, float] emitted on mouse release
    prev_zone_clicked = Signal()
    next_zone_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item = QGraphicsPixmapItem()
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._pixmap_item)

        self._crop_rect_item = QGraphicsRectItem()
        self._crop_rect_item.setZValue(20.0)
        self._crop_rect_item.setVisible(False)
        self._scene.addItem(self._crop_rect_item)
        from bird_gallery.gui.motion_preview_18 import CameraReticleCropController

        self._crop_reticle_ctrl = CameraReticleCropController(self)
        self._refresh_crop_overlay_style()

        # Vector camera AF focus-point overlay (shadow outline + crisp emerald viewfinder bracket)
        self._focus_shadow_item = QGraphicsPathItem()
        self._focus_shadow_item.setZValue(14.5)
        self._focus_shadow_item.setVisible(False)
        shadow_pen = QPen(QColor(0, 0, 0, 175), 3.6)
        shadow_pen.setCosmetic(True)
        shadow_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self._focus_shadow_item.setPen(shadow_pen)
        self._scene.addItem(self._focus_shadow_item)

        self._focus_primary_item = QGraphicsPathItem()
        self._focus_primary_item.setZValue(15.0)
        self._focus_primary_item.setVisible(False)
        focus_pen = QPen(QColor("#22E86B"), 1.9)
        focus_pen.setCosmetic(True)
        focus_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self._focus_primary_item.setPen(focus_pen)
        self._scene.addItem(self._focus_primary_item)

        self._focus_secondary_item = QGraphicsPathItem()
        self._focus_secondary_item.setZValue(14.8)
        self._focus_secondary_item.setVisible(False)
        sec_pen = QPen(QColor(255, 255, 255, 200), 1.4)
        sec_pen.setCosmetic(True)
        self._focus_secondary_item.setPen(sec_pen)
        self._scene.addItem(self._focus_secondary_item)

        self._show_focus_points: bool = False
        self._focus_style: str = FOCUS_STYLE_AUTO
        self._focus_size: str = FOCUS_SIZE_SMALL
        self._focus_info: FocusPointInfo | None = None

        # Session-only Focus Evaluation vector overlays (bird mask contour + bbox + sharpest peak brackets)
        self._eval_mask_item = QGraphicsPathItem()
        self._eval_mask_item.setZValue(13.5)
        self._eval_mask_item.setVisible(False)
        self._scene.addItem(self._eval_mask_item)

        self._eval_bbox_item = QGraphicsPathItem()
        self._eval_bbox_item.setZValue(13.8)
        self._eval_bbox_item.setVisible(False)
        self._scene.addItem(self._eval_bbox_item)

        self._eval_peak_item = QGraphicsPathItem()
        self._eval_peak_item.setZValue(14.2)
        self._eval_peak_item.setVisible(False)
        self._scene.addItem(self._eval_peak_item)

        self._show_focus_eval_overlay: bool = True
        self._focus_eval_result = None

        # Floating top-left verdict HUD badge pinned to viewport (unobtrusive, hides cleanly when toggled off)
        self._eval_hud = QLabel(self)
        self._eval_hud.setVisible(False)
        self._eval_hud.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._eval_hud.setStyleSheet(
            "background-color: rgba(14, 20, 26, 215); color: #F1F5F9; "
            "border: 1px solid rgba(148, 163, 184, 110); border-radius: 8px; "
            "padding: 5px 11px; font-size: 12px; font-weight: 600;"
        )

        self._crop_mode = False
        self._crop_dragging = False
        self._crop_origin_norm: tuple[float, float] | None = None
        self._crop_box_norm: tuple[float, float, float, float] | None = None

        self.setBackgroundBrush(QBrush(QColor(get_active_theme().loupe_stage_bg)))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        self._fit_mode = True
        self._zoom_factor = 1.0  # Relative to true 1:1 physical pixels
        self._full_qimage: QImage | None = None
        self._fit_base_qimage: QImage | None = None
        self._placeholder_qimage: QImage | None = None
        self._full_pixmap: QPixmap | None = None
        self._full_pixmap_params: ExposureBoostParams | None = None
        self._using_fit_pixmap = False

        self._exposure_params: ExposureBoostParams = IDENTITY_EXPOSURE
        self._exposure_bypass: bool = False
        self._full_boost_timer = QTimer(self)
        self._full_boost_timer.setSingleShot(True)
        self._full_boost_timer.timeout.connect(self._on_full_boost_timer)
        self._exposure_overlay: ExposureBoostOverlay | None = None

        self._resize_sharpen_timer = QTimer(self)
        self._resize_sharpen_timer.setSingleShot(True)
        self._resize_sharpen_timer.timeout.connect(self._render_crisp_fit_pixmap)

        # Windows Photos-style transparent left/right hover navigation zones
        self.prev_nav_zone = _LoupeSideNavZone("prev", self)
        self.next_nav_zone = _LoupeSideNavZone("next", self)
        self.prev_nav_zone.clicked.connect(self.prev_zone_clicked.emit)
        self.next_nav_zone.clicked.connect(self.next_zone_clicked.emit)
        self._reposition_side_nav_zones()

    def _reposition_side_nav_zones(self) -> None:
        vp_rect = self.viewport().geometry()
        zw = min(_LoupeSideNavZone._ZONE_WIDTH, max(28, vp_rect.width() // 6))
        zh = max(40, vp_rect.height())
        self.prev_nav_zone.setGeometry(vp_rect.left(), vp_rect.top(), zw, zh)
        self.next_nav_zone.setGeometry(max(vp_rect.left(), vp_rect.right() - zw + 1), vp_rect.top(), zw, zh)
        self.prev_nav_zone.raise_()
        self.next_nav_zone.raise_()
        if hasattr(self, "_eval_hud") and self._eval_hud.isVisible():
            self._eval_hud.adjustSize()
            self._eval_hud.move(vp_rect.left() + 14, vp_rect.top() + 12)
            self._eval_hud.raise_()
        if self._exposure_overlay is not None and self._exposure_overlay.isVisible():
            self._exposure_overlay.adjustSize()
            ov_w = self._exposure_overlay.width()
            ox = max(vp_rect.left() + 12, vp_rect.right() - ov_w - 14)
            oy = vp_rect.top() + 12
            self._exposure_overlay.move(ox, oy)
            self._exposure_overlay.raise_()

    def attach_exposure_overlay(self, overlay: ExposureBoostOverlay) -> None:
        self._exposure_overlay = overlay
        self._reposition_side_nav_zones()

    def _effective_exposure(self) -> ExposureBoostParams:
        return IDENTITY_EXPOSURE if self._exposure_bypass else self._exposure_params

    def set_exposure_boost(self, params: ExposureBoostParams, *, immediate: bool = True) -> None:
        clamped = params.clamped()
        if clamped == self._exposure_params and immediate:
            if not self._exposure_bypass:
                self._refresh_exposure_display(immediate=True)
            return
        self._exposure_params = clamped
        self._refresh_exposure_display(immediate=immediate)

    def set_exposure_bypass(self, bypass: bool) -> None:
        b = bool(bypass)
        if b == self._exposure_bypass:
            return
        self._exposure_bypass = b
        self._refresh_exposure_display(immediate=True)

    def estimate_auto_exposure(self) -> ExposureBoostParams:
        src = self._full_qimage if (self._full_qimage is not None and not self._full_qimage.isNull()) else self._placeholder_qimage
        return estimate_dark_subject_boost_from_qimage(src, crop_box_norm=self._crop_box_norm)

    def _on_full_boost_timer(self) -> None:
        if self._fit_mode:
            self._render_crisp_fit_pixmap(reuse_base=True)
        else:
            self._ensure_full_pixmap_active()

    def _refresh_exposure_display(self, *, immediate: bool = True) -> None:
        if self._full_qimage is not None and not self._full_qimage.isNull():
            if self._fit_mode:
                self._full_boost_timer.stop()
                self._render_crisp_fit_pixmap(reuse_base=True)
            else:
                pix_count = self._full_qimage.width() * self._full_qimage.height()
                if immediate or pix_count <= 4_000_000:
                    self._full_boost_timer.stop()
                    self._ensure_full_pixmap_active()
                else:
                    self._full_boost_timer.start(25)
            return

        if self._placeholder_qimage is not None and not self._placeholder_qimage.isNull():
            boosted = apply_exposure_boost_qimage(self._placeholder_qimage, self._effective_exposure())
            self._pixmap_item.setPixmap(QPixmap.fromImage(boosted))

    def _dpr(self) -> float:
        return max(1.0, float(self.devicePixelRatioF() or 1.0))

    def _refresh_crop_overlay_style(self) -> None:
        tok = get_active_theme()
        accent = QColor(tok.selection_ring or tok.primary)
        pen = QPen(accent, 2.0)
        pen.setCosmetic(True)
        fill = QColor(accent)
        fill.setAlpha(38)
        self._crop_rect_item.setPen(pen)
        self._crop_rect_item.setBrush(QBrush(fill))

    def _image_scene_rect(self) -> QRectF:
        return self._pixmap_item.boundingRect()

    def _sync_crop_rect_overlay(self) -> None:
        from bird_gallery.gui.motion_preview_18 import is_effect_enabled

        bounds = self._image_scene_rect()
        if self._crop_box_norm is None or bounds.width() <= 0 or bounds.height() <= 0:
            self._crop_rect_item.setVisible(False)
            self._crop_reticle_ctrl.sync_visibility()
            return
        nx1, ny1, nx2, ny2 = self._crop_box_norm
        rx1 = bounds.left() + min(nx1, nx2) * bounds.width()
        ry1 = bounds.top() + min(ny1, ny2) * bounds.height()
        rx2 = bounds.left() + max(nx1, nx2) * bounds.width()
        ry2 = bounds.top() + max(ny1, ny2) * bounds.height()
        self._crop_rect_item.setRect(QRectF(rx1, ry1, max(1.0, rx2 - rx1), max(1.0, ry2 - ry1)))
        self._crop_rect_item.setVisible(not is_effect_enabled("14_ai_crop_reticle"))
        self._crop_reticle_ctrl.sync_visibility()

    def set_show_focus_points(self, enabled: bool) -> None:
        self._show_focus_points = bool(enabled)
        self._sync_focus_point_overlay()

    def set_focus_point_style(self, style: str) -> None:
        self._focus_style = normalize_focus_point_style(style)
        self._sync_focus_point_overlay()

    def set_focus_point_size(self, size: str) -> None:
        self._focus_size = normalize_focus_point_size(size)
        self._sync_focus_point_overlay()

    def set_focus_point_info(self, info: FocusPointInfo | None) -> None:
        self._focus_info = info
        self._sync_focus_point_overlay()

    def set_show_focus_eval_overlay(self, enabled: bool) -> None:
        self._show_focus_eval_overlay = bool(enabled)
        self._sync_focus_eval_overlay()

    def set_focus_eval_result(self, result) -> None:
        self._focus_eval_result = result
        self._sync_focus_eval_overlay()

    def _sync_focus_eval_overlay(self) -> None:
        bounds = self._image_scene_rect()
        res = self._focus_eval_result
        if (
            not self._show_focus_eval_overlay
            or res is None
            or bounds.width() <= 1.0
            or bounds.height() <= 1.0
        ):
            self._eval_mask_item.setVisible(False)
            self._eval_bbox_item.setVisible(False)
            self._eval_peak_item.setVisible(False)
            self._eval_hud.setVisible(False)
            return

        color_map = {
            "sharp": "#34D399",
            "marginal": "#FBBF24",
            "out_of_focus": "#F87171",
            "no_bird": "#94A3B8",
            "error": "#F43F5E",
        }
        dot_map = {"sharp": "🟢", "marginal": "🟡", "out_of_focus": "🔴", "no_bird": "⚪", "error": "⚠"}
        hex_col = color_map.get(res.verdict, "#34D399")
        v_col = QColor(hex_col)

        # 1. Bird segmentation contour mask
        mask_path = QPainterPath()
        pri = res.primary_bird
        if pri is not None and len(pri.contour_norm) >= 3:
            poly = QPolygonF(
                [QPointF(bounds.left() + x * bounds.width(), bounds.top() + y * bounds.height()) for x, y in pri.contour_norm]
            )
            mask_path.addPolygon(poly)
            mask_path.closeSubpath()
        if not mask_path.isEmpty():
            fill_c = QColor(v_col)
            fill_c.setAlpha(30)
            edge_c = QColor(v_col)
            edge_c.setAlpha(215)
            m_pen = QPen(edge_c, 1.8)
            m_pen.setCosmetic(True)
            self._eval_mask_item.setPen(m_pen)
            self._eval_mask_item.setBrush(QBrush(fill_c))
            self._eval_mask_item.setPath(mask_path)
            self._eval_mask_item.setVisible(True)
        else:
            self._eval_mask_item.setVisible(False)

        # 2. Primary bird detection dashed bounding box (avoids clutter from low-conf secondary foliage)
        bbox_path = QPainterPath()
        if pri is not None:
            x1, y1, x2, y2 = pri.bbox_norm
            bbox_path.addRect(
                QRectF(
                    bounds.left() + x1 * bounds.width(),
                    bounds.top() + y1 * bounds.height(),
                    max(2.0, (x2 - x1) * bounds.width()),
                    max(2.0, (y2 - y1) * bounds.height()),
                )
            )
        if not bbox_path.isEmpty():
            b_pen = QPen(QColor(56, 189, 248, 210), 1.5, Qt.PenStyle.DashLine)
            b_pen.setCosmetic(True)
            self._eval_bbox_item.setPen(b_pen)
            self._eval_bbox_item.setBrush(Qt.BrushStyle.NoBrush)
            self._eval_bbox_item.setPath(bbox_path)
            self._eval_bbox_item.setVisible(True)
        else:
            self._eval_bbox_item.setVisible(False)

        # 3. Sharpest local patch golden brackets
        peak_path = QPainterPath()
        if pri is not None and pri.peak_patch_norm is not None:
            px1, py1, px2, py2 = pri.peak_patch_norm
            pr = QRectF(
                bounds.left() + px1 * bounds.width(),
                bounds.top() + py1 * bounds.height(),
                max(4.0, (px2 - px1) * bounds.width()),
                max(4.0, (py2 - py1) * bounds.height()),
            )
            ax = pr.width() * 0.26
            ay = pr.height() * 0.26
            for sx, sy, dx, dy in (
                (pr.left(), pr.top(), 1.0, 1.0),
                (pr.right(), pr.top(), -1.0, 1.0),
                (pr.left(), pr.bottom(), 1.0, -1.0),
                (pr.right(), pr.bottom(), -1.0, -1.0),
            ):
                peak_path.moveTo(sx, sy)
                peak_path.lineTo(sx + dx * ax, sy)
                peak_path.moveTo(sx, sy)
                peak_path.lineTo(sx, sy + dy * ay)
        if not peak_path.isEmpty():
            p_pen = QPen(QColor("#FBBF24"), 2.0)
            p_pen.setCosmetic(True)
            self._eval_peak_item.setPen(p_pen)
            self._eval_peak_item.setBrush(Qt.BrushStyle.NoBrush)
            self._eval_peak_item.setPath(peak_path)
            self._eval_peak_item.setVisible(True)
        else:
            self._eval_peak_item.setVisible(False)

        # 4. Top-left compact floating HUD verdict pill
        dot = dot_map.get(res.verdict, "●")
        score_str = f" {res.bird_sharpness:.1f}分" if pri is not None else ""
        af_extra = ""
        if res.focus_stolen and res.af_point_sharpness is not None:
            af_extra = f" · 焦点处 {res.af_point_sharpness:.0f} >> 鸟体 {res.bird_sharpness:.0f} (抢焦)"
        elif res.af_status == "hit_mask":
            af_extra = " · 对焦点命中鸟体"
        elif res.af_status == "missed" and pri is not None:
            af_extra = " · 对焦点落于鸟外"
        self._eval_hud.setText(f"{dot} {res.verdict_label}{score_str}{af_extra}")
        self._eval_hud.setStyleSheet(
            f"background-color: rgba(14, 20, 26, 218); color: {hex_col}; "
            f"border: 1px solid {hex_col}; border-radius: 8px; "
            "padding: 5px 11px; font-size: 12px; font-weight: 600;"
        )
        self._eval_hud.setVisible(True)
        self._eval_hud.adjustSize()
        vp_rect = self.viewport().geometry()
        self._eval_hud.move(vp_rect.left() + 14, vp_rect.top() + 12)
        self._eval_hud.raise_()

    def _sync_focus_point_overlay(self) -> None:
        bounds = self._image_scene_rect()
        if (
            not self._show_focus_points
            or self._focus_info is None
            or not self._focus_info.boxes
            or bounds.width() <= 1.0
            or bounds.height() <= 1.0
        ):
            self._focus_shadow_item.setVisible(False)
            self._focus_primary_item.setVisible(False)
            self._focus_secondary_item.setVisible(False)
            return

        effective_style = resolve_focus_brand_style(self._focus_style, self._focus_info.brand)
        size_mult = FOCUS_SIZE_MULTIPLIERS.get(self._focus_size, 0.40)

        # Configure authentic per-brand EVF pen colors & razor-thin line weights (cosmetic -> sharp at any zoom!)
        if effective_style == FOCUS_STYLE_NIKON:
            pri_color = QColor("#FF3B30")       # Nikon Z / NX Studio crimson red
            sec_color = QColor(255, 255, 255, 210)
            pri_w = 1.5
            sh_w = 2.6
        elif effective_style == FOCUS_STYLE_CANON:
            pri_color = QColor("#29C7FF")       # Canon EOS R / DPP vivid cyan brackets
            sec_color = QColor(255, 255, 255, 200)
            pri_w = 1.6
            sh_w = 2.7
        else:
            pri_color = QColor("#39F05A")       # Sony A1 Bird-Eye AF crisp emerald green
            sec_color = QColor(235, 245, 240, 195)
            pri_w = 1.5
            sh_w = 2.6

        sh_pen = QPen(QColor(0, 0, 0, 150), sh_w)
        sh_pen.setCosmetic(True)
        sh_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self._focus_shadow_item.setPen(sh_pen)

        pri_pen = QPen(pri_color, pri_w)
        pri_pen.setCosmetic(True)
        pri_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self._focus_primary_item.setPen(pri_pen)

        sec_pen = QPen(sec_color, 1.3)
        sec_pen.setCosmetic(True)
        sec_pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self._focus_secondary_item.setPen(sec_pen)

        pri_path = QPainterPath()
        sec_path = QPainterPath()
        sh_path = QPainterPath()

        def _add_corner_brackets(path: QPainterPath, r: QRectF, arm_ratio: float = 0.28) -> None:
            ax = r.width() * arm_ratio
            ay = r.height() * arm_ratio
            x1, y1, x2, y2 = r.left(), r.top(), r.right(), r.bottom()
            # Top-left
            path.moveTo(x1, y1 + ay)
            path.lineTo(x1, y1)
            path.lineTo(x1 + ax, y1)
            # Top-right
            path.moveTo(x2 - ax, y1)
            path.lineTo(x2, y1)
            path.lineTo(x2, y1 + ay)
            # Bottom-right
            path.moveTo(x2, y2 - ay)
            path.lineTo(x2, y2)
            path.lineTo(x2 - ax, y2)
            # Bottom-left
            path.moveTo(x1 + ax, y2)
            path.lineTo(x1, y2)
            path.lineTo(x1, y2 - ay)

        def _add_edge_ticks(path: QPainterPath, r: QRectF, tick_len: float, outward: bool = False) -> None:
            cx, cy = r.center().x(), r.center().y()
            x1, y1, x2, y2 = r.left(), r.top(), r.right(), r.bottom()
            if outward:
                path.moveTo(cx, y1)
                path.lineTo(cx, y1 - tick_len)
                path.moveTo(cx, y2)
                path.lineTo(cx, y2 + tick_len)
                path.moveTo(x1, cy)
                path.lineTo(x1 - tick_len, cy)
                path.moveTo(x2, cy)
                path.lineTo(x2 + tick_len, cy)
            else:
                path.moveTo(cx, y1)
                path.lineTo(cx, y1 + tick_len)
                path.moveTo(cx, y2)
                path.lineTo(cx, y2 - tick_len)
                path.moveTo(x1, cy)
                path.lineTo(x1 + tick_len, cy)
                path.moveTo(x2, cy)
                path.lineTo(x2 - tick_len, cy)

        for box in self._focus_info.boxes:
            cx = bounds.left() + box.nx * bounds.width()
            cy = bounds.top() + box.ny * bounds.height()
            bw = max(4.0, box.nw * bounds.width() * size_mult)
            bh = max(4.0, box.nh * bounds.height() * size_mult)
            rect = QRectF(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
            target = pri_path if box.primary else sec_path

            if effective_style == FOCUS_STYLE_CANON:
                # Canon EOS R: sleek open 4-corner brackets (unobstructed center for bird eye!)
                _add_corner_brackets(target, rect, arm_ratio=0.30)
                _add_corner_brackets(sh_path, rect, arm_ratio=0.30)
            elif effective_style == FOCUS_STYLE_NIKON:
                # Nikon Z / NX Studio: crisp red square + subtle outward midpoint ticks
                target.addRect(rect)
                sh_path.addRect(rect)
                if box.primary:
                    tlen = max(1.8, min(bw, bh) * 0.16)
                    _add_edge_ticks(target, rect, tlen, outward=True)
                    _add_edge_ticks(sh_path, rect, tlen, outward=True)
            else:
                # Sony A1 / A6700 Bird-Eye AF: pure ultra-clean emerald square (zero inner clutter!)
                target.addRect(rect)
                sh_path.addRect(rect)

        self._focus_shadow_item.setPath(sh_path)
        self._focus_primary_item.setPath(pri_path)
        self._focus_secondary_item.setPath(sec_path)
        self._focus_shadow_item.setVisible(True)
        self._focus_primary_item.setVisible(not pri_path.isEmpty())
        self._focus_secondary_item.setVisible(not sec_path.isEmpty())

    def set_crop_mode(self, enabled: bool) -> None:
        self._crop_mode = bool(enabled)
        self._crop_dragging = False
        self._crop_origin_norm = None
        if self._crop_mode:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            self.prev_nav_zone.setVisible(False)
            self.next_nav_zone.setVisible(False)
        else:
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().unsetCursor()
            self.prev_nav_zone.setVisible(True)
            self.next_nav_zone.setVisible(True)
            self._reposition_side_nav_zones()

    def is_crop_mode(self) -> bool:
        return self._crop_mode

    def current_crop_box_norm(self) -> tuple[float, float, float, float] | None:
        return self._crop_box_norm

    def set_crop_box_norm(self, box: tuple[float, float, float, float] | None) -> None:
        self._crop_box_norm = box
        self._sync_crop_rect_overlay()
        if box is not None:
            self._crop_reticle_ctrl.trigger_lock_pulse()
        self.crop_region_changed.emit(self._crop_box_norm)

    def clear_crop_region(self) -> None:
        had_box = self._crop_box_norm is not None
        self._crop_dragging = False
        self._crop_origin_norm = None
        self._crop_box_norm = None
        self._crop_rect_item.setVisible(False)
        self._crop_reticle_ctrl.sync_visibility()
        if had_box:
            self.crop_region_changed.emit(None)

    def _scene_pos_to_norm(self, scene_pt: QPointF) -> tuple[float, float] | None:
        bounds = self._image_scene_rect()
        if bounds.width() <= 1.0 or bounds.height() <= 1.0:
            return None
        nx = max(0.0, min(1.0, (scene_pt.x() - bounds.left()) / bounds.width()))
        ny = max(0.0, min(1.0, (scene_pt.y() - bounds.top()) / bounds.height()))
        return (nx, ny)

    def set_placeholder_pixmap(self, pixmap: QPixmap) -> None:
        """Show a quick low-res thumbnail placeholder while full-res decodes in background."""
        self._full_boost_timer.stop()
        self._full_qimage = None
        self._fit_base_qimage = None
        self._full_pixmap = None
        self._full_pixmap_params = None
        self._using_fit_pixmap = False
        self._placeholder_qimage = pixmap.toImage() if not pixmap.isNull() else None
        eff = self._effective_exposure()
        if not eff.is_identity and self._placeholder_qimage is not None and not self._placeholder_qimage.isNull():
            display_pix = QPixmap.fromImage(apply_exposure_boost_qimage(self._placeholder_qimage, eff))
        else:
            display_pix = pixmap
        self._pixmap_item.setPixmap(display_pix)
        self._scene.setSceneRect(QRectF(display_pix.rect()))
        self._sync_focus_point_overlay()
        self._sync_focus_eval_overlay()
        self._fit_mode = True
        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom_factor = self.transform().m11()
        self.zoom_changed.emit(self._zoom_factor)

    def clear_image(self) -> None:
        """Clear any previously displayed full-res or placeholder image so stale frames are never reused."""
        self._full_boost_timer.stop()
        self._full_qimage = None
        self._fit_base_qimage = None
        self._placeholder_qimage = None
        self._full_pixmap = None
        self._full_pixmap_params = None
        self._using_fit_pixmap = False
        self._pixmap_item.setPixmap(QPixmap())
        self._scene.setSceneRect(QRectF())

    def set_full_image(self, qimg: QImage) -> None:
        """Display a full-resolution QImage with HiDPI physical-pixel alignment."""
        if qimg.isNull():
            return
        self._full_boost_timer.stop()
        self._full_qimage = qimg
        self._fit_base_qimage = None
        self._placeholder_qimage = None
        self._full_pixmap = None  # Built lazily when zooming / entering 1:1
        self._full_pixmap_params = None
        if self._fit_mode:
            self._render_crisp_fit_pixmap()
        else:
            self._ensure_full_pixmap_active()
            self.zoom_100()

    def _ensure_full_pixmap_active(self) -> bool:
        if self._full_qimage is None or self._full_qimage.isNull():
            return not self._pixmap_item.pixmap().isNull()
        dpr = self._dpr()
        eff = self._effective_exposure()
        if self._full_pixmap is None or self._full_pixmap_params != eff:
            render_img = apply_exposure_boost_qimage(self._full_qimage, eff)
            pix = QPixmap.fromImage(render_img)
            pix.setDevicePixelRatio(dpr)
            self._full_pixmap = pix
            self._full_pixmap_params = eff
        if self._using_fit_pixmap or self._pixmap_item.pixmap().cacheKey() != self._full_pixmap.cacheKey():
            self._pixmap_item.setPixmap(self._full_pixmap)
            logical_w = self._full_qimage.width() / dpr
            logical_h = self._full_qimage.height() / dpr
            self._scene.setSceneRect(QRectF(0.0, 0.0, logical_w, logical_h))
            self._using_fit_pixmap = False
            self._sync_crop_rect_overlay()
            self._sync_focus_point_overlay()
            self._sync_focus_eval_overlay()
        return True

    def _render_crisp_fit_pixmap(self, *, reuse_base: bool = False) -> None:
        """Downscale full QImage once with Qt SmoothTransformation to exact physical viewport pixels."""
        if not self._fit_mode or self._full_qimage is None or self._full_qimage.isNull():
            return
        vp = self.viewport().size()
        if vp.width() < 16 or vp.height() < 16:
            self._ensure_full_pixmap_active()
            self.resetTransform()
            self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            return

        dpr = self._dpr()
        phys_w = max(1, int(round(vp.width() * dpr)))
        phys_h = max(1, int(round(vp.height() * dpr)))
        orig_w = self._full_qimage.width()
        orig_h = self._full_qimage.height()

        if orig_w > phys_w or orig_h > phys_h:
            if reuse_base and self._fit_base_qimage is not None and not self._fit_base_qimage.isNull():
                scaled_qimg = self._fit_base_qimage
            else:
                scaled_qimg = self._full_qimage.scaled(
                    phys_w,
                    phys_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._fit_base_qimage = scaled_qimg
            boosted_qimg = apply_exposure_boost_qimage(scaled_qimg, self._effective_exposure())
            fit_pix = QPixmap.fromImage(boosted_qimg)
            fit_pix.setDevicePixelRatio(dpr)
            self._pixmap_item.setPixmap(fit_pix)
            self._scene.setSceneRect(QRectF(0.0, 0.0, boosted_qimg.width() / dpr, boosted_qimg.height() / dpr))
            self._using_fit_pixmap = True
            self._sync_crop_rect_overlay()
            self._sync_focus_point_overlay()
            self._sync_focus_eval_overlay()
            self.resetTransform()
            self._zoom_factor = scaled_qimg.width() / float(orig_w)
            self.zoom_changed.emit(self._zoom_factor)
        else:
            # Image is smaller than viewport: show crisp 1:1 physical pixels centered
            self._fit_base_qimage = None
            self._ensure_full_pixmap_active()
            self.resetTransform()
            self._zoom_factor = 1.0
            self.zoom_changed.emit(self._zoom_factor)

    def fit_to_window(self) -> None:
        if self._full_qimage is not None and not self._full_qimage.isNull():
            self._fit_mode = True
            self._render_crisp_fit_pixmap()
            return
        pix = self._pixmap_item.pixmap()
        if pix.isNull():
            return
        self._fit_mode = True
        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom_factor = self.transform().m11()
        self.zoom_changed.emit(self._zoom_factor)

    def zoom_100(self) -> None:
        """True 1:1 physical pixel zoom (1 image pixel == 1 monitor pixel even on 125%-200% HiDPI)."""
        if not self._ensure_full_pixmap_active():
            return
        self._fit_mode = False
        self.resetTransform()
        self._zoom_factor = 1.0
        self.zoom_changed.emit(self._zoom_factor)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item.pixmap().isNull():
            return
        if self._using_fit_pixmap and self._full_qimage is not None:
            # Seamlessly swap to full-resolution pixmap at the current fit zoom factor before scaling
            cur_ratio = self._zoom_factor
            self._ensure_full_pixmap_active()
            self.resetTransform()
            self.scale(cur_ratio, cur_ratio)
        self._fit_mode = False
        delta = event.angleDelta().y()
        factor = 1.18 if delta > 0 else (1.0 / 1.18)
        next_zoom = self._zoom_factor * factor
        if 0.08 <= next_zoom <= 10.0:
            self.scale(factor, factor)
            self._zoom_factor = next_zoom
            self.zoom_changed.emit(self._zoom_factor)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._crop_mode and event.button() == Qt.MouseButton.LeftButton and not self._pixmap_item.pixmap().isNull():
            pt = self.mapToScene(event.position().toPoint())
            norm = self._scene_pos_to_norm(pt)
            if norm is not None:
                self._crop_dragging = True
                self._crop_origin_norm = norm
                self._crop_box_norm = (norm[0], norm[1], norm[0], norm[1])
                self._sync_crop_rect_overlay()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._crop_mode and self._crop_dragging and self._crop_origin_norm is not None:
            pt = self.mapToScene(event.position().toPoint())
            norm = self._scene_pos_to_norm(pt)
            if norm is not None:
                ox, oy = self._crop_origin_norm
                self._crop_box_norm = (min(ox, norm[0]), min(oy, norm[1]), max(ox, norm[0]), max(oy, norm[1]))
                self._sync_crop_rect_overlay()
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._crop_mode and self._crop_dragging and event.button() == Qt.MouseButton.LeftButton:
            self._crop_dragging = False
            box = self._crop_box_norm
            if box is not None and (box[2] - box[0]) >= 0.015 and (box[3] - box[1]) >= 0.015:
                self._sync_crop_rect_overlay()
                self._crop_reticle_ctrl.trigger_lock_pulse()
                self.crop_region_changed.emit(box)
                self.crop_region_finished.emit(box)
            else:
                self._crop_box_norm = None
                self._crop_rect_item.setVisible(False)
                self._crop_reticle_ctrl.sync_visibility()
                self.crop_region_changed.emit(None)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._crop_mode:
            event.accept()
            return
        if self._fit_mode:
            self.zoom_100()
        else:
            self.fit_to_window()
        super().mouseDoubleClickEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reposition_side_nav_zones()
        if self._fit_mode and not self._pixmap_item.pixmap().isNull():
            self.resetTransform()
            self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            if self._full_qimage is not None and not self._full_qimage.isNull():
                self._resize_sharpen_timer.start(60)


class _ElidedTopLabel(QLabel):
    """Single-line eliding label for Loupe top bar so long filenames never squeeze action buttons."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        super().setText(text)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideMiddle, max(0, self.width()))
        self.style().drawItemText(
            painter,
            self.rect(),
            int(self.alignment() | Qt.AlignmentFlag.AlignVCenter),
            self.palette(),
            self.isEnabled(),
            elided,
            self.foregroundRole(),
        )


class LoupePreviewWidget(QWidget):
    """Single-photo full-resolution HiDPI preview with zoom controls and LRU cache."""

    prev_requested = Signal()
    next_requested = Signal()
    back_to_grid_requested = Signal()
    edit_tags_requested = Signal()
    focus_points_toggled = Signal(bool)
    focus_overlay_toggled = Signal(bool)
    evaluate_current_focus_requested = Signal()
    ai_crop_region_changed = Signal(object)
    ai_crop_region_finished = Signal(object)
    exposure_boost_changed = Signal(object, bool)  # (ExposureBoostParams, sync_ai_enabled)
    exposure_ai_identify_requested = Signal()

    _MAX_RAM_CACHE = 3

    def __init__(self) -> None:
        super().__init__()
        self._tracker = WorkerTracker(self)
        self._active_worker: HighResPreviewWorker | None = None
        self._request_id = 0
        self._current_path: str = ""
        self._base_info_text: str = ""
        self._full_res_cache: OrderedDict[str, QImage] = OrderedDict()
        self._show_focus_points: bool = False
        self._focus_point_cache: OrderedDict[str, FocusPointInfo | None] = OrderedDict()
        self._pending_auto_exposure: bool = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        top_bar = QWidget()
        top_bar.setObjectName("LoupeTopBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(8, 6, 8, 6)
        top_layout.setSpacing(4)

        self.btn_back = QPushButton("返回 G")
        self.btn_back.setObjectName("SubtleActionBtn")
        self.btn_back.setIconSize(QSize(14, 14))
        self.btn_back.setToolTip("返回网格视图 (G)")
        self.btn_back.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_back.clicked.connect(self.back_to_grid_requested.emit)
        top_layout.addWidget(self.btn_back)

        self.lbl_info = _ElidedTopLabel("")
        self.lbl_info.setObjectName("LoupeInfoLabel")
        top_layout.addWidget(self.lbl_info, 1)

        self.lbl_res_badge = QLabel("")
        self.lbl_res_badge.setObjectName("MutedHintLabel")
        self.lbl_res_badge.setVisible(False)
        top_layout.addWidget(self.lbl_res_badge)

        self.btn_edit_tags = QPushButton("标签")
        self.btn_edit_tags.setObjectName("SubtleActionBtn")
        self.btn_edit_tags.setIconSize(QSize(14, 14))
        self.btn_edit_tags.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_edit_tags.setToolTip("打开多选弹窗为当前照片设置鸟类特征标签（行为 / 羽态 / 氛围 / 自定义）")
        self.btn_edit_tags.clicked.connect(self.edit_tags_requested.emit)
        top_layout.addWidget(self.btn_edit_tags)

        self.btn_toggle_focus_points = QPushButton("⊕ 对焦点")
        self.btn_toggle_focus_points.setObjectName("SubHeaderToggleBtn")
        self.btn_toggle_focus_points.setCheckable(True)
        self.btn_toggle_focus_points.setChecked(False)
        self.btn_toggle_focus_points.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_focus_points.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_toggle_focus_points.setToolTip("开启/关闭相机机内对焦点叠加显示（支持索尼/尼康/佳能/富士等，与偏好设置同步）")
        self.btn_toggle_focus_points.toggled.connect(self._on_focus_points_btn_toggled)
        top_layout.addWidget(self.btn_toggle_focus_points)

        self.btn_toggle_focus_overlay = QPushButton("🎯 检测框")
        self.btn_toggle_focus_overlay.setObjectName("SubHeaderToggleBtn")
        self.btn_toggle_focus_overlay.setCheckable(True)
        self.btn_toggle_focus_overlay.setChecked(True)
        self.btn_toggle_focus_overlay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_focus_overlay.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_toggle_focus_overlay.setToolTip("开启/关闭查看页的对焦检测轮廓框、鸟体框、最锐热区与判定提示（仅本次整理有效）")
        self.btn_toggle_focus_overlay.toggled.connect(self._on_focus_overlay_btn_toggled)
        top_layout.addWidget(self.btn_toggle_focus_overlay)

        self.btn_eval_focus = QPushButton("测焦")
        self.btn_eval_focus.setObjectName("SubtleActionBtn")
        self.btn_eval_focus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_eval_focus.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_eval_focus.setToolTip("立即对当前照片运行一次临时对焦检测（同名 JPG+RAW 自动绑定，关闭软件不保留）")
        self.btn_eval_focus.clicked.connect(self.evaluate_current_focus_requested.emit)
        top_layout.addWidget(self.btn_eval_focus)

        self.btn_exposure_boost = QPushButton("提亮")
        self.btn_exposure_boost.setObjectName("SubHeaderToggleBtn")
        self.btn_exposure_boost.setCheckable(True)
        self.btn_exposure_boost.setChecked(False)
        self.btn_exposure_boost.setIconSize(QSize(14, 14))
        self.btn_exposure_boost.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_exposure_boost.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_exposure_boost.setToolTip(
            "打开/收起快速曝光与暗部提亮小工具（快捷键 L，仅实时预览与辅助识鸟，绝不修改原图）"
        )
        self.btn_exposure_boost.toggled.connect(self._on_exposure_btn_toggled)
        top_layout.addWidget(self.btn_exposure_boost)

        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setObjectName("LoupeZoomBadge")
        self.lbl_zoom.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top_layout.addWidget(self.lbl_zoom)

        self.btn_fit = QPushButton("适应")
        self.btn_fit.setToolTip("适应窗口大小")
        self.btn_100 = QPushButton("1:1")
        self.btn_100.setToolTip("1:1 原始像素尺寸")
        for b in (self.btn_fit, self.btn_100):
            b.setObjectName("SubtleActionBtn")
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            top_layout.addWidget(b)

        layout.addWidget(top_bar)

        self.canvas = _ImageGraphicsView()
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        self.canvas.crop_region_changed.connect(self.ai_crop_region_changed.emit)
        self.canvas.crop_region_finished.connect(self.ai_crop_region_finished.emit)
        self.canvas.prev_zone_clicked.connect(self.prev_requested.emit)
        self.canvas.next_zone_clicked.connect(self.next_requested.emit)
        layout.addWidget(self.canvas, 1)

        self.exposure_overlay = ExposureBoostOverlay(self.canvas)
        self.exposure_overlay.params_changed.connect(self._on_exposure_params_changed)
        self.exposure_overlay.compare_toggled.connect(self.canvas.set_exposure_bypass)
        self.exposure_overlay.auto_boost_requested.connect(self._on_auto_exposure_requested)
        self.exposure_overlay.ai_identify_requested.connect(self.exposure_ai_identify_requested.emit)
        self.exposure_overlay.ai_sync_toggled.connect(self._on_exposure_ai_sync_toggled)
        self.exposure_overlay.closed_requested.connect(lambda: self.toggle_exposure_tool(False))
        self.canvas.attach_exposure_overlay(self.exposure_overlay)

        self.btn_fit.clicked.connect(self.canvas.fit_to_window)
        self.btn_100.clicked.connect(self.canvas.zoom_100)
        self.apply_theme()

    def apply_theme(self) -> None:
        tok = get_active_theme()
        self.canvas.setBackgroundBrush(QBrush(QColor(tok.loupe_stage_bg)))
        self.canvas._refresh_crop_overlay_style()
        self.canvas.prev_nav_zone.update()
        self.canvas.next_nav_zone.update()
        self.btn_back.setIcon(get_svg_icon("back", color=tok.text_primary, size=14))
        self.btn_edit_tags.setIcon(get_svg_icon("tag", color=tok.text_primary, size=14))
        self.exposure_overlay.apply_theme()
        self._sync_exposure_btn_visual()

    def _sync_exposure_btn_visual(self) -> None:
        tok = get_active_theme()
        params = self.exposure_overlay.current_params()
        panel_open = self.exposure_overlay.isVisible()
        active = panel_open or not params.is_identity
        self.btn_exposure_boost.blockSignals(True)
        self.btn_exposure_boost.setChecked(panel_open)
        self.btn_exposure_boost.blockSignals(False)
        if not params.is_identity:
            self.btn_exposure_boost.setText(f"提亮 {params.short_label()}")
        else:
            self.btn_exposure_boost.setText("曝光提亮")
        icon_col = tok.primary if active else tok.text_primary
        self.btn_exposure_boost.setIcon(get_svg_icon("sun", color=icon_col, size=14))

    def _on_exposure_btn_toggled(self, checked: bool) -> None:
        self.toggle_exposure_tool(checked)

    def toggle_exposure_tool(self, visible: bool | None = None) -> bool:
        target = (not self.exposure_overlay.isVisible()) if visible is None else bool(visible)
        self.exposure_overlay.setVisible(target)
        if target:
            self.canvas._reposition_side_nav_zones()
        self._sync_exposure_btn_visual()
        return target

    def set_ai_identify_available(self, available: bool) -> None:
        self.exposure_overlay.set_ai_available(available)
        if self.exposure_overlay.isVisible():
            self.canvas._reposition_side_nav_zones()

    def current_exposure_boost(self) -> tuple[ExposureBoostParams, bool]:
        return self.exposure_overlay.current_params(), self.exposure_overlay.ai_sync_enabled()

    def set_exposure_boost(self, params: ExposureBoostParams, *, open_panel: bool = False) -> None:
        self.exposure_overlay.set_params(params, emit=True)
        if open_panel:
            self.toggle_exposure_tool(True)

    def reset_exposure_boost(self) -> None:
        self.canvas.set_exposure_bypass(False)
        self.exposure_overlay.reset_params()

    def trigger_auto_exposure_boost(self, *, open_panel: bool = True) -> ExposureBoostParams:
        has_img = (
            (self.canvas._full_qimage is not None and not self.canvas._full_qimage.isNull())
            or (self.canvas._placeholder_qimage is not None and not self.canvas._placeholder_qimage.isNull())
        )
        if not has_img and self._active_worker is not None and self._active_worker.isRunning():
            # Image is still decoding off-thread; defer auto-exposure until the real frame lands
            self._pending_auto_exposure = True
            if open_panel:
                self.toggle_exposure_tool(True)
            return ExposureBoostParams()
        self._pending_auto_exposure = False
        est = self.canvas.estimate_auto_exposure()
        self.set_exposure_boost(est, open_panel=open_panel)
        return est

    def _on_auto_exposure_requested(self) -> None:
        self.trigger_auto_exposure_boost(open_panel=True)

    def _on_exposure_params_changed(self, params: ExposureBoostParams, immediate: bool) -> None:
        self.canvas.set_exposure_boost(params, immediate=immediate)
        self._sync_exposure_btn_visual()
        self.exposure_boost_changed.emit(params, self.exposure_overlay.ai_sync_enabled())

    def _on_exposure_ai_sync_toggled(self, enabled: bool) -> None:
        self.exposure_boost_changed.emit(self.exposure_overlay.current_params(), bool(enabled))

    def set_ai_crop_mode(self, enabled: bool) -> None:
        self.canvas.set_crop_mode(enabled)

    def clear_ai_crop_region(self) -> None:
        self.canvas.clear_crop_region()

    def current_ai_crop_region(self) -> tuple[float, float, float, float] | None:
        return self.canvas.current_crop_box_norm()

    def current_file_path(self) -> str:
        return self._current_path

    def _on_focus_points_btn_toggled(self, checked: bool) -> None:
        self.set_show_focus_points(checked)
        self.focus_points_toggled.emit(bool(checked))

    def set_show_focus_points(self, enabled: bool) -> None:
        self._show_focus_points = bool(enabled)
        self.btn_toggle_focus_points.blockSignals(True)
        self.btn_toggle_focus_points.setChecked(self._show_focus_points)
        self.btn_toggle_focus_points.setText("⊕ 对焦点")
        self.btn_toggle_focus_points.setToolTip(
            f"相机机内对焦点叠加：{'已开启' if self._show_focus_points else '已关闭'}（点击切换，支持索尼/尼康/佳能/富士等）"
        )
        self.btn_toggle_focus_points.blockSignals(False)
        self.canvas.set_show_focus_points(self._show_focus_points)
        if self._show_focus_points and self._current_path:
            self._refresh_current_focus_points()
        else:
            self.canvas.set_focus_point_info(None)

    def set_focus_point_style(self, style: str) -> None:
        self.canvas.set_focus_point_style(style)

    def set_focus_point_size(self, size: str) -> None:
        self.canvas.set_focus_point_size(size)

    def _on_focus_overlay_btn_toggled(self, checked: bool) -> None:
        self.btn_toggle_focus_overlay.setText("🎯 检测框")
        self.btn_toggle_focus_overlay.setToolTip(
            f"对焦检测轮廓框叠加：{'已开启' if checked else '已关闭'}（点击切换）"
        )
        self.canvas.set_show_focus_eval_overlay(checked)
        self.focus_overlay_toggled.emit(checked)

    def set_show_focus_eval_overlay(self, enabled: bool) -> None:
        self.btn_toggle_focus_overlay.blockSignals(True)
        self.btn_toggle_focus_overlay.setChecked(bool(enabled))
        self.btn_toggle_focus_overlay.setText("🎯 检测框")
        self.btn_toggle_focus_overlay.setToolTip(
            f"对焦检测轮廓框叠加：{'已开启' if enabled else '已关闭'}（点击切换）"
        )
        self.btn_toggle_focus_overlay.blockSignals(False)
        self.canvas.set_show_focus_eval_overlay(bool(enabled))

    def set_focus_eval_result(self, result) -> None:
        self.canvas.set_focus_eval_result(result)

    def set_focus_eval_busy(self, busy: bool) -> None:
        self.btn_eval_focus.setEnabled(not busy)
        self.btn_eval_focus.setText("测焦中…" if busy else "测焦")

    def _refresh_current_focus_points(self) -> None:
        if not self._show_focus_points or not self._current_path:
            self.canvas.set_focus_point_info(None)
            return
        key = self._current_path
        if key in self._focus_point_cache:
            self._focus_point_cache.move_to_end(key)
            info = self._focus_point_cache[key]
        else:
            info = extract_focus_points(key)
            self._focus_point_cache[key] = info
            self._focus_point_cache.move_to_end(key)
            while len(self._focus_point_cache) > 64:
                self._focus_point_cache.popitem(last=False)
        self.canvas.set_focus_point_info(info)

    def _on_zoom_changed(self, factor: float) -> None:
        self.lbl_zoom.setText(f"{factor * 100:.0f}%")

    def display_photo_record(self, photo: PhotoRecord) -> None:
        self._base_info_text = photo.file_name
        self.lbl_info.setText(self._base_info_text)
        self.lbl_info.setToolTip(photo.file_name)
        self.display_file_path(Path(photo.file_path), fallback_thumb=photo.thumbnail_path)

    def display_file_path(
        self,
        path: Path,
        *,
        fallback_thumb: str | None = None,
        force_reload: bool = False,
    ) -> None:
        new_path = str(path)
        prev_path = self._current_path
        # Avoid resetting zoom/pan when refreshing metadata in-place for the already-displayed photo
        if (
            not force_reload
            and prev_path == new_path
            and self.canvas._full_qimage is not None
            and not self.canvas._full_qimage.isNull()
            and os.path.exists(new_path)
        ):
            self._refresh_current_focus_points()
            return

        self._request_id += 1
        req_id = self._request_id
        self._current_path = new_path
        self._pending_auto_exposure = False
        self._deferred_full_qimage = None
        if prev_path != self._current_path:
            self.canvas.clear_crop_region()
            if not self.exposure_overlay.keep_across_photos() and not self.exposure_overlay.current_params().is_identity:
                self.reset_exposure_boost()
        self._refresh_current_focus_points()

        if self._active_worker is not None:
            self._active_worker.cancel()

        if not os.path.exists(self._current_path):
            self.canvas.clear_image()
            self.lbl_info.setText(f"原文件不存在: {path.name}")
            self.lbl_res_badge.clear()
            self.lbl_res_badge.setVisible(False)
            return

        # Fast path: check LRU RAM cache first (0ms when flipping back and forth!)
        if self._current_path in self._full_res_cache:
            cached_qimg = self._full_res_cache[self._current_path]
            self._full_res_cache.move_to_end(self._current_path)
            if getattr(self, "_defer_full_commit", False):
                self._deferred_full_qimage = cached_qimg
                if fallback_thumb and os.path.exists(fallback_thumb):
                    try:
                        if os.path.getsize(fallback_thumb) < 1_500_000:
                            quick_pix = QPixmap(fallback_thumb)
                            if not quick_pix.isNull():
                                self.canvas.set_placeholder_pixmap(quick_pix)
                    except OSError:
                        pass
                return
            self._apply_loaded_image(cached_qimg)
            return

        # Clear any previous photo immediately so auto-exposure or failed loads never analyze a stale frame
        if prev_path != self._current_path:
            self.canvas.clear_image()

        # Instant placeholder from cached thumbnail while full-res loads off-thread
        if fallback_thumb and os.path.exists(fallback_thumb):
            try:
                if os.path.getsize(fallback_thumb) < 1_500_000:
                    quick_pix = QPixmap(fallback_thumb)
                    if not quick_pix.isNull():
                        self.canvas.set_placeholder_pixmap(quick_pix)
            except OSError:
                pass

        self.lbl_res_badge.setText("加载中...")
        self.lbl_res_badge.setVisible(True)

        worker = HighResPreviewWorker(req_id, path, max_edge=None, full_raw=False)
        worker.image_loaded.connect(self._on_high_res_loaded)
        worker.load_failed.connect(self._on_load_failed)
        self._active_worker = worker
        self._tracker.start(worker)

    def release_file_handles(self, paths: set[str] | None = None) -> None:
        """Cancel and wait for active image-reader worker threads so OS file handles are released before deletion."""
        if self._active_worker is not None:
            self._active_worker.cancel()
        for w in list(self._tracker._active):
            if hasattr(w, "cancel"):
                w.cancel()
            w.wait(1000)
        if paths:
            for key in [k for k in self._full_res_cache if k in paths]:
                self._full_res_cache.pop(key, None)

    def set_transition_deferral(self, enabled: bool) -> None:
        """Defer heavy 24MP SmoothTransformation commits while HeroTransitionOverlay is flying."""
        flag = bool(enabled)
        self._defer_full_commit = flag
        if not flag:
            pending = getattr(self, "_deferred_full_qimage", None)
            self._deferred_full_qimage = None
            if pending is not None and not pending.isNull():
                self._apply_loaded_image(pending)

    def _apply_loaded_image(self, qimg: QImage) -> None:
        self.canvas.set_full_image(qimg)
        self.lbl_res_badge.clear()
        self.lbl_res_badge.setVisible(False)
        if self._pending_auto_exposure:
            self._pending_auto_exposure = False
            est = self.canvas.estimate_auto_exposure()
            self.set_exposure_boost(est, open_panel=True)

    def _on_high_res_loaded(
        self,
        req_id: int,
        file_path: str,
        qimg: QImage,
        _w: int,
        _h: int,
        _is_full_raw: bool,
    ) -> None:
        if req_id != self._request_id or file_path != self._current_path:
            return
        self._full_res_cache[file_path] = qimg
        self._full_res_cache.move_to_end(file_path)
        while len(self._full_res_cache) > self._MAX_RAM_CACHE:
            self._full_res_cache.popitem(last=False)
        if getattr(self, "_defer_full_commit", False):
            self._deferred_full_qimage = qimg
            return
        self._apply_loaded_image(qimg)

    def _on_load_failed(self, req_id: int, file_path: str, err: str) -> None:
        if req_id == self._request_id and file_path == self._current_path:
            self._pending_auto_exposure = False
            self.canvas.clear_image()
            self.lbl_res_badge.clear()
            self.lbl_res_badge.setVisible(False)
            self.lbl_info.setText(f"加载预览失败: {err}")
