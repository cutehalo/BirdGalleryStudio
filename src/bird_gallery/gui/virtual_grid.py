"""O(1) Virtualized QListView + QAbstractListModel for Photo Grid & Filmstrip (handles 100k+ photos smoothly)."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    QAbstractListModel,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QListView, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QWidget

from bird_gallery.models import PhotoRecord


class PhotoGalleryModel(QAbstractListModel):
    """Virtual list model backed directly by MainWindow's PhotoRecord list (zero per-item widgets)."""

    def __init__(
        self,
        *,
        is_filmstrip: bool = False,
        icon_provider: Callable[[int, PhotoRecord], QIcon],
        tooltip_provider: Callable[[int, PhotoRecord], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._photos: list[PhotoRecord] = []
        self._is_filmstrip = is_filmstrip
        self._show_filenames = True
        self._icon_provider = icon_provider
        self._tooltip_provider = tooltip_provider

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._photos)

    def set_show_filenames(self, show: bool) -> None:
        new_val = bool(show) or self._is_filmstrip
        if new_val == self._show_filenames:
            return
        self._show_filenames = new_val
        if self._photos:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._photos) - 1, 0),
                [Qt.ItemDataRole.DisplayRole],
            )

    def set_photos(self, photos: list[PhotoRecord]) -> None:
        self.beginResetModel()
        self._photos = photos
        self.endResetModel()

    def begin_external_append(self, start_row: int, count: int) -> None:
        """Notify Qt BEFORE mutating the shared backing list with *count* appended items."""
        if count <= 0:
            return
        self.beginInsertRows(QModelIndex(), start_row, start_row + count - 1)

    def end_external_append(self) -> None:
        """Complete an incremental append notified by begin_external_append()."""
        self.endInsertRows()

    def append_photos(self, more_photos: list[PhotoRecord]) -> None:
        """Incrementally append rows without resetting scroll position or selection."""
        if not more_photos:
            return
        start = len(self._photos)
        self.beginInsertRows(QModelIndex(), start, start + len(more_photos) - 1)
        self._photos.extend(more_photos)
        self.endInsertRows()

    def clear(self) -> None:
        if not self._photos:
            return
        self.beginResetModel()
        self._photos = []
        self.endResetModel()

    def notify_rows_icon_changed(self, rows: list[int]) -> None:
        n = len(self._photos)
        valid = sorted({r for r in rows if 0 <= r < n})
        if not valid:
            return
        # Coalesce contiguous row ranges into minimal dataChanged signals
        run_start = valid[0]
        run_end = valid[0]
        roles = [Qt.ItemDataRole.DecorationRole]
        for r in valid[1:]:
            if r == run_end + 1:
                run_end = r
            else:
                self.dataChanged.emit(self.index(run_start, 0), self.index(run_end, 0), roles)
                run_start = r
                run_end = r
        self.dataChanged.emit(self.index(run_start, 0), self.index(run_end, 0), roles)

    def notify_all_icons_changed(self) -> None:
        if not self._photos:
            return
        self.dataChanged.emit(
            self.index(0, 0),
            self.index(len(self._photos) - 1, 0),
            [Qt.ItemDataRole.DecorationRole],
        )

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        row = index.row()
        if not index.isValid() or not (0 <= row < len(self._photos)):
            return None
        photo = self._photos[row]

        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.DisplayRole:
            if not self._show_filenames:
                return ""
            name = photo.file_name
            if self._is_filmstrip:
                return name
            return name if len(name) <= 20 else name[:17] + "…"
        if role == Qt.ItemDataRole.DecorationRole:
            return self._icon_provider(row, photo)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip_provider(row, photo)
        return None


class _VirtualItemProxy:
    """Zero-overhead QListWidgetItem-compatible facade over a single model row."""

    __slots__ = ("_view", "row")

    def __init__(self, view: "VirtualPhotoListView", row: int) -> None:
        self._view = view
        self.row = row

    def data(self, role: int):
        idx = self._view.model().index(self.row, 0)
        return self._view.model().data(idx, role)

    def text(self) -> str:
        val = self.data(Qt.ItemDataRole.DisplayRole)
        return str(val) if val is not None else ""

    def setSelected(self, select: bool) -> None:
        sel_model = self._view.selectionModel()
        if sel_model is None:
            return
        idx = self._view.model().index(self.row, 0)
        flag = (
            QItemSelectionModel.SelectionFlag.Select
            if select
            else QItemSelectionModel.SelectionFlag.Deselect
        )
        sel_model.select(idx, flag)

    def isSelected(self) -> bool:
        sel_model = self._view.selectionModel()
        if sel_model is None:
            return False
        return sel_model.isSelected(self._view.model().index(self.row, 0))

    def setIcon(self, _icon: QIcon) -> None:
        # Virtual model renders icons lazily from cache on DecorationRole; just notify view
        model = self._view.model()
        if isinstance(model, PhotoGalleryModel):
            model.notify_rows_icon_changed([self.row])


class FilmstripItemDelegate(QStyledItemDelegate):
    """Compact crisp filmstrip delegate: thumbnail + full filename + clickable burst expand/collapse button."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        font_point_size: float = 8.0,
        item_width: int = 138,
        item_height: int = 102,
        burst_info_provider: Callable[[int], tuple[str, bool, bool] | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._font_point_size = font_point_size
        self._item_width = item_width
        self._item_height = item_height
        self._burst_info_provider = burst_info_provider

    def _badge_font(self, base_font: QFont | None = None) -> QFont:
        f = QFont(base_font) if base_font is not None else QFont()
        f.setPointSizeF(7.2)
        f.setWeight(QFont.Weight.Bold)
        return f

    def burst_button_rect(self, item_rect: QRect, label: str, font: QFont | None = None) -> QRect:
        """Return the exact top-right clickable pill rectangle for a filmstrip burst expand/collapse button."""
        bf = self._badge_font(font)
        fm = QFontMetrics(bf)
        btn_w = max(38, min(item_rect.width() - 10, fm.horizontalAdvance(label) + 12))
        btn_h = 18
        btn_x = item_rect.right() - btn_w - 5
        btn_y = item_rect.top() + 4
        return QRect(btn_x, btn_y, btn_w, btn_h)

    def hit_test_burst_button(
        self,
        item_rect: QRect,
        row: int,
        pos: QPoint,
        font: QFont | None = None,
    ) -> bool:
        """Return True if *pos* hits the top-right burst expand/collapse pill on filmstrip row *row*."""
        if self._burst_info_provider is None:
            return False
        info = self._burst_info_provider(row)
        if not info or not info[0]:
            return False
        btn_rect = self.burst_button_rect(item_rect, info[0], font=font)
        return btn_rect.adjusted(-3, -3, 3, 3).contains(pos)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex):  # noqa: N802
        from PySide6.QtCore import QSize

        return QSize(self._item_width, self._item_height)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        # Draw item background / hover / selection border using QSS style without default text/icon
        raw_icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon = raw_icon if isinstance(raw_icon, QIcon) else QIcon(opt.icon)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        opt.icon = QIcon()
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        rect = option.rect.adjusted(5, 4, -5, -3)
        icon_size = option.decorationSize
        icon_w = min(icon_size.width(), rect.width())
        icon_h = min(icon_size.height(), max(32, rect.height() - 32))
        icon_x = rect.x() + max(0, (rect.width() - icon_w) // 2)
        icon_y = rect.y()
        if not icon.isNull():
            icon_rect = QRect(icon_x, icon_y, icon_w, icon_h)
            mode = QIcon.Mode.Selected if (option.state & QStyle.StateFlag.State_Selected) else QIcon.Mode.Normal
            icon.paint(painter, icon_rect, Qt.AlignmentFlag.AlignCenter, mode)

        if text:
            painter.save()
            f = QFont(option.font)
            f.setPointSizeF(self._font_point_size)
            if option.state & QStyle.StateFlag.State_Selected:
                f.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f)
            color_role = (
                opt.palette.ColorRole.HighlightedText
                if (option.state & QStyle.StateFlag.State_Selected)
                else opt.palette.ColorRole.Text
            )
            painter.setPen(opt.palette.color(color_role))
            text_rect = QRect(rect.x(), icon_y + icon_h + 3, rect.width(), max(16, rect.bottom() - (icon_y + icon_h + 2)))
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWrapAnywhere),
                text,
            )
            painter.restore()

        # Crisp clickable top-right burst expand/collapse pill button on stacked filmstrip items
        if self._burst_info_provider is not None:
            info = self._burst_info_provider(index.row())
            if info and info[0]:
                label, is_collapsed, is_expanded = info
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                if is_expanded:
                    ring = QPainterPath()
                    ring.addRoundedRect(QRectF(option.rect.adjusted(2, 2, -2, -2)), 7.0, 7.0)
                    painter.setPen(QPen(QColor(56, 189, 248, 175), 1.3))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawPath(ring)

                btn_rect = self.burst_button_rect(option.rect, label, font=option.font)
                btn_path = QPainterPath()
                btn_path.addRoundedRect(QRectF(btn_rect), btn_rect.height() / 2.0, btn_rect.height() / 2.0)
                if is_collapsed:
                    bg = QColor(42, 30, 10, 238)
                    fg = QColor("#FDE68A")
                    bd = QColor(245, 158, 11, 220)
                else:
                    bg = QColor(10, 34, 52, 234)
                    fg = QColor("#BAE6FD")
                    bd = QColor(56, 189, 248, 205)
                painter.fillPath(btn_path, bg)
                painter.setPen(QPen(bd, 1.0))
                painter.drawPath(btn_path)
                painter.setFont(self._badge_font(option.font))
                painter.setPen(fg)
                painter.drawText(btn_rect, int(Qt.AlignmentFlag.AlignCenter), label)
                painter.restore()


class VirtualPhotoListView(QListView):
    """QListView subclass providing O(1) virtualized rendering + QListWidget-compatible convenience API."""

    itemSelectionChanged = Signal()
    currentRowChanged = Signal(int)
    itemDoubleClicked = Signal(object)
    viewport_rows_changed = Signal(int, int)

    def __init__(self, model: PhotoGalleryModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._gallery_model = model
        self.setModel(model)
        self.setUniformItemSizes(True)
        # SinglePass with uniformItemSizes + gridSize is O(N) arithmetic (~1ms for 2000+ cards)
        # and eliminates Batched-mode scrollbar clamping, hit-test drift, and jumping on burst expand.
        self.setLayoutMode(QListView.LayoutMode.SinglePass)

        sel = self.selectionModel()
        if sel is not None:
            sel.selectionChanged.connect(lambda _s, _d: self.itemSelectionChanged.emit())
            sel.currentChanged.connect(self._on_current_index_changed)
        self.doubleClicked.connect(self._on_index_double_clicked)

        self.verticalScrollBar().valueChanged.connect(self._emit_viewport_range)
        self.horizontalScrollBar().valueChanged.connect(self._emit_viewport_range)

    def _on_current_index_changed(self, current: QModelIndex, _prev: QModelIndex) -> None:
        self.currentRowChanged.emit(current.row() if current.isValid() else -1)

    def _on_index_double_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            self.itemDoubleClicked.emit(_VirtualItemProxy(self, index.row()))

    def _emit_viewport_range(self, _val: int = 0) -> None:
        start, end = self.visible_row_range()
        if end >= start:
            self.viewport_rows_changed.emit(start, end)

    def visible_row_range(self) -> tuple[int, int]:
        """Return approximate (first_visible_row, last_visible_row) inside the viewport."""
        total = self._gallery_model.rowCount()
        if total <= 0:
            return (0, -1)
        vp = self.viewport().rect()
        if vp.width() <= 0 or vp.height() <= 0:
            return (0, min(total - 1, 35))

        gs = self.gridSize()
        cw = max(40, gs.width()) if gs.width() > 0 else 160
        ch = max(40, gs.height()) if gs.height() > 0 else 180
        is_horizontal_strip = (
            self.viewMode() == QListView.ViewMode.ListMode
            and self.flow() == QListView.Flow.LeftToRight
            and not self.isWrapping()
        )
        cols = 1 if is_horizontal_strip else max(1, vp.width() // cw)

        # Probe multiple top-left offsets so hitting cell padding/margins never falls back to row 0
        top_idx = QModelIndex()
        probe_xs = (16, min(max(16, vp.width() - 8), max(24, cw // 2)))
        probe_ys = (16, min(max(16, vp.height() - 8), max(24, ch // 2)))
        for py in probe_ys:
            for px in probe_xs:
                cand = self.indexAt(QPoint(px, py))
                if cand.isValid():
                    top_idx = cand
                    break
            if top_idx.isValid():
                break

        if top_idx.isValid():
            first_row = top_idx.row()
        elif is_horizontal_strip:
            first_row = min(total - 1, max(0, self.horizontalScrollBar().value() // cw))
        else:
            row_line = max(0, self.verticalScrollBar().value() // ch)
            first_row = min(total - 1, row_line * cols)

        bot_idx = QModelIndex()
        bot_xs = (max(16, vp.width() - 16), max(16, vp.width() - max(24, cw // 2)))
        bot_ys = (max(16, vp.height() - 16), max(16, vp.height() - max(24, ch // 2)))
        for py in bot_ys:
            for px in bot_xs:
                cand = self.indexAt(QPoint(px, py))
                if cand.isValid():
                    bot_idx = cand
                    break
            if bot_idx.isValid():
                break

        if bot_idx.isValid():
            last_row = max(first_row, bot_idx.row())
        elif is_horizontal_strip:
            vis_cols = max(1, (vp.width() // cw) + 2)
            last_row = min(total - 1, first_row + vis_cols)
        else:
            vis_rows = max(1, (vp.height() // ch) + 2)
            last_row = min(total - 1, first_row + cols * vis_rows)
        return (max(0, first_row), min(total - 1, max(first_row, last_row)))

    # ---- QListWidget-compatible convenience helpers ----

    def count(self) -> int:
        return self._gallery_model.rowCount()

    def clear(self) -> None:
        self._gallery_model.clear()

    def item(self, row: int) -> _VirtualItemProxy | None:
        if 0 <= row < self._gallery_model.rowCount():
            return _VirtualItemProxy(self, row)
        return None

    def itemAt(self, pos: QPoint) -> _VirtualItemProxy | None:
        idx = self.indexAt(pos)
        if idx.isValid():
            return _VirtualItemProxy(self, idx.row())
        return None

    def visualItemRect(self, item: _VirtualItemProxy | None) -> QRect:
        if item is None:
            return QRect()
        return self.visualRect(self._gallery_model.index(item.row, 0))

    def selectedItems(self) -> list[_VirtualItemProxy]:
        sel = self.selectionModel()
        if sel is None:
            return []
        return [_VirtualItemProxy(self, idx.row()) for idx in sel.selectedIndexes()]

    def selected_rows(self) -> list[int]:
        """Fast O(K) integer row list avoiding N _VirtualItemProxy allocations on large selections."""
        sel = self.selectionModel()
        if sel is None:
            return []
        return [idx.row() for idx in sel.selectedIndexes()]

    def currentRow(self) -> int:
        idx = self.currentIndex()
        return idx.row() if idx.isValid() else -1

    def setCurrentRow(self, row: int) -> None:
        if 0 <= row < self._gallery_model.rowCount():
            idx = self._gallery_model.index(row, 0)
            self.setCurrentIndex(idx)

    def setCurrentItem(self, item: _VirtualItemProxy | None) -> None:
        if item is not None:
            self.setCurrentRow(item.row)

    def scrollToItem(self, item: _VirtualItemProxy | None) -> None:
        if item is not None and 0 <= item.row < self._gallery_model.rowCount():
            self.scrollTo(self._gallery_model.index(item.row, 0))

    def select_rows_batch(self, rows: list[int], *, clear_first: bool = False) -> None:
        """Select many rows in ONE coalesced QItemSelection call instead of N separate select() signals."""
        sel = self.selectionModel()
        if sel is None:
            return
        n = self._gallery_model.rowCount()
        valid = sorted({r for r in rows if 0 <= r < n})
        if not valid:
            if clear_first:
                sel.clearSelection()
            return
        qsel = QItemSelection()
        run_start = valid[0]
        run_end = valid[0]
        for r in valid[1:]:
            if r == run_end + 1:
                run_end = r
            else:
                qsel.select(self._gallery_model.index(run_start, 0), self._gallery_model.index(run_end, 0))
                run_start = r
                run_end = r
        qsel.select(self._gallery_model.index(run_start, 0), self._gallery_model.index(run_end, 0))
        flags = QItemSelectionModel.SelectionFlag.Select
        if clear_first:
            flags = QItemSelectionModel.SelectionFlag.ClearAndSelect
        sel.select(qsel, flags)
        if clear_first:
            sel.setCurrentIndex(
                self._gallery_model.index(valid[0], 0),
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )
