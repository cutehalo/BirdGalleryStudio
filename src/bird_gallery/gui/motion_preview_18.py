"""Branch Preview Motion Suite (18 Curated High-FPS Physical Interactions for BirdGalleryStudio).

Every effect is engineered for 60–144Hz monitors (adaptive PreciseTimer + nanosecond wall-clock dt
+ 0% idle CPU when settled + zero regression to 50,000+ virtualized photo grids) and gated behind
an explicit per-effect flag in `MOTION_18_FLAGS` so individual effects can be kept or dropped
surgically before merging into main.
"""

from __future__ import annotations

import math
import re

from PySide6.QtCore import (
    QElapsedTimer,
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QCheckBox,
    QColorDialog,
    QDialog,
    QFileDialog,
    QFontDialog,
    QInputDialog,
    QLabel,
    QListView,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QTableView,
    QTreeWidget,
    QWidget,
)

from bird_gallery.gui.motion import (
    SpringValue,
    _blend_qcolor,
    _consume_dt,
    _make_precise_timer,
    sync_timer_to_screen,
)
from bird_gallery.gui.theme import get_active_theme

# Toggle registry so the user can review all 16 remaining effects and cherry-pick which ones merge into main
MOTION_18_FLAGS: dict[str, bool] = {
    "04_elastic_marquee": True,
    "14_ai_crop_reticle": True,
    "21_tree_branch_reveal": True,
    "22_table_row_tracker": True,
    "25_modal_spring_pop": True,
    "30_liquid_toggle_switch": True,
    "31_animated_checkmark": True,
    "33_morphing_action_btn": True,
    "36_gentle_shake": True,
    "38_sonner_toast_stack": True,
    "40_spring_floating_dock": True,
    "42_fluid_ribbon_progress": True,
    "43_smart_morph_tooltip": True,
    "44_odometer_counter": True,
    "46_spring_species_scrubber": True,
    "47_radial_completion_ring": True,
}


def is_effect_enabled(key: str) -> bool:
    return bool(MOTION_18_FLAGS.get(key, False))


def _is_offscreen_platform() -> bool:
    try:
        return (QApplication.platformName() or "").lower() == "offscreen"
    except Exception:
        return False


# ==============================================================================
# #04 Elastic Marquee Drag-Select & Wave Checkmark Pop (Photo Grid)
# ==============================================================================

class _ElasticMarqueeOverlay(QWidget):
    """Mouse-transparent overlay parented to grid_list (immune to viewport()->scroll!)."""

    def __init__(self, grid_view: QListView, ctrl: "ElasticMarqueeGridController") -> None:
        super().__init__(grid_view)
        self._ctrl = ctrl
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._ctrl._paint(self, event.rect())


class ElasticMarqueeGridController(QObject):
    """Spring-trailing marquee selection box + persistent animated circular checkmark badges on selected cards.

    - Strictly O(visible_cards) during paint (safe for 50,000+ Ctrl+A photo libraries).
    - Newly selected visible cards pop in (0 -> 1.15 -> 1.0) with a brief accent ring pulse and STAY visible.
    - Deselected cards smoothly pop out (1.0 -> 0.0) over 120ms.
    - Timer stops immediately once animations settle (0% idle CPU while static checkmarks remain visible).
    """

    def __init__(self, grid_view: QListView, *, is_burst_row=None) -> None:
        super().__init__(grid_view)
        self._view = grid_view
        self._is_burst_row = is_burst_row
        self._overlay = _ElasticMarqueeOverlay(grid_view, self)
        self._dragging = False
        self._drag_origin = QPointF()
        self._mx = SpringValue(0.0, stiffness=400.0, damping=30.0)
        self._my = SpringValue(0.0, stiffness=400.0, damping=30.0)
        self._box_alpha = SpringValue(0.0, stiffness=320.0, damping=26.0)
        self._entering: dict[int, float] = {}  # row -> elapsed_s (0..0.24)
        self._exiting: dict[int, float] = {}   # row -> elapsed_s (0..0.13)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

        vp = grid_view.viewport()
        if vp is not None:
            vp.installEventFilter(self)
        vsb = grid_view.verticalScrollBar()
        if vsb is not None:
            vsb.valueChanged.connect(self._on_view_changed)
        sel = grid_view.selectionModel()
        if sel is not None:
            sel.selectionChanged.connect(self._on_selection_changed)
        model = grid_view.model()
        if model is not None:
            model.modelReset.connect(self._on_model_reset)
            model.layoutChanged.connect(self._on_view_changed)
            model.rowsInserted.connect(self._on_view_changed)
            model.rowsRemoved.connect(self._on_view_changed)

    def _has_selected_cards(self) -> bool:
        sel = self._view.selectionModel()
        return bool(sel is not None and sel.hasSelection())

    def _sync_overlay_geometry(self) -> None:
        vp = self._view.viewport()
        if vp is None:
            return
        geo = vp.geometry()
        if self._overlay.geometry() != geo:
            self._overlay.setGeometry(geo)

    def _sync_overlay_visibility(self) -> None:
        if not is_effect_enabled("04_elastic_marquee"):
            self._overlay.setVisible(False)
            return
        need_show = (
            self._has_selected_cards()
            or self._dragging
            or self._box_alpha.value > 0.02
            or bool(self._entering)
            or bool(self._exiting)
        )
        if need_show:
            self._sync_overlay_geometry()
            if not self._overlay.isVisible():
                self._overlay.setVisible(True)
                # Keep overlay strictly above viewport but BELOW SelectionFloatingDock / SpeciesScrubber
                self._overlay.lower()
                vp = self._view.viewport()
                if vp is not None:
                    vp.stackUnder(self._overlay)
            self._overlay.update()
        else:
            self._overlay.setVisible(False)

    def _ensure_running(self) -> None:
        self._sync_overlay_visibility()
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._view)
            self._clock.start()
            self._timer.start()

    def _on_model_reset(self) -> None:
        self._entering.clear()
        self._exiting.clear()
        self._sync_overlay_visibility()

    def _on_view_changed(self, *_args) -> None:
        if self._overlay.isVisible():
            self._sync_overlay_geometry()
            self._overlay.update()

    def _visible_bounds(self) -> tuple[int, int]:
        if hasattr(self._view, "visible_row_range"):
            return self._view.visible_row_range()
        m = self._view.model()
        total = m.rowCount() if m is not None else 0
        return (0, max(-1, total - 1))

    def _on_selection_changed(self, selected, deselected) -> None:
        if not is_effect_enabled("04_elastic_marquee"):
            return
        vp = self._view.viewport()
        if vp is None:
            return
        vp_r = vp.rect()
        animate_now = self._view.isVisible()
        if animate_now:
            added = 0
            for idx in selected.indexes():
                if added >= 28:
                    break
                if idx.isValid() and self._view.visualRect(idx).intersects(vp_r):
                    r = idx.row()
                    self._exiting.pop(r, None)
                    self._entering[r] = 0.0
                    added += 1
            removed = 0
            for idx in deselected.indexes():
                if removed >= 28:
                    break
                if idx.isValid() and self._view.visualRect(idx).intersects(vp_r):
                    r = idx.row()
                    self._entering.pop(r, None)
                    self._exiting[r] = 0.0
                    removed += 1
            if added > 0 or removed > 0:
                self._ensure_running()
                return
        self._sync_overlay_visibility()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("04_elastic_marquee"):
            return False
        try:
            vp = self._view.viewport() if self._view is not None else None
        except RuntimeError:
            return False
        if vp is None or watched is not vp:
            return False
        et = event.type()
        if et in (QEvent.Type.Resize, QEvent.Type.Show):
            self._sync_overlay_geometry()
            if self._overlay.isVisible():
                self._overlay.update()
        elif et == QEvent.Type.MouseButtonPress and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            idx = self._view.indexAt(pos.toPoint())
            self._drag_origin = QPointF(pos)
            self._mx.snap(pos.x())
            self._my.snap(pos.y())
            self._dragging = not idx.isValid()
        elif et == QEvent.Type.MouseMove and (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            if not self._dragging and (pos - self._drag_origin).manhattanLength() > 14.0:
                self._dragging = True
            if self._dragging:
                self._mx.set_target(pos.x())
                self._my.set_target(pos.y())
                self._box_alpha.set_target(1.0)
                self._ensure_running()
        elif et in (QEvent.Type.MouseButtonRelease, QEvent.Type.Leave):
            if self._dragging or self._box_alpha.target > 0.0:
                self._dragging = False
                self._box_alpha.set_target(0.0)
                self._ensure_running()
        return False

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = False
        active |= self._mx.step(dt)
        active |= self._my.step(dt)
        active |= self._box_alpha.step(dt)

        if self._entering:
            next_ent: dict[int, float] = {}
            for r, t in self._entering.items():
                nt = t + dt
                if nt < 0.24:
                    next_ent[r] = nt
            self._entering = next_ent
            if next_ent:
                active = True

        if self._exiting:
            next_ext: dict[int, float] = {}
            for r, t in self._exiting.items():
                nt = t + dt
                if nt < 0.13:
                    next_ext[r] = nt
            self._exiting = next_ext
            if next_ext:
                active = True

        self._overlay.update()
        if not active:
            self._timer.stop()
            self._sync_overlay_visibility()

    def _badge_center(self, vr: QRect, row: int) -> tuple[float, float]:
        # Avoid overlapping the top-right clickable burst pill on burst-stacked cards
        is_burst = False
        if self._is_burst_row is not None:
            try:
                is_burst = bool(self._is_burst_row(row))
            except Exception:
                is_burst = False
        cx = float(vr.left()) + 18.0 if is_burst else float(vr.right()) - 18.0
        cy = float(vr.top()) + 18.0
        return cx, cy

    def _draw_check_badge(
        self,
        painter: QPainter,
        vr: QRect,
        row: int,
        tok,
        *,
        sc: float,
        alpha: float,
        pulse_t: float | None = None,
    ) -> None:
        if alpha <= 0.02 or sc <= 0.08:
            return
        if pulse_t is not None and pulse_t < 1.0:
            ring_c = QColor(tok.primary)
            ring_c.setAlpha(int(round((1.0 - pulse_t) * 185)))
            expand = math.sin(pulse_t * math.pi) * 3.0
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ring_c, 1.8))
            painter.drawRoundedRect(
                QRectF(vr).adjusted(4.0 - expand, 3.0 - expand, -4.0 + expand, -3.0 + expand),
                10.0,
                10.0,
            )

        rad = max(2.0, 9.5 * sc)
        cx, cy = self._badge_center(vr, row)
        bg = QColor(tok.primary)
        bg.setAlpha(int(round(alpha * 242)))
        bd = QColor("#FFFFFF")
        bd.setAlpha(int(round(alpha * 238)))
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.5))
        painter.drawEllipse(QPointF(cx, cy), rad, rad)
        if sc > 0.42:
            chk_c = QColor(tok.on_primary)
            chk_c.setAlpha(int(round(alpha * 255)))
            pen = QPen(chk_c, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            s = min(1.0, sc)
            painter.drawPolyline([
                QPointF(cx - 3.6 * s, cy + 0.2 * s),
                QPointF(cx - 0.8 * s, cy + 3.0 * s),
                QPointF(cx + 4.0 * s, cy - 2.8 * s),
            ])

    def _paint(self, widget: QWidget, clip_rect: QRect) -> None:
        tok = get_active_theme()
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        model = self._view.model()
        sel = self._view.selectionModel()
        if model is not None and sel is not None:
            first_row, last_row = self._visible_bounds()
            total = model.rowCount()
            if total > 0 and last_row >= first_row:
                lo = max(0, first_row - 4)
                hi = min(total - 1, last_row + 4)
                # 1. Persistent checkmarks on ALL currently selected visible cards (with spring pop-in on newly selected)
                if sel.hasSelection():
                    for row in range(lo, hi + 1):
                        idx = model.index(row, 0)
                        if not sel.isSelected(idx):
                            continue
                        vr = self._view.visualRect(idx)
                        if vr.isEmpty() or not vr.adjusted(-8, -8, 8, 8).intersects(clip_rect):
                            continue
                        ent = self._entering.get(row)
                        if ent is not None:
                            k = max(0.0, min(1.0, ent / 0.24))
                            sc = 1.0 + 2.0 * ((k - 1.0) ** 3) + 1.0 * ((k - 1.0) ** 2)
                            al = min(1.0, k * 2.8)
                            self._draw_check_badge(painter, vr, row, tok, sc=sc, alpha=al, pulse_t=k)
                        else:
                            # Settled selected card: persistent crisp checkmark at 0% CPU!
                            self._draw_check_badge(painter, vr, row, tok, sc=1.0, alpha=1.0, pulse_t=None)

                # 2. Smooth pop-out animation on just-deselected visible cards
                if self._exiting:
                    for row, elapsed in self._exiting.items():
                        if not (0 <= row < total):
                            continue
                        idx = model.index(row, 0)
                        if sel.isSelected(idx):
                            continue
                        vr = self._view.visualRect(idx)
                        if vr.isEmpty() or not vr.adjusted(-8, -8, 8, 8).intersects(clip_rect):
                            continue
                        k = max(0.0, min(1.0, elapsed / 0.13))
                        self._draw_check_badge(painter, vr, row, tok, sc=1.0 - 0.55 * k, alpha=1.0 - k, pulse_t=None)

        # 3. Elastic spring-trailing translucent marquee box
        ba = max(0.0, min(1.0, self._box_alpha.value))
        if ba > 0.02:
            box = QRectF(self._drag_origin, QPointF(self._mx.value, self._my.value)).normalized()
            if box.width() > 3.0 or box.height() > 3.0:
                fill = QColor(tok.primary)
                fill.setAlpha(int(round(ba * (42 if tok.is_dark else 32))))
                bd = QColor(tok.primary)
                bd.setAlpha(int(round(ba * 215)))
                painter.setBrush(fill)
                painter.setPen(QPen(bd, 1.5))
                painter.drawRoundedRect(box, 6.0, 6.0)


# ==============================================================================
# #14 Camera-Style Smart AI Crop Reticle Lock-On (Loupe AI Crop Mode)
# ==============================================================================

class _CameraReticleOverlay(QWidget):
    def __init__(self, viewport: QWidget, ctrl: "CameraReticleCropController") -> None:
        super().__init__(viewport)
        self._ctrl = ctrl
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._ctrl._paint(self)


class CameraReticleCropController(QObject):
    """Minimalist camera corner-bracket reticle + outer dim mask + rule-of-thirds + lock-on spring."""

    def __init__(self, graphics_view) -> None:
        super().__init__(graphics_view)
        self._view = graphics_view
        vp = graphics_view.viewport()
        self._overlay = _CameraReticleOverlay(vp, self)
        self._scale = SpringValue(1.0, stiffness=380.0, damping=26.0)
        self._lock_flash = 0.0
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        if vp is not None:
            vp.installEventFilter(self)

    def trigger_lock_pulse(self) -> None:
        if not is_effect_enabled("14_ai_crop_reticle"):
            return
        self._scale.snap(1.12)
        self._scale.set_target(1.0)
        self._lock_flash = 1.0
        self.sync_visibility()
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._view)
            self._clock.start()
            self._timer.start()

    def sync_visibility(self) -> None:
        if not is_effect_enabled("14_ai_crop_reticle"):
            self._overlay.setVisible(False)
            return
        box = getattr(self._view, "_crop_box_norm", None)
        vp = self._view.viewport()
        if box is None or vp is None:
            self._timer.stop()
            self._overlay.setVisible(False)
            return
        if self._overlay.geometry() != vp.rect():
            self._overlay.setGeometry(vp.rect())
        if not self._overlay.isVisible():
            self._overlay.setVisible(True)
            self._overlay.raise_()
        self._overlay.update()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        et = event.type()
        if et in (QEvent.Type.Resize, QEvent.Type.Paint) and self._overlay.isVisible():
            vp = self._view.viewport()
            if vp is not None and self._overlay.geometry() != vp.rect():
                self._overlay.setGeometry(vp.rect())
        return False

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._scale.step(dt)
        if self._lock_flash > 0.0:
            self._lock_flash = max(0.0, self._lock_flash - dt * 3.0)
            active = True
        self._overlay.update()
        if not active:
            self._timer.stop()

    def _paint(self, widget: QWidget) -> None:
        box = getattr(self._view, "_crop_box_norm", None)
        if box is None:
            return
        bounds = self._view._image_scene_rect()
        if bounds.width() <= 1.0 or bounds.height() <= 1.0:
            return
        nx1, ny1, nx2, ny2 = box
        tl_s = QPointF(bounds.left() + min(nx1, nx2) * bounds.width(), bounds.top() + min(ny1, ny2) * bounds.height())
        br_s = QPointF(bounds.left() + max(nx1, nx2) * bounds.width(), bounds.top() + max(ny1, ny2) * bounds.height())
        tl_v = QPointF(self._view.mapFromScene(tl_s))
        br_v = QPointF(self._view.mapFromScene(br_s))
        img_tl = QPointF(self._view.mapFromScene(bounds.topLeft()))
        img_br = QPointF(self._view.mapFromScene(bounds.bottomRight()))
        img_r = QRectF(img_tl, img_br).normalized().intersected(QRectF(widget.rect()))

        raw_crop = QRectF(tl_v, br_v).normalized()
        if raw_crop.width() < 4.0 or raw_crop.height() < 4.0:
            return
        sc = max(0.95, min(1.20, self._scale.value))
        w = raw_crop.width() * sc
        h = raw_crop.height() * sc
        crop = QRectF(raw_crop.center().x() - w * 0.5, raw_crop.center().y() - h * 0.5, w, h)

        tok = get_active_theme()
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Clean outer dimming mask strictly over photo bounds
        outer = QPainterPath()
        outer.addRect(img_r)
        hole = QPainterPath()
        hole.addRoundedRect(crop, 4.0, 4.0)
        painter.fillPath(outer.subtracted(hole), QColor(8, 12, 16, 108))

        # Rule-of-thirds hairlines inside crop box
        painter.setPen(QPen(QColor(255, 255, 255, 68), 0.9))
        for k in (1.0 / 3.0, 2.0 / 3.0):
            painter.drawLine(QPointF(crop.left() + crop.width() * k, crop.top()), QPointF(crop.left() + crop.width() * k, crop.bottom()))
            painter.drawLine(QPointF(crop.left(), crop.top() + crop.height() * k), QPointF(crop.right(), crop.top() + crop.height() * k))

        # 4 minimalist camera corner brackets
        accent = _blend_qcolor(QColor(tok.selection_ring or tok.primary), QColor("#34D399"), self._lock_flash)
        painter.setPen(QPen(accent, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(crop, 3.0, 3.0)

        pen = QPen(accent, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        bl = max(8.0, min(18.0, min(crop.width(), crop.height()) * 0.28))
        for (px, py, sx, sy) in (
            (crop.left(), crop.top(), 1, 1),
            (crop.right(), crop.top(), -1, 1),
            (crop.left(), crop.bottom(), 1, -1),
            (crop.right(), crop.bottom(), -1, -1),
        ):
            painter.drawLine(QPointF(px, py), QPointF(px + sx * bl, py))
            painter.drawLine(QPointF(px, py), QPointF(px, py + sy * bl))


# ==============================================================================
# #21 Smooth Tree Branch Chevron Rotation & Staggered Reveal
# ==============================================================================

class SmoothTreeBranchController(QObject):
    """Smooth 0deg<->90deg rotating tree branch chevrons + animated expand/collapse."""

    def __init__(self, tree: QTreeWidget) -> None:
        super().__init__(tree)
        self._tree = tree
        if is_effect_enabled("21_tree_branch_reveal"):
            tree.setAnimated(True)
        self._springs: dict[QPersistentModelIndex, SpringValue] = {}
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        tree.expanded.connect(self._on_expanded)
        tree.collapsed.connect(self._on_collapsed)

    def _animate_idx(self, index: QModelIndex, target_deg: float) -> None:
        if not is_effect_enabled("21_tree_branch_reveal") or not index.isValid():
            return
        pidx = QPersistentModelIndex(index)
        sp = self._springs.get(pidx)
        if sp is None:
            start = 0.0 if target_deg > 45.0 else 90.0
            sp = SpringValue(start, stiffness=380.0, damping=28.0)
            self._springs[pidx] = sp
        sp.set_target(target_deg)
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._tree)
            self._clock.start()
            self._timer.start()

    def _on_expanded(self, index: QModelIndex) -> None:
        self._animate_idx(index, 90.0)

    def _on_collapsed(self, index: QModelIndex) -> None:
        self._animate_idx(index, 0.0)

    def chevron_angle_for(self, index: QModelIndex, is_expanded: bool) -> float:
        pidx = QPersistentModelIndex(index)
        sp = self._springs.get(pidx)
        if sp is not None:
            return max(0.0, min(90.0, sp.value))
        return 90.0 if is_expanded else 0.0

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        vp = self._tree.viewport()
        alive: dict[QPersistentModelIndex, SpringValue] = {}
        dirty = QRect()
        for pidx, sp in list(self._springs.items()):
            if not pidx.isValid():
                continue
            moving = sp.step(dt)
            r = self._tree.visualRect(QModelIndex(pidx))
            if not r.isEmpty():
                dirty = dirty.united(QRect(0, r.top() - 2, max(40, r.left() + 24), r.height() + 4))
            if moving:
                alive[pidx] = sp
        self._springs = alive
        if vp is not None and not dirty.isEmpty():
            vp.update(dirty.intersected(vp.rect()))
        if not self._springs:
            self._timer.stop()


def attach_smooth_tree_branch(tree: QTreeWidget) -> SmoothTreeBranchController:
    existing = getattr(tree, "_smooth_branch_ctrl", None)
    if isinstance(existing, SmoothTreeBranchController):
        return existing
    ctrl = SmoothTreeBranchController(tree)
    setattr(tree, "_smooth_branch_ctrl", ctrl)
    return ctrl


# ==============================================================================
# #22 Fluid Table Row Hover Tracker (All Modern Tables)
# ==============================================================================

class _FluidTableHoverOverlay(QWidget):
    def __init__(self, viewport: QWidget, ctrl: "FluidTableRowTracker") -> None:
        super().__init__(viewport)
        self._ctrl = ctrl
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._ctrl._paint(self, event.rect())


class FluidTableRowTracker(QObject):
    """Smooth spring-gliding subtle row tint + 3px left accent hairline across table rows (0% idle CPU)."""

    def __init__(self, table: QTableView) -> None:
        super().__init__(table)
        self._table = table
        table.setMouseTracking(True)
        vp = table.viewport()
        self._overlay = _FluidTableHoverOverlay(vp, self) if vp is not None else None
        self._y = SpringValue(0.0, stiffness=440.0, damping=33.0)
        self._h = SpringValue(32.0, stiffness=440.0, damping=33.0)
        self._alpha = SpringValue(0.0, stiffness=300.0, damping=26.0)
        self._last_dirty: QRect | None = None
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

        if vp is not None:
            vp.setMouseTracking(True)
            vp.installEventFilter(self)
        vsb = table.verticalScrollBar()
        if vsb is not None:
            vsb.valueChanged.connect(self._on_scroll)

    def _on_scroll(self, *_args) -> None:
        self._alpha.snap(0.0)
        self._timer.stop()
        if self._overlay is not None:
            self._overlay.setVisible(False)

    def _ensure_running(self) -> None:
        vp = self._table.viewport()
        if self._overlay is None or vp is None:
            return
        if self._overlay.geometry() != vp.rect():
            self._overlay.setGeometry(vp.rect())
        if not self._overlay.isVisible():
            self._overlay.setVisible(True)
            self._overlay.raise_()
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._table)
            self._clock.start()
            self._timer.start()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("22_table_row_tracker"):
            return False
        try:
            vp = self._table.viewport() if self._table is not None else None
        except RuntimeError:
            return False
        if vp is None or watched is not vp:
            return False
        et = event.type()
        if et == QEvent.Type.Resize and self._overlay is not None:
            self._overlay.setGeometry(vp.rect())
        elif et == QEvent.Type.MouseMove:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            idx = self._table.indexAt(pos)
            if idx.isValid():
                vr = self._table.visualRect(idx)
                if not vr.isEmpty():
                    ty = float(vr.top())
                    th = float(max(22, vr.height()))
                    if self._alpha.value < 0.05:
                        self._y.snap(ty)
                        self._h.snap(th)
                    else:
                        self._y.set_target(ty)
                        self._h.set_target(th)
                    self._alpha.set_target(1.0)
                    self._ensure_running()
                    return False
            if self._alpha.target > 0.0:
                self._alpha.set_target(0.0)
                self._ensure_running()
        elif et == QEvent.Type.Leave:
            if self._alpha.target > 0.0 or self._alpha.value > 0.02:
                self._alpha.set_target(0.0)
                self._ensure_running()
        return False

    def _tick(self) -> None:
        if self._overlay is None:
            self._timer.stop()
            return
        dt = _consume_dt(self._clock)
        prev = self._last_dirty
        active = self._y.step(dt) | self._h.step(dt) | self._alpha.step(dt)
        cur = QRect(0, int(self._y.value) - 4, max(1, self._overlay.width()), int(self._h.value) + 8)
        self._last_dirty = cur
        dirty = cur if prev is None else prev.united(cur)
        clipped = dirty.intersected(self._overlay.rect())
        if not clipped.isEmpty():
            self._overlay.update(clipped)
        if not active:
            self._timer.stop()
            if self._alpha.value <= 0.02:
                self._overlay.setVisible(False)

    def _paint(self, widget: QWidget, clip_rect: QRect) -> None:
        al = max(0.0, min(1.0, self._alpha.value))
        if al <= 0.02:
            return
        tok = get_active_theme()
        band = QRectF(0.0, self._y.value, float(widget.width()), max(20.0, self._h.value))
        if not band.toAlignedRect().intersects(clip_rect):
            return
        painter = QPainter(widget)
        tint = QColor(tok.primary)
        tint.setAlpha(int(round(al * (28 if tok.is_dark else 20))))
        painter.fillRect(band, tint)
        bar = QColor(tok.primary)
        bar.setAlpha(int(round(al * 225)))
        painter.fillRect(QRectF(0.0, band.top() + 4.0, 3.0, max(10.0, band.height() - 8.0)), bar)


def install_fluid_table_row_tracker(table: QTableView) -> FluidTableRowTracker:
    existing = getattr(table, "_fluid_row_tracker", None)
    if isinstance(existing, FluidTableRowTracker):
        return existing
    ctrl = FluidTableRowTracker(table)
    setattr(table, "_fluid_row_tracker", ctrl)
    return ctrl


# ==============================================================================
# #25 Global Centered Modal Dialog Spring Pop-In
# ==============================================================================

class _DialogSpringPopper(QObject):
    """Per-dialog lightweight 145ms spring rise + native DWM opacity fade-in."""

    def __init__(self, dialog: QDialog) -> None:
        super().__init__(dialog)
        self._dlg = dialog
        self._target_pos = dialog.pos()
        self._dy = SpringValue(12.0, stiffness=380.0, damping=29.0)
        self._alpha = SpringValue(0.12, stiffness=340.0, damping=27.0)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

    def start(self) -> None:
        self._timer.stop()
        self._target_pos = QPoint(self._dlg.pos())
        self._dy.snap(12.0)
        self._dy.set_target(0.0)
        self._alpha.snap(0.12)
        self._alpha.set_target(1.0)
        self._dlg.move(self._target_pos.x(), self._target_pos.y() + 12)
        self._dlg.setWindowOpacity(0.12)
        sync_timer_to_screen(self._timer, self._dlg)
        self._clock.start()
        self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        try:
            self._dlg.setWindowOpacity(1.0)
        except RuntimeError:
            pass

    def _tick(self) -> None:
        try:
            if not self._dlg.isVisible():
                self.stop()
                return
            dt = _consume_dt(self._clock)
            active = self._dy.step(dt) | self._alpha.step(dt)
            self._dlg.move(self._target_pos.x(), self._target_pos.y() + int(round(self._dy.value)))
            self._dlg.setWindowOpacity(max(0.0, min(1.0, self._alpha.value)))
            if not active:
                self._timer.stop()
                self._dlg.move(self._target_pos)
                self._dlg.setWindowOpacity(1.0)
        except RuntimeError:
            self._timer.stop()


class _GlobalDialogSpringPopFilter(QObject):
    """Auto-applies macOS-style spring pop-in to standard app QDialogs (skips Popups & native OS dialogs)."""

    _SKIP_TYPES = (QFileDialog, QMessageBox, QColorDialog, QInputDialog, QFontDialog)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("25_modal_spring_pop") or _is_offscreen_platform():
            return False
        if not isinstance(watched, QDialog) or isinstance(watched, self._SKIP_TYPES):
            return False
        if watched.objectName() == "CommandPaletteDialog" or bool(watched.windowFlags() & Qt.WindowType.Popup):
            return False
        et = event.type()
        if et == QEvent.Type.Show and not event.spontaneous():
            popper = getattr(watched, "_spring_popper", None)
            if not isinstance(popper, _DialogSpringPopper):
                popper = _DialogSpringPopper(watched)
                setattr(watched, "_spring_popper", popper)
            QTimer.singleShot(0, popper.start)
        elif et in (QEvent.Type.Hide, QEvent.Type.Close):
            popper = getattr(watched, "_spring_popper", None)
            if isinstance(popper, _DialogSpringPopper):
                popper.stop()
        return False


def install_global_dialog_spring_pop(app: QApplication) -> _GlobalDialogSpringPopFilter:
    existing = getattr(app, "_global_dialog_spring_filter", None)
    if isinstance(existing, _GlobalDialogSpringPopFilter):
        return existing
    flt = _GlobalDialogSpringPopFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_global_dialog_spring_filter", flt)
    return flt


# ==============================================================================
# #30 Liquid Tactile Spring Toggle Switch (Settings & Sync Switches)
# ==============================================================================

class LiquidToggleButton(QPushButton):
    """Drop-in checkable QPushButton painting an iOS/macOS liquid spring pill switch.

    Preserves `.isChecked()`, `.setChecked()`, `.toggled`, `.click()`, and `.text()` ("✓ 已开启"/"已关闭")
    for 100% compatibility with existing tests and SettingsDialog logic.
    """

    def __init__(self, initial: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingToggleBtn")
        self.setCheckable(True)
        self.setChecked(bool(initial))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(96, 28)
        self._pos = SpringValue(1.0 if initial else 0.0, stiffness=390.0, damping=26.0)
        self._squish = SpringValue(0.0, stiffness=520.0, damping=28.0)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        self._sync_text(bool(initial))
        self.toggled.connect(self._on_toggled)

    def _sync_text(self, checked: bool) -> None:
        self.setText("✓ 已开启" if checked else "已关闭")

    def _ensure_running(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def _on_toggled(self, checked: bool) -> None:
        self._sync_text(checked)
        self._pos.set_target(1.0 if checked else 0.0)
        if self.isVisible():
            self._ensure_running()
        else:
            self._pos.snap(1.0 if checked else 0.0)
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if is_effect_enabled("30_liquid_toggle_switch"):
            self._squish.set_target(1.0)
            self._ensure_running()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if is_effect_enabled("30_liquid_toggle_switch"):
            self._squish.set_target(0.0)
            self._ensure_running()
        super().mouseReleaseEvent(event)

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._pos.step(dt) | self._squish.step(dt)
        self.update()
        if not active:
            self._timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not is_effect_enabled("30_liquid_toggle_switch"):
            super().paintEvent(event)
            return
        tok = get_active_theme()
        p = max(0.0, min(1.0, self._pos.value))
        sq = max(0.0, min(1.0, self._squish.value))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        sw = QRectF(2.0, (self.height() - 24.0) * 0.5, 44.0, 24.0)
        track_col = _blend_qcolor(QColor(tok.border_card), QColor(tok.primary), p)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_col)
        painter.drawRoundedRect(sw, 12.0, 12.0)

        knob_h = 18.0
        knob_w = 18.0 + sq * 5.5 + min(4.0, abs(self._pos.velocity) * 0.45)
        travel = sw.width() - 6.0 - knob_w
        kx = sw.left() + 3.0 + travel * p
        kr = QRectF(kx, sw.center().y() - knob_h * 0.5, knob_w, knob_h)
        painter.setBrush(QColor(0, 0, 0, 36))
        painter.drawRoundedRect(kr.translated(0.0, 1.2), 9.0, 9.0)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(kr, 9.0, 9.0)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.DemiBold if self.isChecked() else QFont.Weight.Normal)
        painter.setFont(f)
        painter.setPen(QColor(tok.primary if self.isChecked() else tok.text_muted))
        painter.drawText(QRectF(sw.right() + 7.0, 0.0, self.width() - sw.right() - 7.0, float(self.height())), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "已开启" if self.isChecked() else "已关闭")


class LiquidToggleCheckBox(QCheckBox):
    """Drop-in QCheckBox painting an inline liquid pill toggle switch + text (for Exposure AI sync etc.)."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setProperty("_is_liquid_toggle", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = SpringValue(1.0 if self.isChecked() else 0.0, stiffness=390.0, damping=26.0)
        self._squish = SpringValue(0.0, stiffness=520.0, damping=28.0)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        self.toggled.connect(self._on_toggled)

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        fm = QFontMetrics(self.font())
        return QSize(max(base.width(), fm.horizontalAdvance(self.text()) + 50), max(24, base.height()))

    def _ensure_running(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def _on_toggled(self, checked: bool) -> None:
        self._pos.set_target(1.0 if checked else 0.0)
        if self.isVisible():
            self._ensure_running()
        else:
            self._pos.snap(1.0 if checked else 0.0)
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._squish.set_target(1.0)
        self._ensure_running()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._squish.set_target(0.0)
        self._ensure_running()
        super().mouseReleaseEvent(event)

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._pos.step(dt) | self._squish.step(dt)
        self.update()
        if not active:
            self._timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not is_effect_enabled("30_liquid_toggle_switch"):
            super().paintEvent(event)
            return
        tok = get_active_theme()
        p = max(0.0, min(1.0, self._pos.value))
        sq = max(0.0, min(1.0, self._squish.value))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        sw = QRectF(1.0, (self.height() - 20.0) * 0.5, 36.0, 20.0)
        track_col = _blend_qcolor(QColor(tok.border_card), QColor(tok.primary), p)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_col)
        painter.drawRoundedRect(sw, 10.0, 10.0)

        knob_h = 14.5
        knob_w = 14.5 + sq * 4.5 + min(3.5, abs(self._pos.velocity) * 0.35)
        travel = sw.width() - 5.5 - knob_w
        kx = sw.left() + 2.75 + travel * p
        kr = QRectF(kx, sw.center().y() - knob_h * 0.5, knob_w, knob_h)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(kr, 7.25, 7.25)

        painter.setFont(self.font())
        painter.setPen(QColor(tok.text_primary if self.isEnabled() else tok.text_disabled))
        painter.drawText(QRectF(sw.right() + 8.0, 0.0, max(10.0, self.width() - sw.right() - 8.0), float(self.height())), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


# ==============================================================================
# #31 Global Progressive Vector Checkmark Stroke Animation (All QCheckBoxes)
# ==============================================================================

class _CheckmarkStrokeOverlay(QWidget):
    """Tiny self-hiding overlay painting a 145ms progressive vector checkmark draw over a QCheckBox."""

    def __init__(self, chk: QCheckBox) -> None:
        super().__init__(chk)
        self._chk = chk
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)
        self._t = 1.0
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        self._ind_rect = QRect(0, 0, 18, 18)

    def trigger(self) -> None:
        opt = QStyleOptionButton()
        self._chk.initStyleOption(opt)
        st = self._chk.style()
        ind = st.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self._chk) if st is not None else QRect(0, (self._chk.height() - 16) // 2, 16, 16)
        if ind.width() < 8 or ind.height() < 8:
            ind = QRect(0, max(0, (self._chk.height() - 16) // 2), 16, 16)
        self._ind_rect = ind
        self.setGeometry(ind.adjusted(-3, -3, 3, 3))
        self._t = 0.0
        self.setVisible(True)
        self.raise_()
        sync_timer_to_screen(self._timer, self._chk)
        self._clock.start()
        self._timer.start()
        self.update()

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        self._t = min(1.0, self._t + dt / 0.165)
        self.update()
        if self._t >= 1.0:
            self._timer.stop()
            self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = max(0.0, min(1.0, self._t))
        if t >= 1.0:
            return
        tok = get_active_theme()
        e = 1.0 - (1.0 - t) ** 3
        pop = 0.86 + 0.14 * (1.0 + 1.4 * ((t - 1.0) ** 3) + 0.7 * ((t - 1.0) ** 2))
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        bw = float(self._ind_rect.width()) * pop
        bh = float(self._ind_rect.height()) * pop
        br = QRectF(cx - bw * 0.5, cy - bh * 0.5, bw, bh)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(tok.primary))
        painter.setPen(QPen(QColor(tok.primary), 1.2))
        painter.drawRoundedRect(br, 4.5, 4.5)

        p0 = QPointF(cx - bw * 0.24, cy + bh * 0.02)
        p1 = QPointF(cx - bw * 0.05, cy + bh * 0.21)
        p2 = QPointF(cx + bw * 0.27, cy - bh * 0.19)
        pen = QPen(QColor(tok.on_primary), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if e <= 0.42:
            k = e / 0.42
            painter.drawLine(p0, QPointF(p0.x() + (p1.x() - p0.x()) * k, p0.y() + (p1.y() - p0.y()) * k))
        else:
            k = (e - 0.42) / 0.58
            painter.drawLine(p0, p1)
            painter.drawLine(p1, QPointF(p1.x() + (p2.x() - p1.x()) * k, p1.y() + (p2.y() - p1.y()) * k))


class _GlobalAnimatedCheckmarkFilter(QObject):
    """Auto-wires progressive vector checkmark draw onto every standard QCheckBox on click/toggle."""

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("31_animated_checkmark"):
            return False
        if isinstance(watched, QCheckBox) and not watched.property("_is_liquid_toggle"):
            if event.type() == QEvent.Type.MouseButtonRelease and watched.isVisible():
                # Defer 0ms so Qt has already toggled isChecked()
                QTimer.singleShot(0, lambda w=watched: self._maybe_trigger(w))
        return False

    @staticmethod
    def _maybe_trigger(chk: QCheckBox) -> None:
        try:
            if not chk.isVisible() or not chk.isChecked():
                return
            ov = getattr(chk, "_checkmark_stroke_overlay", None)
            if not isinstance(ov, _CheckmarkStrokeOverlay):
                ov = _CheckmarkStrokeOverlay(chk)
                setattr(chk, "_checkmark_stroke_overlay", ov)
            ov.trigger()
        except RuntimeError:
            pass


def install_global_animated_checkmarks(app: QApplication) -> _GlobalAnimatedCheckmarkFilter:
    existing = getattr(app, "_global_checkmark_filter", None)
    if isinstance(existing, _GlobalAnimatedCheckmarkFilter):
        return existing
    flt = _GlobalAnimatedCheckmarkFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_global_checkmark_filter", flt)
    return flt


# ==============================================================================
# #33 Morphing Async Action Button State Overlay (Loading Spinner -> Emerald Done)
# ==============================================================================

class _MorphingButtonOverlay(QWidget):
    def __init__(self, btn: QPushButton, ctrl: "MorphingButtonStateController") -> None:
        super().__init__(btn)
        self._ctrl = ctrl
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._ctrl._paint(self)


class MorphingButtonStateController(QObject):
    """Smooth async button state capsule: Loading rotating arc -> Emerald checkmark success -> idle."""

    def __init__(self, btn: QPushButton) -> None:
        super().__init__(btn)
        self._btn = btn
        self._overlay = _MorphingButtonOverlay(btn, self)
        self._mode = "idle"  # idle | loading | done
        self._label = ""
        self._spin = 0.0
        self._fade = SpringValue(0.0, stiffness=320.0, damping=26.0)
        self._done_timer = QTimer(self)
        self._done_timer.setSingleShot(True)
        self._done_timer.timeout.connect(self.reset)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        btn.installEventFilter(self)

    def _ensure_running(self) -> None:
        self._overlay.setGeometry(self._btn.rect())
        if not self._overlay.isVisible():
            self._overlay.setVisible(True)
            self._overlay.raise_()
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._btn)
            self._clock.start()
            self._timer.start()

    def set_loading(self, label: str = "处理中…") -> None:
        if not is_effect_enabled("33_morphing_action_btn"):
            return
        self._done_timer.stop()
        self._mode = "loading"
        self._label = label
        self._fade.set_target(1.0)
        self._ensure_running()

    def set_success(self, label: str = "✓ 已完成", duration_ms: int = 1350) -> None:
        if not is_effect_enabled("33_morphing_action_btn"):
            return
        self._mode = "done"
        self._label = label
        self._fade.set_target(1.0)
        self._done_timer.start(max(400, int(duration_ms)))
        self._ensure_running()

    def reset(self) -> None:
        self._done_timer.stop()
        self._mode = "idle"
        self._fade.set_target(0.0)
        if self._overlay.isVisible():
            self._ensure_running()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._btn and event.type() == QEvent.Type.Resize:
            self._overlay.setGeometry(self._btn.rect())
        return False

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._fade.step(dt)
        if self._mode == "loading":
            self._spin = (self._spin + dt * 360.0) % 360.0
            active = True
        self._overlay.update()
        if not active:
            self._timer.stop()
            if self._fade.value <= 0.02 and self._mode == "idle":
                self._overlay.setVisible(False)

    def _paint(self, widget: QWidget) -> None:
        al = max(0.0, min(1.0, self._fade.value))
        if al <= 0.02:
            return
        tok = get_active_theme()
        r = QRectF(widget.rect())
        rad = min(10.0, r.height() * 0.45)
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(al)

        bg = QColor("#10B981") if self._mode == "done" else QColor(tok.primary)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(r, rad, rad)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        f.setWeight(QFont.Weight.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor("#FFFFFF"))
        if self._mode == "loading":
            arc_x = r.left() + 12.0 if r.width() > 64 else r.center().x() - 7.0
            arc_r = QRectF(arc_x, r.center().y() - 7.0, 14.0, 14.0)
            painter.setPen(QPen(QColor(255, 255, 255, 75), 2.0))
            painter.drawEllipse(arc_r)
            painter.setPen(QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(arc_r, int(-self._spin * 16), -110 * 16)
            if r.width() > 64 and self._label:
                painter.setPen(QColor("#FFFFFF"))
                painter.drawText(QRectF(arc_r.right() + 6.0, r.top(), r.right() - arc_r.right() - 12.0, r.height()), Qt.AlignmentFlag.AlignVCenter, self._label)
        elif self._mode == "done":
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, self._label or "✓ 已完成")


def attach_morphing_button_state(btn: QPushButton) -> MorphingButtonStateController:
    existing = getattr(btn, "_morph_btn_ctrl", None)
    if isinstance(existing, MorphingButtonStateController):
        return existing
    ctrl = MorphingButtonStateController(btn)
    setattr(btn, "_morph_btn_ctrl", ctrl)
    return ctrl


# ==============================================================================
# #36 macOS Gentle Damped Validation Shake
# ==============================================================================

class _GentleShakeOverlay(QWidget):
    def __init__(self, target: QWidget) -> None:
        super().__init__(target)
        self._target = target
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)
        self._t = 1.0
        self._origin = QPoint(0, 0)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

    def trigger(self) -> None:
        if not self._timer.isActive():
            self._origin = QPoint(self._target.pos())
        self.setGeometry(self._target.rect())
        self._t = 0.0
        self.setVisible(True)
        self.raise_()
        sync_timer_to_screen(self._timer, self._target)
        self._clock.start()
        self._timer.start()
        self.update()

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        self._t = min(1.0, self._t + dt / 0.30)
        decay = (1.0 - self._t) ** 1.7
        dx = int(round(math.sin(self._t * math.pi * 6.0) * 7.0 * decay)) if self._t < 1.0 else 0
        self._target.move(self._origin.x() + dx, self._origin.y())
        self.update()
        if self._t >= 1.0:
            self._timer.stop()
            self._target.move(self._origin)
            self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._t >= 1.0:
            return
        decay = (1.0 - self._t) ** 1.5
        c = QColor("#EF4444")
        c.setAlpha(int(round(min(1.0, decay * 1.4) * 230)))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(c, 1.8))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 7.0, 7.0)


def trigger_gentle_shake(widget: QWidget) -> None:
    """Trigger a 300ms macOS 3-cycle damped validation shake + warm coral border flash."""
    if not is_effect_enabled("36_gentle_shake") or widget is None:
        return
    ov = getattr(widget, "_gentle_shake_overlay", None)
    if not isinstance(ov, _GentleShakeOverlay):
        ov = _GentleShakeOverlay(widget)
        setattr(widget, "_gentle_shake_overlay", ov)
    ov.trigger()


# ==============================================================================
# #42 Fluid Ribbon Progress Bar Overlay (Traveling Specular Sheen)
# ==============================================================================

class _FluidProgressOverlay(QWidget):
    """Mouse-transparent specular sheen ribbon swept across active QProgressBars (0% idle CPU)."""

    def __init__(self, bar: QProgressBar) -> None:
        super().__init__(bar)
        self._bar = bar
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)
        self._sheen = 0.0
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        bar.valueChanged.connect(self._on_val_changed)
        bar.installEventFilter(self)
        self._on_val_changed(bar.value())

    def _is_in_progress(self) -> bool:
        lo, hi, val = self._bar.minimum(), self._bar.maximum(), self._bar.value()
        return self._bar.isVisible() and hi > lo and lo < val < hi

    def _on_val_changed(self, _val: int) -> None:
        if not is_effect_enabled("42_fluid_ribbon_progress"):
            self._stop()
            return
        if self._is_in_progress():
            self.setGeometry(self._bar.rect())
            self.setVisible(True)
            self.raise_()
            if not self._timer.isActive():
                sync_timer_to_screen(self._timer, self._bar)
                self._clock.start()
                self._timer.start()
        else:
            self._stop()

    def _stop(self) -> None:
        self._timer.stop()
        self.setVisible(False)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._bar:
            et = event.type()
            if et == QEvent.Type.Resize:
                self.setGeometry(self._bar.rect())
            elif et == QEvent.Type.Hide:
                self._stop()
            elif et == QEvent.Type.Show:
                self._on_val_changed(self._bar.value())
        return False

    def _tick(self) -> None:
        if not self._is_in_progress():
            self._stop()
            return
        dt = _consume_dt(self._clock)
        self._sheen = (self._sheen + dt * 0.95) % 1.45
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._is_in_progress():
            return
        lo, hi, val = self._bar.minimum(), self._bar.maximum(), self._bar.value()
        frac = max(0.0, min(1.0, (val - lo) / float(max(1, hi - lo))))
        fw = self.width() * frac
        if fw < 10.0:
            return
        fill = QRectF(0.0, 0.0, fw, float(self.height()))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        clip = QPainterPath()
        rad = min(6.0, fill.height() * 0.5)
        clip.addRoundedRect(fill, rad, rad)
        painter.setClipPath(clip)
        sx = (self._sheen - 0.22) * fw
        g = QLinearGradient(sx - 36.0, 0.0, sx + 36.0, fill.height())
        g.setColorAt(0.0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, 115))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(fill, g)


class _GlobalFluidProgressFilter(QObject):
    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("42_fluid_ribbon_progress"):
            return False
        if isinstance(watched, QProgressBar) and event.type() == QEvent.Type.Show:
            if not isinstance(getattr(watched, "_fluid_progress_ov", None), _FluidProgressOverlay):
                ov = _FluidProgressOverlay(watched)
                setattr(watched, "_fluid_progress_ov", ov)
        return False


def install_global_fluid_progress(app: QApplication) -> _GlobalFluidProgressFilter:
    existing = getattr(app, "_global_fluid_progress_filter", None)
    if isinstance(existing, _GlobalFluidProgressFilter):
        return existing
    flt = _GlobalFluidProgressFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_global_fluid_progress_filter", flt)
    return flt


# ==============================================================================
# #43 Smart Gliding & Morphing Toolbar Tooltip (Zero Re-Delay Across Siblings)
# ==============================================================================

class _MorphingTooltipBubble(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)
        self._text = ""
        self._alpha = 0.0

    def set_state(self, text: str, alpha: float) -> None:
        self._text = text
        self._alpha = max(0.0, min(1.0, float(alpha)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._alpha <= 0.02 or not self._text:
            return
        tok = get_active_theme()
        r = QRectF(self.rect()).adjusted(4.0, 3.0, -4.0, -5.0)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._alpha)
        # Soft drop shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 42 if tok.is_dark else 26))
        painter.drawRoundedRect(r.translated(0.0, 2.5), 8.5, 8.5)
        painter.setBrush(QColor(tok.popup_bg))
        painter.setPen(QPen(QColor(tok.border_card), 1.0))
        painter.drawRoundedRect(r, 8.0, 8.0)
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_primary))
        painter.drawText(r.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignCenter, self._text)


class SmartMorphingTooltipController(QObject):
    """Single gliding & width-morphing tooltip shared across toolbar buttons (0% idle CPU)."""

    def __init__(self, host_window: QWidget) -> None:
        super().__init__(host_window)
        self._host = host_window
        self._bubble = _MorphingTooltipBubble(host_window)
        self._buttons: set[QWidget] = set()
        self._current_btn: QWidget | None = None
        self._x = SpringValue(0.0, stiffness=400.0, damping=31.0)
        self._y = SpringValue(0.0, stiffness=400.0, damping=31.0)
        self._w = SpringValue(120.0, stiffness=400.0, damping=31.0)
        self._alpha = SpringValue(0.0, stiffness=320.0, damping=27.0)
        self._pending_btn: QWidget | None = None
        self._hover_delay = QTimer(self)
        self._hover_delay.setSingleShot(True)
        self._hover_delay.setInterval(260)
        self._hover_delay.timeout.connect(self._show_pending)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

    def register_buttons(self, *buttons: QWidget) -> None:
        for b in buttons:
            if b is not None and b not in self._buttons:
                self._buttons.add(b)
                b.installEventFilter(self)

    def _measure_text_w(self, text: str) -> float:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        return min(340.0, max(64.0, float(QFontMetrics(f).horizontalAdvance(text)) + 30.0))

    def _show_for_button(self, btn: QWidget) -> None:
        tip = (btn.toolTip() or "").strip()
        if not tip or not btn.isVisible():
            self._hide_bubble()
            return
        # Keep concise single-line preview for morphing pill
        first_line = tip.splitlines()[0].strip()
        self._current_btn = btn
        tw = self._measure_text_w(first_line)
        tl = btn.mapTo(self._host, QPoint(0, 0))
        cx = float(tl.x()) + btn.width() * 0.5
        tx = max(8.0, min(float(self._host.width()) - tw - 8.0, cx - tw * 0.5))
        ty = float(tl.y() + btn.height() + 4)
        if ty + 36.0 > self._host.height():
            ty = max(8.0, float(tl.y() - 38))

        if self._alpha.value < 0.05:
            self._x.snap(tx)
            self._y.snap(ty)
            self._w.snap(tw)
        else:
            self._x.set_target(tx)
            self._y.set_target(ty)
            self._w.set_target(tw)
        self._alpha.set_target(1.0)
        self._bubble.set_state(first_line, self._alpha.value)
        if not self._bubble.isVisible():
            self._bubble.setGeometry(int(round(self._x.value)), int(round(self._y.value)), int(round(self._w.value)), 34)
            self._bubble.setVisible(True)
            self._bubble.raise_()
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._host)
            self._clock.start()
            self._timer.start()

    def _show_pending(self) -> None:
        if self._pending_btn is not None:
            self._show_for_button(self._pending_btn)

    def _hide_bubble(self) -> None:
        self._hover_delay.stop()
        self._pending_btn = None
        self._current_btn = None
        if self._alpha.target > 0.0 or self._alpha.value > 0.02:
            self._alpha.set_target(0.0)
            if not self._timer.isActive():
                sync_timer_to_screen(self._timer, self._host)
                self._clock.start()
                self._timer.start()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if not is_effect_enabled("43_smart_morph_tooltip") or watched not in self._buttons:
            return False
        et = event.type()
        if et == QEvent.Type.ToolTip:
            return True  # Suppress native choppy OS tooltip on registered toolbar buttons
        if et == QEvent.Type.Enter:
            self._pending_btn = watched
            if self._alpha.value > 0.12:
                self._hover_delay.stop()
                self._show_for_button(watched)
            else:
                self._hover_delay.start()
        elif et in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide):
            if self._pending_btn is watched:
                self._pending_btn = None
                self._hover_delay.stop()
            if self._current_btn is watched:
                self._hide_bubble()
        return False

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._x.step(dt) | self._y.step(dt) | self._w.step(dt) | self._alpha.step(dt)
        self._bubble.setGeometry(int(round(self._x.value)), int(round(self._y.value)), max(48, int(round(self._w.value))), 34)
        self._bubble.set_state(self._bubble._text, self._alpha.value)
        if not active:
            self._timer.stop()
            if self._alpha.value <= 0.02:
                self._bubble.setVisible(False)


# ==============================================================================
# #44 Mechanical Rolling Odometer Counter (Non-Invasive QLabel Overlay)
# ==============================================================================

_NUM_RE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")


class _OdometerRollOverlay(QWidget):
    """Self-hiding 260ms vertical digit-roll overlay over an existing QLabel (preserves .text() 100%)."""

    def __init__(self, label: QLabel) -> None:
        super().__init__(label)
        self._label = label
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setVisible(False)
        self._old_text = ""
        self._new_text = ""
        self._dir = 1
        self._t = 1.0
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

    def roll(self, old_text: str, new_text: str) -> None:
        if not is_effect_enabled("44_odometer_counter") or not self._label.isVisible():
            return
        if not old_text or old_text == new_text:
            return
        m_old = _NUM_RE.search(old_text)
        m_new = _NUM_RE.search(new_text)
        if not m_old or not m_new or m_old.group(0) == m_new.group(0):
            return
        try:
            v_old = float(m_old.group(0).replace(",", ""))
            v_new = float(m_new.group(0).replace(",", ""))
        except ValueError:
            return
        self._dir = 1 if v_new >= v_old else -1
        self._old_text = old_text
        self._new_text = new_text
        self._t = 0.0
        self.setGeometry(self._label.rect())
        self.setVisible(True)
        self.raise_()
        sync_timer_to_screen(self._timer, self._label)
        self._clock.start()
        self._timer.start()
        self.update()

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        self._t = min(1.0, self._t + dt / 0.25)
        self.update()
        if self._t >= 1.0:
            self._timer.stop()
            self.setVisible(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._t >= 1.0:
            return
        tok = get_active_theme()
        e = 1.0 - (1.0 - max(0.0, min(1.0, self._t))) ** 4
        r = QRectF(self.rect())
        painter = QPainter(self)
        painter.setClipRect(r)
        # Match parent card background cleanly to mask static underlying label during the 250ms roll
        p_bg = QColor(tok.card_bg if self._label.objectName() != "ViewCountPill" else tok.control_bg)
        painter.fillRect(r, p_bg)
        painter.setFont(self._label.font())
        fg = self._label.palette().color(self._label.foregroundRole())
        align = self._label.alignment() or (Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        h = r.height()
        # Outgoing text rolls away
        painter.save()
        painter.setOpacity(max(0.0, 1.0 - e * 1.15))
        painter.setPen(fg)
        painter.drawText(r.translated(0.0, -self._dir * h * 0.72 * e), align, self._old_text)
        painter.restore()
        # Incoming text rolls smoothly into slot
        painter.save()
        painter.setOpacity(min(1.0, e * 1.2))
        painter.setPen(fg)
        painter.drawText(r.translated(0.0, self._dir * h * 0.72 * (1.0 - e)), align, self._new_text)
        painter.restore()


def set_odometer_label_text(label: QLabel, new_text: str) -> None:
    """Update *label* text and trigger a crisp 250ms rolling odometer transition if numeric value changed."""
    old_text = label.text()
    label.setText(new_text)
    if not is_effect_enabled("44_odometer_counter") or not label.isVisible() or old_text == new_text:
        return
    ov = getattr(label, "_odometer_overlay", None)
    if not isinstance(ov, _OdometerRollOverlay):
        ov = _OdometerRollOverlay(label)
        setattr(label, "_odometer_overlay", ov)
    ov.roll(old_text, new_text)


# ==============================================================================
# #47 Animated Radial Field-Guide Completion Ring Widget
# ==============================================================================

class RadialCompletionRingWidget(QWidget):
    """Compact 54x54 anti-aliased sweeping radial completion ring with rolling percentage readout."""

    def __init__(self, *, diameter: int = 54, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._diameter = max(40, int(diameter))
        self.setFixedSize(self._diameter, self._diameter)
        self._pct = SpringValue(0.0, stiffness=185.0, damping=23.0)
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

    def set_progress(self, fraction: float, *, animate: bool = True) -> None:
        target = max(0.0, min(1.0, float(fraction)))
        if not animate or not is_effect_enabled("47_radial_completion_ring") or not self.isVisible():
            self._timer.stop()
            self._pct.snap(target)
            self.update()
            return
        self._pct.set_target(target)
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._pct.step(dt)
        self.update()
        if not active:
            self._timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        tok = get_active_theme()
        p = max(0.0, min(1.0, self._pct.value))
        pad = 6.0
        ring_r = QRectF(pad, pad, self.width() - pad * 2.0, self.height() - pad * 2.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tok.control_bg), 5.0))
        painter.drawEllipse(ring_r)

        if p > 0.002:
            pen = QPen(QColor(tok.primary), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(ring_r, 90 * 16, int(round(-360.0 * p * 16.0)))

        f = QFont("Segoe UI")
        f.setPixelSize(11 if self._diameter < 60 else 12)
        f.setWeight(QFont.Weight.Bold)
        painter.setFont(f)
        painter.setPen(QColor(tok.text_primary))
        txt = f"{p * 100.0:.0f}%" if p >= 0.095 else f"{p * 100.0:.1f}%"
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, txt)
