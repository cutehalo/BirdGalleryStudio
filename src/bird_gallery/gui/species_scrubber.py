"""Floating circular bird-sprite species badge & right-edge quick-jump rail for the photo grid."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PySide6.QtCore import QElapsedTimer, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from bird_gallery.gui.icons import render_svg_pixmap
from bird_gallery.gui.motion import SpringValue, _consume_dt, _make_precise_timer, sync_timer_to_screen
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import get_active_theme
from bird_gallery.models import PhotoRecord
from bird_gallery.species_sorting import resolve_photo_species_info
from bird_gallery.taxonomy import TaxonomyMapper


@dataclass(frozen=True, slots=True)
class SpeciesRun:
    """Contiguous slice of photos in the active grid sharing the same bird species."""

    species_cn: str
    scientific_name: str
    order_cn: str
    family_cn: str
    start_row: int
    end_row: int
    count: int
    total_in_view: int
    center_frac: float  # 0.0 .. 1.0 position along the full grid


def build_species_runs(
    photos: Sequence[PhotoRecord],
    taxonomy: TaxonomyMapper | None = None,
) -> list[SpeciesRun]:
    """Extract contiguous species segments from *photos* (omitting unclassified gaps)."""
    n = len(photos)
    if n == 0:
        return []

    resolved: list[tuple[str, str, str, str]] = [resolve_photo_species_info(p, taxonomy) for p in photos]
    totals: dict[str, int] = {}
    for sp_cn, _sci, _ord, _fam in resolved:
        if sp_cn:
            totals[sp_cn] = totals.get(sp_cn, 0) + 1
    if not totals:
        return []

    runs: list[SpeciesRun] = []
    denom = float(max(1, n - 1))
    i = 0
    while i < n:
        sp_cn, sp_sci, ord_cn, fam_cn = resolved[i]
        if not sp_cn:
            i += 1
            continue
        start = i
        j = i + 1
        while j < n and resolved[j][0] == sp_cn:
            if not sp_sci and resolved[j][1]:
                sp_sci = resolved[j][1]
            if not ord_cn and resolved[j][2]:
                ord_cn = resolved[j][2]
            if not fam_cn and resolved[j][3]:
                fam_cn = resolved[j][3]
            j += 1
        end = j - 1
        center_frac = ((start + end) * 0.5) / denom if n > 1 else 0.0
        runs.append(
            SpeciesRun(
                species_cn=sp_cn,
                scientific_name=sp_sci,
                order_cn=ord_cn,
                family_cn=fam_cn,
                start_row=start,
                end_row=end,
                count=end - start + 1,
                total_in_view=totals[sp_cn],
                center_frac=max(0.0, min(1.0, center_frac)),
            )
        )
        i = j
    return runs


def _render_species_sprite_pixmap(
    stickers: StickerIconProvider | None,
    species_cn: str,
    scientific_name: str,
    size_px: int,
    fallback_color: str,
) -> QPixmap:
    if stickers is not None:
        icon = stickers.get_species_icon(species_cn, scientific_name)
        if icon is not None and not icon.isNull():
            pix = icon.pixmap(QSize(size_px, size_px))
            if not pix.isNull():
                return pix
    return render_svg_pixmap("bird", color=fallback_color, size=max(16, int(size_px * 0.72)))


class _FloatingBirdSpeciesBadge(QWidget):
    """Floating circular button-framed bird Sprite icon + species caption pill shown while scrolling."""

    clicked = Signal(int)  # start_row of active run
    left = Signal()

    _CIRCLE_D = 52
    _PAD_X = 8
    _PAD_Y = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._run: SpeciesRun | None = None
        self._sprite_pix: QPixmap = QPixmap()
        self._hovered = False
        self._opacity = 1.0
        self.setVisible(False)

    def current_run(self) -> SpeciesRun | None:
        return self._run

    def set_species_run(
        self,
        run: SpeciesRun | None,
        stickers: StickerIconProvider | None,
    ) -> None:
        self._run = run
        if run is None:
            self._sprite_pix = QPixmap()
            self.setVisible(False)
            return
        tok = get_active_theme()
        self._sprite_pix = _render_species_sprite_pixmap(
            stickers,
            run.species_cn,
            run.scientific_name,
            38,
            tok.primary,
        )
        self._resize_to_fit()
        self.update()

    def _sub_text(self) -> str:
        if self._run is None:
            return ""
        parts: list[str] = []
        if self._run.order_cn:
            parts.append(self._run.order_cn)
        if self._run.family_cn:
            parts.append(self._run.family_cn)
        cnt_lbl = f"{self._run.count} 张" if self._run.count == self._run.total_in_view else f"本段 {self._run.count} / 共 {self._run.total_in_view} 张"
        parts.append(cnt_lbl)
        return " · ".join(parts)

    def _resize_to_fit(self) -> None:
        if self._run is None:
            return
        f_title = QFont(self.font())
        f_title.setPointSize(10)
        f_title.setWeight(QFont.Weight.DemiBold)
        f_sub = QFont(self.font())
        f_sub.setPointSize(8)
        w_title = QFontMetrics(f_title).horizontalAdvance(self._run.species_cn)
        w_sub = QFontMetrics(f_sub).horizontalAdvance(self._sub_text())
        text_w = max(w_title, w_sub, 72)
        total_w = self._PAD_X + self._CIRCLE_D + 10 + text_w + 16 + self._PAD_X
        total_h = self._CIRCLE_D + self._PAD_Y * 2
        self.setFixedSize(min(300, max(168, total_w)), total_h)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        self.left.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._run is not None:
            self.clicked.emit(self._run.start_row)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._run is None:
            return
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        circle_d = float(self._CIRCLE_D)
        cx = float(self._PAD_X) + circle_d * 0.5
        cy = h * 0.5

        if tok.is_dark:
            pill_bg = QColor(18, 25, 34, 236 if self._hovered else 224)
            pill_border = QColor(tok.primary) if self._hovered else QColor(255, 255, 255, 42)
            circle_bg = QColor(28, 38, 50, 248)
            inner_ring = QColor(255, 255, 255, 38)
            shadow_col = QColor(0, 0, 0, 95)
        else:
            pill_bg = QColor(253, 252, 248, 244 if self._hovered else 234)
            pill_border = QColor(tok.primary) if self._hovered else QColor(24, 37, 32, 42)
            circle_bg = QColor(255, 255, 255, 252)
            inner_ring = QColor(24, 37, 32, 22)
            shadow_col = QColor(20, 32, 28, 42)

        # 1. Right-side frosted info capsule seamlessly tucked behind circular bird button
        pill_rect = QRectF(cx, cy - 22.0, max(40.0, w - cx - self._PAD_X), 44.0)
        shadow_pill = pill_rect.translated(0.0, 2.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow_col)
        p.drawRoundedRect(shadow_pill, 22.0, 22.0)

        p.setBrush(pill_bg)
        p.setPen(QPen(pill_border, 1.2))
        p.drawRoundedRect(pill_rect, 22.0, 22.0)

        # 2. Prominent circular button-style bird Sprite medallion (with double concentric ring)
        circle_rect = QRectF(cx - circle_d * 0.5, cy - circle_d * 0.5, circle_d, circle_d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow_col)
        p.drawEllipse(circle_rect.translated(0.0, 2.5))

        p.setBrush(circle_bg)
        p.setPen(QPen(QColor(tok.primary), 2.1))
        p.drawEllipse(circle_rect)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(inner_ring, 1.0))
        p.drawEllipse(circle_rect.adjusted(3.0, 3.0, -3.0, -3.0))

        # Clip sprite icon cleanly inside the circular medallion
        if not self._sprite_pix.isNull():
            clip_path = QPainterPath()
            clip_path.addEllipse(circle_rect.adjusted(4.0, 4.0, -4.0, -4.0))
            p.save()
            p.setClipPath(clip_path)
            icon_box = 38.0
            target = QRectF(cx - icon_box * 0.5, cy - icon_box * 0.5, icon_box, icon_box)
            p.drawPixmap(target, self._sprite_pix, QRectF(self._sprite_pix.rect()))
            p.restore()

        # 3. Species title + Order/Family/Count metadata
        text_left = int(cx + circle_d * 0.5 + 10)
        text_w = max(20, int(pill_rect.right() - text_left - 12))

        f_title = QFont(self.font())
        f_title.setPointSize(10)
        f_title.setWeight(QFont.Weight.DemiBold)
        p.setFont(f_title)
        p.setPen(QColor(tok.text_primary))
        elided_title = QFontMetrics(f_title).elidedText(self._run.species_cn, Qt.TextElideMode.ElideRight, text_w)
        p.drawText(QRect(text_left, int(cy - 18), text_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_title)

        f_sub = QFont(self.font())
        f_sub.setPointSize(8)
        p.setFont(f_sub)
        p.setPen(QColor(tok.text_muted))
        elided_sub = QFontMetrics(f_sub).elidedText(self._sub_text(), Qt.TextElideMode.ElideRight, text_w)
        p.drawText(QRect(text_left, int(cy + 1), text_w, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_sub)


class GridSpeciesScrubberOverlay(QWidget):
    """Right-edge circular bird-sprite index rail + dynamic floating scroll species medallion."""

    jump_to_row_requested = Signal(int)

    _RAIL_WIDTH = 36
    _NODE_D = 26
    _MAX_RAIL_NODES = 14

    def __init__(
        self,
        viewport_parent: QWidget,
        *,
        stickers: StickerIconProvider | None = None,
        taxonomy: TaxonomyMapper | None = None,
    ) -> None:
        super().__init__(viewport_parent)
        self._stickers = stickers
        self._taxonomy = taxonomy
        self._runs: list[SpeciesRun] = []
        self._rail_nodes: list[tuple[SpeciesRun, float, QPixmap]] = []  # (run, y_px, pixmap)
        self._active_run: SpeciesRun | None = None
        self._hover_idx: int = -1
        self._dragging = False
        self._last_scroll_frac: float = 0.0
        self._badge_pinned_by_hover = False

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.floating_badge = _FloatingBirdSpeciesBadge(viewport_parent)
        self.floating_badge.clicked.connect(self.jump_to_row_requested.emit)
        self.floating_badge.left.connect(self._on_badge_left)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.setInterval(2200)
        self._auto_hide_timer.timeout.connect(self._on_auto_hide_timeout)

        # #46 Damped spring vertical following for the circular species medallion
        self._badge_x = 0
        self._badge_y_spring = SpringValue(0.0, stiffness=310.0, damping=27.0)
        self._badge_y_initialized = False
        self._badge_clock = QElapsedTimer()
        self._badge_timer = _make_precise_timer(self, self._tick_badge_spring)

        self.setVisible(False)

    def set_providers(
        self,
        *,
        stickers: StickerIconProvider | None = None,
        taxonomy: TaxonomyMapper | None = None,
    ) -> None:
        if stickers is not None:
            self._stickers = stickers
        if taxonomy is not None:
            self._taxonomy = taxonomy

    def species_runs(self) -> list[SpeciesRun]:
        return list(self._runs)

    def active_species_run(self) -> SpeciesRun | None:
        return self._active_run

    def set_photos(self, photos: Sequence[PhotoRecord]) -> None:
        """Rebuild species distribution runs for the currently displayed grid rows."""
        self._runs = build_species_runs(photos, self._taxonomy)
        self._hover_idx = -1
        self._active_run = None
        if not self._runs:
            self._rail_nodes = []
            self.floating_badge.set_species_run(None, self._stickers)
            self.setVisible(False)
            return
        self.setVisible(True)
        self.reposition()
        self._rebuild_rail_nodes()
        self.update()

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        vp = parent.rect()
        top_pad = 14
        bottom_pad = 16
        rail_h = max(48, vp.height() - top_pad - bottom_pad)
        rail_x = max(0, vp.width() - self._RAIL_WIDTH - 6)
        self.setGeometry(rail_x, top_pad, self._RAIL_WIDTH, rail_h)
        if self.isVisible():
            self.raise_()
        self._rebuild_rail_nodes()
        self._reposition_floating_badge()

    def _rebuild_rail_nodes(self) -> None:
        if not self._runs:
            self._rail_nodes = []
            return
        tok = get_active_theme()
        usable_h = max(36.0, float(self.height() - self._NODE_D - 8))
        max_fit = max(1, min(self._MAX_RAIL_NODES, int(usable_h // (self._NODE_D + 6)) + 1))

        # Deduplicate or sample runs cleanly if there are more runs than vertical space
        selected_runs: list[SpeciesRun] = []
        if len(self._runs) <= max_fit:
            selected_runs = list(self._runs)
        else:
            step = (len(self._runs) - 1) / float(max(1, max_fit - 1))
            picked: set[int] = set()
            for k in range(max_fit):
                idx = min(len(self._runs) - 1, int(round(k * step)))
                if idx not in picked:
                    picked.add(idx)
                    selected_runs.append(self._runs[idx])

        raw_ys: list[float] = []
        min_gap = float(self._NODE_D + 5)
        min_y = 4.0 + self._NODE_D * 0.5
        max_y = max(min_y, float(self.height()) - 4.0 - self._NODE_D * 0.5)
        last_y = -1e9
        n_sel = len(selected_runs)
        for idx, run in enumerate(selected_runs):
            if n_sel == 1:
                raw_y = min_y
            else:
                uniform_frac = idx / float(n_sel - 1)
                blended = run.center_frac * 0.65 + uniform_frac * 0.35
                raw_y = min_y + blended * usable_h
            y_px = min(max_y, max(raw_y, last_y + min_gap))
            last_y = y_px
            raw_ys.append(y_px)

        # Backwards pass so bottom-clamped nodes spread upwards cleanly instead of piling onto max_y
        for idx in range(n_sel - 2, -1, -1):
            if raw_ys[idx] > raw_ys[idx + 1] - min_gap:
                raw_ys[idx] = max(min_y, raw_ys[idx + 1] - min_gap)

        nodes: list[tuple[SpeciesRun, float, QPixmap]] = []
        for run, y_px in zip(selected_runs, raw_ys):
            pix = _render_species_sprite_pixmap(
                self._stickers,
                run.species_cn,
                run.scientific_name,
                20,
                tok.primary,
            )
            nodes.append((run, y_px, pix))
        self._rail_nodes = nodes

    def _find_run_for_viewport(self, first_row: int, last_row: int) -> SpeciesRun | None:
        if not self._runs:
            return None
        mid_row = (first_row + last_row) // 2
        # Prefer the run containing the upper-middle anchor row (feels natural while scrolling)
        anchor_row = first_row + max(0, (last_row - first_row) // 3)
        for probe in (anchor_row, mid_row, first_row, last_row):
            for run in self._runs:
                if run.start_row <= probe <= run.end_row:
                    return run
        return None

    def notify_scroll_position(
        self,
        first_row: int,
        last_row: int,
        scroll_frac: float,
        *,
        show_badge: bool = True,
    ) -> None:
        """Update active species medallion as the grid viewport scrolls."""
        self._last_scroll_frac = max(0.0, min(1.0, float(scroll_frac)))
        if not self._runs:
            self.floating_badge.setVisible(False)
            return

        matched = self._find_run_for_viewport(first_row, last_row)
        self._active_run = matched
        self.update()

        if matched is None:
            if not self._badge_pinned_by_hover:
                self.floating_badge.setVisible(False)
            return

        if show_badge:
            if self.floating_badge.current_run() != matched:
                self.floating_badge.set_species_run(matched, self._stickers)
            self._reposition_floating_badge()
            self.floating_badge.setVisible(True)
            self.floating_badge.raise_()
            if not self._badge_pinned_by_hover and not self._dragging:
                self._auto_hide_timer.start()

    def _on_badge_left(self) -> None:
        if not self._badge_pinned_by_hover and not self._dragging and self.floating_badge.isVisible():
            self._auto_hide_timer.start(900)

    def _tick_badge_spring(self) -> None:
        if not self.floating_badge.isVisible():
            self._badge_timer.stop()
            return
        dt = _consume_dt(self._badge_clock)
        active = self._badge_y_spring.step(dt)
        self.floating_badge.move(self._badge_x, int(round(self._badge_y_spring.value)))
        if not active:
            self._badge_timer.stop()

    def _reposition_floating_badge(self, explicit_center_y: float | None = None) -> None:
        from bird_gallery.gui.motion_preview_18 import is_effect_enabled

        parent = self.parentWidget()
        if parent is None or not self.floating_badge.current_run():
            return
        vp = parent.rect()
        bw = self.floating_badge.width()
        bh = self.floating_badge.height()
        x = max(10, self.x() - bw - 10)
        if explicit_center_y is not None:
            cy = self.y() + explicit_center_y
        else:
            usable = max(1.0, float(vp.height() - bh - 24))
            cy = 12.0 + bh * 0.5 + self._last_scroll_frac * usable
        y = int(round(max(10.0, min(float(vp.height() - bh - 10), cy - bh * 0.5))))
        self._badge_x = x
        if is_effect_enabled("46_spring_species_scrubber") and self.floating_badge.isVisible() and self._badge_y_initialized:
            self._badge_y_spring.set_target(float(y))
            if not self._badge_timer.isActive():
                sync_timer_to_screen(self._badge_timer, self)
                self._badge_clock.start()
                self._badge_timer.start()
        else:
            self._badge_timer.stop()
            self._badge_y_spring.snap(float(y))
            self._badge_y_initialized = True
            self.floating_badge.move(x, y)

    def _on_auto_hide_timeout(self) -> None:
        if self._badge_pinned_by_hover or self._dragging or self.floating_badge._hovered:
            return
        self._badge_timer.stop()
        self._badge_y_initialized = False
        self.floating_badge.setVisible(False)

    def _node_index_at_y(self, y: float) -> int:
        if not self._rail_nodes:
            return -1
        best_idx = -1
        best_dist = 1e9
        for idx, (_run, ny, _pix) in enumerate(self._rail_nodes):
            d = abs(y - ny)
            if d < best_dist:
                best_dist = d
                best_idx = idx
        return best_idx if best_dist <= max(20.0, self._NODE_D * 0.9) else -1

    def _activate_node(self, idx: int, *, jump: bool) -> None:
        if not (0 <= idx < len(self._rail_nodes)):
            return
        run, ny, _pix = self._rail_nodes[idx]
        self._hover_idx = idx
        self._active_run = run
        self.floating_badge.set_species_run(run, self._stickers)
        self._reposition_floating_badge(explicit_center_y=ny)
        self.floating_badge.setVisible(True)
        self.floating_badge.raise_()
        self.update()
        if jump:
            self.jump_to_row_requested.emit(run.start_row)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._badge_pinned_by_hover = True
        self._auto_hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._badge_pinned_by_hover = False
        self._hover_idx = -1
        self.update()
        if not self._dragging and self.floating_badge.isVisible():
            self._auto_hide_timer.start(900)
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._node_index_at_y(event.position().y())
        if idx >= 0:
            self._activate_node(idx, jump=self._dragging)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._node_index_at_y(event.position().y())
            if idx >= 0:
                self._dragging = True
                self._activate_node(idx, jump=True)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def apply_theme(self) -> None:
        self._rebuild_rail_nodes()
        if self._active_run is not None and self.floating_badge.isVisible():
            self.floating_badge.set_species_run(self._active_run, self._stickers)
        self.floating_badge.update()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._rail_nodes:
            return
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cx = float(self.width()) * 0.5
        # Subtle vertical glass track behind the circular sprite pins
        if len(self._rail_nodes) >= 2:
            y_top = self._rail_nodes[0][1]
            y_bot = self._rail_nodes[-1][1]
            track_col = QColor(255, 255, 255, 26) if tok.is_dark else QColor(24, 37, 32, 22)
            p.setPen(QPen(track_col, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx, y_top), QPointF(cx, y_bot))

        for idx, (run, ny, pix) in enumerate(self._rail_nodes):
            is_active = (
                idx == self._hover_idx
                or (self._active_run is not None and self._active_run.species_cn == run.species_cn and self._active_run.start_row == run.start_row)
            )
            d = float(self._NODE_D + (3 if is_active else 0))
            rect = QRectF(cx - d * 0.5, ny - d * 0.5, d, d)

            if tok.is_dark:
                bg = QColor(24, 34, 46, 238 if is_active else 198)
                border = QColor(tok.primary) if is_active else QColor(255, 255, 255, 52)
            else:
                bg = QColor(255, 255, 255, 246 if is_active else 218)
                border = QColor(tok.primary) if is_active else QColor(24, 37, 32, 46)

            p.setBrush(bg)
            p.setPen(QPen(border, 1.8 if is_active else 1.15))
            p.drawEllipse(rect)

            if not pix.isNull():
                clip = QPainterPath()
                clip.addEllipse(rect.adjusted(2.5, 2.5, -2.5, -2.5))
                p.save()
                p.setClipPath(clip)
                ib = d - 6.0
                p.drawPixmap(QRectF(cx - ib * 0.5, ny - ib * 0.5, ib, ib), pix, QRectF(pix.rect()))
                p.restore()
