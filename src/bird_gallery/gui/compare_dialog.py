"""Synchronized side-by-side dual-photo comparison & burst culling studio ('双图同步对比选片')."""

from __future__ import annotations

import os
from collections import OrderedDict
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QIcon,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPixmap,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme, render_photo_card_from_qimage
from bird_gallery.gui.workers import HighResPreviewWorker, WorkerTracker
from bird_gallery.paths import relocate_thumbnail_path
from bird_gallery.stacking import PhotoStack


class _SyncedCompareCanvas(QGraphicsView):
    """HiDPI-aware full-resolution image canvas that emits/receives synchronized zoom & pan state."""

    # (zoom_factor, norm_center_x, norm_center_y, is_fit, shift_independent)
    viewport_changed = Signal(float, float, float, bool, bool)

    def __init__(self) -> None:
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item = QGraphicsPixmapItem()
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._pixmap_item)

        self.setBackgroundBrush(QBrush(QColor(get_active_theme().loupe_stage_bg)))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        self._full_qimage: QImage | None = None
        self._full_pixmap: QPixmap | None = None
        self._using_fit_pixmap = False
        self._fit_mode = True
        self._zoom_factor = 1.0
        self._suppress_emit = False
        self._dragging_pan = False
        self._shift_pan_active = False

        self.horizontalScrollBar().valueChanged.connect(self._on_scrolled)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)

    def _dpr(self) -> float:
        return max(1.0, float(self.devicePixelRatioF() or 1.0))

    @property
    def zoom_factor(self) -> float:
        return self._zoom_factor

    @property
    def is_fit_mode(self) -> bool:
        return self._fit_mode

    def clear_image(self) -> None:
        self._full_qimage = None
        self._full_pixmap = None
        self._using_fit_pixmap = False
        self._pixmap_item.setPixmap(QPixmap())
        self._scene.setSceneRect(QRectF())

    def set_placeholder_pixmap(self, pixmap: QPixmap) -> None:
        self._suppress_emit = True
        try:
            self._full_qimage = None
            self._full_pixmap = None
            self._using_fit_pixmap = False
            self._pixmap_item.setPixmap(pixmap)
            self._scene.setSceneRect(QRectF(pixmap.rect()))
            self._fit_mode = True
            self.resetTransform()
            self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom_factor = max(0.05, self.transform().m11())
        finally:
            self._suppress_emit = False

    def set_full_image(
        self,
        qimg: QImage,
        *,
        preserve_view: tuple[float, float, float, bool] | None = None,
    ) -> None:
        if qimg.isNull():
            return
        self._full_qimage = qimg
        self._full_pixmap = None
        if preserve_view is not None and not preserve_view[3]:
            zf, nx, ny, _ = preserve_view
            self.apply_synced_view(zf, nx, ny, fit_mode=False)
        else:
            self._suppress_emit = True
            try:
                self._fit_mode = True
                self._render_crisp_fit_pixmap()
            finally:
                self._suppress_emit = False

    def _ensure_full_pixmap_active(self) -> bool:
        if self._full_qimage is None or self._full_qimage.isNull():
            return not self._pixmap_item.pixmap().isNull()
        dpr = self._dpr()
        if self._full_pixmap is None:
            pix = QPixmap.fromImage(self._full_qimage)
            pix.setDevicePixelRatio(dpr)
            self._full_pixmap = pix
        if self._using_fit_pixmap or self._pixmap_item.pixmap().cacheKey() != self._full_pixmap.cacheKey():
            self._pixmap_item.setPixmap(self._full_pixmap)
            self._scene.setSceneRect(
                QRectF(0.0, 0.0, self._full_qimage.width() / dpr, self._full_qimage.height() / dpr)
            )
            self._using_fit_pixmap = False
        return True

    def _render_crisp_fit_pixmap(self) -> None:
        if self._full_qimage is None or self._full_qimage.isNull():
            return
        vp = self.viewport().size()
        if vp.width() < 16 or vp.height() < 16:
            self._ensure_full_pixmap_active()
            self.resetTransform()
            self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom_factor = max(0.05, self.transform().m11())
            return

        dpr = self._dpr()
        phys_w = max(1, int(round(vp.width() * dpr)))
        phys_h = max(1, int(round(vp.height() * dpr)))
        orig_w, orig_h = self._full_qimage.width(), self._full_qimage.height()

        if orig_w > phys_w or orig_h > phys_h:
            scaled = self._full_qimage.scaled(
                phys_w,
                phys_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            fit_pix = QPixmap.fromImage(scaled)
            fit_pix.setDevicePixelRatio(dpr)
            self._pixmap_item.setPixmap(fit_pix)
            self._scene.setSceneRect(QRectF(0.0, 0.0, scaled.width() / dpr, scaled.height() / dpr))
            self._using_fit_pixmap = True
            self.resetTransform()
            self._zoom_factor = scaled.width() / float(orig_w)
        else:
            self._ensure_full_pixmap_active()
            self.resetTransform()
            self._zoom_factor = 1.0

    def current_norm_center(self) -> tuple[float, float]:
        sr = self._scene.sceneRect()
        if sr.width() <= 1.0 or sr.height() <= 1.0:
            return (0.5, 0.5)
        vp_center = self.mapToScene(self.viewport().rect().center())
        nx = min(1.0, max(0.0, (vp_center.x() - sr.left()) / sr.width()))
        ny = min(1.0, max(0.0, (vp_center.y() - sr.top()) / sr.height()))
        return (nx, ny)

    def _emit_state(self, *, shift_independent: bool = False) -> None:
        if self._suppress_emit:
            return
        nx, ny = self.current_norm_center()
        self.viewport_changed.emit(self._zoom_factor, nx, ny, self._fit_mode, shift_independent)

    def fit_to_window(self, *, emit: bool = True) -> None:
        self._suppress_emit = True
        try:
            self._fit_mode = True
            if self._full_qimage is not None and not self._full_qimage.isNull():
                self._render_crisp_fit_pixmap()
            elif not self._pixmap_item.pixmap().isNull():
                self.resetTransform()
                self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
                self._zoom_factor = max(0.05, self.transform().m11())
        finally:
            self._suppress_emit = False
        if emit:
            self._emit_state()

    def set_zoom_level(self, target_zoom: float, *, emit: bool = True) -> None:
        """Set true physical pixel zoom ratio (e.g. 1.0 = 100%, 2.0 = 200%)."""
        target_zoom = min(8.0, max(0.08, float(target_zoom)))
        nx, ny = self.current_norm_center()
        self._suppress_emit = True
        try:
            if not self._ensure_full_pixmap_active():
                return
            self._fit_mode = False
            self.resetTransform()
            self.scale(target_zoom, target_zoom)
            self._zoom_factor = target_zoom
            sr = self._scene.sceneRect()
            if sr.width() > 1.0 and sr.height() > 1.0:
                self.centerOn(QPointF(sr.left() + nx * sr.width(), sr.top() + ny * sr.height()))
        finally:
            self._suppress_emit = False
        if emit:
            self._emit_state()

    def apply_synced_view(
        self,
        zoom_factor: float,
        norm_x: float,
        norm_y: float,
        *,
        fit_mode: bool = False,
    ) -> None:
        """Mirror zoom & normalized center from the sibling canvas without emitting a loop."""
        self._suppress_emit = True
        try:
            if fit_mode:
                self._fit_mode = True
                if self._full_qimage is not None and not self._full_qimage.isNull():
                    self._render_crisp_fit_pixmap()
                elif not self._pixmap_item.pixmap().isNull():
                    self.resetTransform()
                    self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
                    self._zoom_factor = max(0.05, self.transform().m11())
                return

            if not self._ensure_full_pixmap_active():
                return
            self._fit_mode = False
            clamped_z = min(8.0, max(0.08, float(zoom_factor)))
            self.resetTransform()
            self.scale(clamped_z, clamped_z)
            self._zoom_factor = clamped_z
            sr = self._scene.sceneRect()
            if sr.width() > 1.0 and sr.height() > 1.0:
                tx = sr.left() + min(1.0, max(0.0, norm_x)) * sr.width()
                ty = sr.top() + min(1.0, max(0.0, norm_y)) * sr.height()
                self.centerOn(QPointF(tx, ty))
        finally:
            self._suppress_emit = False

    def _on_scrolled(self, _val: int) -> None:
        if self._dragging_pan and not self._suppress_emit:
            self._emit_state(shift_independent=self._shift_pan_active)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item.pixmap().isNull():
            return
        self._suppress_emit = True
        try:
            if self._using_fit_pixmap and self._full_qimage is not None:
                cur_ratio = self._zoom_factor
                self._ensure_full_pixmap_active()
                self.resetTransform()
                self.scale(cur_ratio, cur_ratio)
            self._fit_mode = False
            delta = event.angleDelta().y()
            factor = 1.18 if delta > 0 else (1.0 / 1.18)
            next_zoom = self._zoom_factor * factor
            if 0.08 <= next_zoom <= 8.0:
                self.scale(factor, factor)
                self._zoom_factor = next_zoom
        finally:
            self._suppress_emit = False
        self._emit_state(shift_independent=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging_pan = True
            self._shift_pan_active = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging_pan:
            shift_was = self._shift_pan_active
            self._dragging_pan = False
            self._shift_pan_active = False
            self._emit_state(shift_independent=shift_was)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._fit_mode:
            self.set_zoom_level(1.0, emit=True)
        else:
            self.fit_to_window(emit=True)
        super().mouseDoubleClickEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit_mode and self._full_qimage is not None and not self._full_qimage.isNull():
            self._suppress_emit = True
            try:
                self._render_crisp_fit_pixmap()
            finally:
                self._suppress_emit = False


class ComparePhotosDialog(QDialog):
    """Side-by-side synchronized bird photo comparison & rapid burst culling studio."""

    photos_modified = Signal()

    _MAX_RAM_CACHE = 6

    def __init__(
        self,
        parent: QWidget | None,
        stacks: list[PhotoStack],
        *,
        initial_left_idx: int = 0,
        initial_right_idx: int = 1,
        on_delete_stack: Callable[[PhotoStack], bool] | None = None,
        on_pick_stack: Callable[[PhotoStack, int], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.stacks: list[PhotoStack] = list(stacks)
        self._left_idx = max(0, min(initial_left_idx, max(0, len(self.stacks) - 1)))
        self._right_idx = max(0, min(initial_right_idx, max(0, len(self.stacks) - 1)))
        if len(self.stacks) >= 2 and self._left_idx == self._right_idx:
            self._right_idx = 1 if self._left_idx == 0 else 0

        self._on_delete_stack = on_delete_stack
        self._on_pick_stack = on_pick_stack
        self._sync_offset: tuple[float, float] = (0.0, 0.0)  # (right_nx - left_nx, right_ny - left_ny)
        self._tracker = WorkerTracker(self)
        self._active_workers: dict[str, HighResPreviewWorker | None] = {"left": None, "right": None}
        self._req_ids: dict[str, int] = {"left": 0, "right": 0}
        self._ram_cache: OrderedDict[str, QImage] = OrderedDict()

        self.setWindowTitle("双图同步对比选片")
        self.resize(1420, 860)
        self.setMinimumSize(960, 620)
        apply_window_theme_chrome(self)

        self._build_ui()
        self._register_shortcuts()
        self._populate_burst_strip()
        self._load_side("left")
        self._load_side("right")

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # ---- Top Synchronized Controls ----
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.btn_sync = QPushButton("🔗 同步缩放平移")
        self.btn_sync.setObjectName("ThemeSwitchBtn")
        self.btn_sync.setCheckable(True)
        self.btn_sync.setChecked(True)
        self.btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync.setToolTip("开启后缩放和平移左右图实时联动；按住 Shift 拖拽单侧可微调鸟眼对齐偏移")
        top_bar.addWidget(self.btn_sync)

        self.btn_fit_all = QPushButton("适应窗口")
        self.btn_100_all = QPushButton("1:1 原尺寸")
        self.btn_200_all = QPushButton("200% 数毛")
        self.btn_swap = QPushButton("⇄ 交换左右")
        self.btn_reset_align = QPushButton("重置对齐")
        for b in (self.btn_fit_all, self.btn_100_all, self.btn_200_all, self.btn_swap, self.btn_reset_align):
            b.setObjectName("SubtleActionBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            top_bar.addWidget(b)

        self.lbl_zoom_status = QLabel("适应窗口")
        self.lbl_zoom_status.setObjectName("LoupeZoomBadge")
        top_bar.addWidget(self.lbl_zoom_status)

        top_bar.addStretch(1)

        lbl_hint = QLabel("快捷键：←/→ 切换右侧候选 · Shift+拖拽单侧对齐鸟眼 · 双击切 1:1")
        lbl_hint.setObjectName("MutedHintLabel")
        top_bar.addWidget(lbl_hint)

        btn_close = QPushButton("完成对比")
        btn_close.setObjectName("PrimaryButton")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        top_bar.addWidget(btn_close)

        root.addLayout(top_bar)

        # ---- Center Dual Split Canvases ----
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(4)

        self._left_pane = self._build_side_pane("left", "基准 A")
        self._right_pane = self._build_side_pane("right", "候选 B")
        splitter.addWidget(self._left_pane)
        splitter.addWidget(self._right_pane)
        splitter.setSizes([700, 700])
        root.addWidget(splitter, 1)

        # ---- Bottom Burst Filmstrip (shown when >2 stacks) ----
        self.burst_strip = QListWidget()
        self.burst_strip.setObjectName("FilmstripGrid")
        self.burst_strip.setViewMode(QListWidget.ViewMode.IconMode)
        self.burst_strip.setFlow(QListWidget.Flow.LeftToRight)
        self.burst_strip.setWrapping(False)
        self.burst_strip.setMovement(QListWidget.Movement.Static)
        self.burst_strip.setUniformItemSizes(True)
        self.burst_strip.setIconSize(QSize(78, 62))
        self.burst_strip.setGridSize(QSize(108, 92))
        self.burst_strip.setFixedHeight(104)
        self.burst_strip.itemClicked.connect(self._on_burst_item_clicked)
        self.burst_strip.setVisible(len(self.stacks) > 2)
        root.addWidget(self.burst_strip)

        # Wire top buttons
        self.btn_fit_all.clicked.connect(self.fit_both)
        self.btn_100_all.clicked.connect(lambda: self.zoom_both(1.0))
        self.btn_200_all.clicked.connect(lambda: self.zoom_both(2.0))
        self.btn_swap.clicked.connect(self.swap_sides)
        self.btn_reset_align.clicked.connect(self.reset_alignment)

    def _build_side_pane(self, side: str, badge_text: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("InspectorCard")
        v = QVBoxLayout(frame)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        lbl_role = QLabel(badge_text)
        lbl_role.setObjectName("ViewCountPill")
        hdr.addWidget(lbl_role)

        lbl_meta = QLabel("")
        lbl_meta.setObjectName("SecondaryBodyLabel")
        hdr.addWidget(lbl_meta, 1)

        btn_pick = QPushButton("✓ 留片")
        btn_pick.setObjectName("SubtleActionBtn")
        btn_pick.setCheckable(True)
        btn_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick.clicked.connect(lambda checked, s=side: self._toggle_pick_side(s, checked))
        hdr.addWidget(btn_pick)

        btn_del = QPushButton("🗑 删除")
        btn_del.setObjectName("SubtleActionBtn")
        btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_del.setToolTip("将此照片（含配对 RAW）移入系统回收站")
        btn_del.clicked.connect(lambda _c=False, s=side: self._delete_side(s))
        hdr.addWidget(btn_del)

        if side == "right":
            btn_promote = QPushButton("设为基准 A")
            btn_promote.setObjectName("SubtleActionBtn")
            btn_promote.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_promote.clicked.connect(self.promote_right_to_left)
            hdr.addWidget(btn_promote)

            btn_prev_r = QPushButton("◀")
            btn_next_r = QPushButton("▶")
            for b in (btn_prev_r, btn_next_r):
                b.setObjectName("CompactIconBtn")
                b.setFixedSize(30, 28)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                hdr.addWidget(b)
            btn_prev_r.clicked.connect(lambda: self.step_right(-1))
            btn_next_r.clicked.connect(lambda: self.step_right(1))

        v.addLayout(hdr)

        canvas = _SyncedCompareCanvas()
        canvas.viewport_changed.connect(
            lambda z, nx, ny, fit, shift, s=side: self._on_canvas_viewport_changed(s, z, nx, ny, fit, shift)
        )
        v.addWidget(canvas, 1)

        if side == "left":
            self.left_canvas = canvas
            self.lbl_left_meta = lbl_meta
            self.btn_left_pick = btn_pick
            self.btn_left_del = btn_del
        else:
            self.right_canvas = canvas
            self.lbl_right_meta = lbl_meta
            self.btn_right_pick = btn_pick
            self.btn_right_del = btn_del

        return frame

    def _register_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(lambda: self.step_right(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(lambda: self.step_right(1))
        QShortcut(QKeySequence("1"), self).activated.connect(lambda: self.zoom_both(1.0))
        QShortcut(QKeySequence("2"), self).activated.connect(lambda: self.zoom_both(2.0))
        QShortcut(QKeySequence("0"), self).activated.connect(self.fit_both)

    def _stack_for_side(self, side: str) -> PhotoStack | None:
        idx = self._left_idx if side == "left" else self._right_idx
        if 0 <= idx < len(self.stacks):
            return self.stacks[idx]
        return None

    def _format_stack_meta(self, stack: PhotoStack | None, qimg: QImage | None = None) -> str:
        if stack is None:
            return "无照片"
        p = stack.primary
        bits = [p.file_name]
        if stack.pair_badge:
            bits.append(f"[{stack.pair_badge}]")
        if qimg is not None and not qimg.isNull():
            bits.append(f"{qimg.width()}×{qimg.height()}")
        if p.exif.focal_length_mm:
            bits.append(f"{p.exif.focal_length_mm:.0f}mm")
        if p.exif.aperture:
            bits.append(f"f/{p.exif.aperture}")
        if p.exif.shutter_speed:
            bits.append(f"{p.exif.shutter_speed}s")
        if p.exif.iso:
            bits.append(f"ISO {p.exif.iso}")
        return " · ".join(bits)

    def _load_side(self, side: str, *, preserve_view: bool = False) -> None:
        canvas = self.left_canvas if side == "left" else self.right_canvas
        lbl_meta = self.lbl_left_meta if side == "left" else self.lbl_right_meta
        btn_pick = self.btn_left_pick if side == "left" else self.btn_right_pick
        btn_del = self.btn_left_del if side == "left" else self.btn_right_del

        stack = self._stack_for_side(side)
        if stack is None:
            canvas.clear_image()
            lbl_meta.setText("暂无照片")
            btn_pick.setEnabled(False)
            btn_del.setEnabled(False)
            return

        btn_pick.setEnabled(True)
        btn_del.setEnabled(True)
        btn_pick.setChecked(stack.primary.pick_flag > 0)
        lbl_meta.setText(self._format_stack_meta(stack))

        path_str = stack.primary.file_path
        view_snap: tuple[float, float, float, bool] | None = None
        if preserve_view and self.btn_sync.isChecked():
            other = self.right_canvas if side == "left" else self.left_canvas
            onx, ony = other.current_norm_center()
            if side == "right":
                nx, ny = onx + self._sync_offset[0], ony + self._sync_offset[1]
            else:
                nx, ny = onx - self._sync_offset[0], ony - self._sync_offset[1]
            view_snap = (other.zoom_factor, nx, ny, other.is_fit_mode)

        if path_str in self._ram_cache:
            qimg = self._ram_cache[path_str]
            self._ram_cache.move_to_end(path_str)
            canvas.set_full_image(qimg, preserve_view=view_snap)
            lbl_meta.setText(self._format_stack_meta(stack, qimg))
            return

        relocated_thumb = relocate_thumbnail_path(stack.primary.thumbnail_path)
        if relocated_thumb is not None:
            pix = QPixmap(str(relocated_thumb))
            if not pix.isNull():
                canvas.set_placeholder_pixmap(pix)

        old_w = self._active_workers.get(side)
        if old_w is not None:
            old_w.cancel()

        self._req_ids[side] += 1
        req_id = self._req_ids[side]
        worker = HighResPreviewWorker(req_id, Path(path_str), max_edge=None, full_raw=False)
        worker.image_loaded.connect(
            lambda rid, fp, qimg, _w, _h, _fr, s=side, vs=view_snap: self._on_side_loaded(s, rid, fp, qimg, vs)
        )
        self._active_workers[side] = worker
        self._tracker.start(worker)

    def _on_side_loaded(
        self,
        side: str,
        req_id: int,
        file_path: str,
        qimg: QImage,
        view_snap: tuple[float, float, float, bool] | None,
    ) -> None:
        if req_id != self._req_ids.get(side):
            return
        stack = self._stack_for_side(side)
        if stack is None or stack.primary.file_path != file_path:
            return
        self._ram_cache[file_path] = qimg
        self._ram_cache.move_to_end(file_path)
        while len(self._ram_cache) > self._MAX_RAM_CACHE:
            self._ram_cache.popitem(last=False)

        canvas = self.left_canvas if side == "left" else self.right_canvas
        lbl_meta = self.lbl_left_meta if side == "left" else self.lbl_right_meta
        canvas.set_full_image(qimg, preserve_view=view_snap)
        lbl_meta.setText(self._format_stack_meta(stack, qimg))

    def _on_canvas_viewport_changed(
        self,
        source_side: str,
        zoom_factor: float,
        norm_x: float,
        norm_y: float,
        is_fit: bool,
        shift_independent: bool,
    ) -> None:
        self.lbl_zoom_status.setText("适应窗口" if is_fit else f"{zoom_factor * 100:.0f}%")
        if is_fit:
            self._sync_offset = (0.0, 0.0)

        if shift_independent:
            # Update relative alignment offset so future synced drags preserve bird-eye alignment
            lnx, lny = self.left_canvas.current_norm_center()
            rnx, rny = self.right_canvas.current_norm_center()
            self._sync_offset = (rnx - lnx, rny - lny)
            return

        if not self.btn_sync.isChecked():
            return

        if source_side == "left":
            target_nx = norm_x + self._sync_offset[0]
            target_ny = norm_y + self._sync_offset[1]
            self.right_canvas.apply_synced_view(zoom_factor, target_nx, target_ny, fit_mode=is_fit)
        else:
            target_nx = norm_x - self._sync_offset[0]
            target_ny = norm_y - self._sync_offset[1]
            self.left_canvas.apply_synced_view(zoom_factor, target_nx, target_ny, fit_mode=is_fit)

    def fit_both(self) -> None:
        self._sync_offset = (0.0, 0.0)
        self.left_canvas.fit_to_window(emit=False)
        self.right_canvas.fit_to_window(emit=False)
        self.lbl_zoom_status.setText("适应窗口")

    def zoom_both(self, target_zoom: float) -> None:
        self.left_canvas.set_zoom_level(target_zoom, emit=True)
        if not self.btn_sync.isChecked():
            self.right_canvas.set_zoom_level(target_zoom, emit=False)

    def reset_alignment(self) -> None:
        self._sync_offset = (0.0, 0.0)
        lnx, lny = self.left_canvas.current_norm_center()
        self.right_canvas.apply_synced_view(
            self.left_canvas.zoom_factor,
            lnx,
            lny,
            fit_mode=self.left_canvas.is_fit_mode,
        )

    def swap_sides(self) -> None:
        self._left_idx, self._right_idx = self._right_idx, self._left_idx
        self._sync_offset = (-self._sync_offset[0], -self._sync_offset[1])
        self._load_side("left", preserve_view=False)
        self._load_side("right", preserve_view=False)
        self._refresh_burst_labels()

    def promote_right_to_left(self) -> None:
        """Promote the right candidate to Left A and step Right B to the next burst photo."""
        if len(self.stacks) < 2:
            return
        self._left_idx = self._right_idx
        nxt = (self._right_idx + 1) % len(self.stacks)
        if nxt == self._left_idx and len(self.stacks) > 1:
            nxt = (nxt + 1) % len(self.stacks)
        self._right_idx = nxt
        self._load_side("left", preserve_view=True)
        self._load_side("right", preserve_view=True)
        self._refresh_burst_labels()

    def step_right(self, delta: int) -> None:
        if len(self.stacks) < 2:
            return
        nxt = (self._right_idx + delta) % len(self.stacks)
        if nxt == self._left_idx and len(self.stacks) > 2:
            nxt = (nxt + delta) % len(self.stacks)
        self._right_idx = nxt
        self._load_side("right", preserve_view=True)
        self._refresh_burst_labels()

    def _toggle_pick_side(self, side: str, checked: bool) -> None:
        stack = self._stack_for_side(side)
        if stack is None:
            return
        flag = 1 if checked else 0
        for m in stack.members:
            m.pick_flag = flag
        if self._on_pick_stack is not None:
            self._on_pick_stack(stack, flag)
            self.photos_modified.emit()

    def _release_handles(self) -> None:
        for side in ("left", "right"):
            w = self._active_workers.get(side)
            if w is not None:
                w.cancel()
        for w in list(self._tracker._active):
            if hasattr(w, "cancel"):
                w.cancel()
            w.wait(1000)

    def _delete_side(self, side: str) -> None:
        stack = self._stack_for_side(side)
        if stack is None or self._on_delete_stack is None:
            return
        self._release_handles()
        if not self._on_delete_stack(stack):
            return

        rm_idx = self._left_idx if side == "left" else self._right_idx
        self._ram_cache.pop(stack.primary.file_path, None)
        self.stacks.pop(rm_idx)
        self.photos_modified.emit()

        if len(self.stacks) == 0:
            self.accept()
            return

        # Adjust indices cleanly so the survivor stays visible and the deleted side advances
        if side == "left":
            if self._right_idx > rm_idx:
                self._right_idx -= 1
            self._left_idx = min(rm_idx, len(self.stacks) - 1)
            if len(self.stacks) >= 2 and self._left_idx == self._right_idx:
                self._left_idx = (self._right_idx + 1) % len(self.stacks)
        else:
            if self._left_idx > rm_idx:
                self._left_idx -= 1
            self._right_idx = min(rm_idx, len(self.stacks) - 1)
            if len(self.stacks) >= 2 and self._right_idx == self._left_idx:
                self._right_idx = (self._left_idx + 1) % len(self.stacks)

        self._populate_burst_strip()
        self._load_side("left", preserve_view=True)
        self._load_side("right", preserve_view=True)

    def _populate_burst_strip(self) -> None:
        self.burst_strip.setVisible(len(self.stacks) > 2)
        self.burst_strip.clear()
        for idx, st in enumerate(self.stacks):
            p = st.primary
            relocated_thumb = relocate_thumbnail_path(p.thumbnail_path)
            qimg = QImage(str(relocated_thumb)) if relocated_thumb is not None else None
            pix = render_photo_card_from_qimage(
                qimg,
                box_size=76,
                is_raw=p.is_raw,
                pair_badge=st.pair_badge,
                pick_flag=p.pick_flag,
                placeholder_text="…",
            )
            it = QListWidgetItem(QIcon(pix), self._burst_item_caption(idx, p.file_name))
            it.setData(Qt.ItemDataRole.UserRole, idx)
            self.burst_strip.addItem(it)

    def _burst_item_caption(self, idx: int, filename: str) -> str:
        prefix = ""
        if idx == self._left_idx:
            prefix = "[A] "
        elif idx == self._right_idx:
            prefix = "[B] "
        short = filename if len(filename) <= 11 else filename[:9] + "…"
        return f"{prefix}{short}"

    def _refresh_burst_labels(self) -> None:
        for idx in range(min(self.burst_strip.count(), len(self.stacks))):
            self.burst_strip.item(idx).setText(
                self._burst_item_caption(idx, self.stacks[idx].primary.file_name)
            )

    def _on_burst_item_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(idx, int) or not (0 <= idx < len(self.stacks)):
            return
        if idx == self._left_idx:
            return
        self._right_idx = idx
        self._load_side("right", preserve_view=True)
        self._refresh_burst_labels()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._release_handles()
        super().closeEvent(event)
