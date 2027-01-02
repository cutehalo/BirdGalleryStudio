"""Unified table beautification, pixel-aligned headers, interactive column resizing, and type-aware sorting."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Any, Callable, Sequence

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QGroupBox,
    QHeaderView,
    QMainWindow,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QWidget,
)

from bird_gallery.gui.theme import ThemeTokens, get_active_theme

SORT_VALUE_ROLE = int(Qt.ItemDataRole.UserRole) + 77
SORT_TYPE_ROLE = int(Qt.ItemDataRole.UserRole) + 78

# Leading decorative symbols stripped when comparing text alphabetically
_DECORATIVE_PREFIX_RE = re.compile(r"^[✓✔★⭐📍📋📷🔍🖼📌●·\s]+")

# ISO / slash / dot / Chinese date & datetime patterns
_DATE_RE = re.compile(
    r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})日?"
    r"(?:[T\s]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?"
)

# File size pattern (e.g. "23.5 MB", "820 KB")
_SIZE_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB)\s*$", re.IGNORECASE)
_SIZE_MULT = {
    "b": 1.0,
    "kb": 1024.0,
    "mb": 1024.0 ** 2,
    "gb": 1024.0 ** 3,
    "tb": 1024.0 ** 4,
}

# Generic signed decimal number (handles "#14", "12 种", "3.4km · L123", "(25张)")
_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_NATURAL_CHUNK_RE = re.compile(r"(\d+)")


def parse_date_sort_value(text: str) -> tuple[int, int, int, int, int, int] | None:
    """Extract a canonical `(Y, M, D, h, m, s)` tuple from common date/datetime strings."""
    s = (text or "").strip()
    if not s or s in ("-", "—", "未知"):
        return None
    m = _DATE_RE.search(s)
    if not m:
        return None
    try:
        return (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4) or 0),
            int(m.group(5) or 0),
            int(m.group(6) or 0),
        )
    except ValueError:
        return None


def parse_number_sort_value(text: str) -> float | None:
    """Extract numeric magnitude from plain numbers, unit counts ('12 种'), IDs ('#14'), distances, or sizes."""
    s = (text or "").strip()
    if not s or s in ("-", "—", "X", "x", "未知"):
        return None
    sm = _SIZE_RE.match(s)
    if sm:
        try:
            return float(sm.group(1)) * _SIZE_MULT[sm.group(2).lower()]
        except ValueError:
            pass
    nm = _NUM_RE.search(s)
    if nm:
        try:
            return float(nm.group(1))
        except ValueError:
            return None
    return None


@lru_cache(maxsize=4096)
def _text_collation_key(raw: str) -> tuple[tuple[int, object], ...]:
    """Build a natural, case-insensitive, Chinese Pinyin-aware text sort key.

    Strips leading decorative icons (e.g. '⭐ ', '✓ ') so names sort by their real text,
    collates Chinese characters A->Z via Pinyin when available, and compares embedded
    integers naturally ('DSC2.JPG' < 'DSC10.JPG').
    """
    cleaned = _DECORATIVE_PREFIX_RE.sub("", (raw or "").strip())
    if not cleaned or cleaned in ("-", "—"):
        return ()

    # Lazy Pinyin conversion for Chinese characters so Chinese text sorts naturally A->Z
    has_cjk = any("\u3400" <= ch <= "\u9fff" for ch in cleaned)
    normalized = cleaned.lower()
    if has_cjk:
        try:
            from pypinyin import Style, lazy_pinyin

            py_parts = lazy_pinyin(cleaned, style=Style.NORMAL, errors="default")
            normalized = "".join(p.lower() for p in py_parts)
        except Exception:
            normalized = cleaned.lower()

    tokens: list[tuple[int, object]] = []
    for chunk in _NATURAL_CHUNK_RE.split(normalized):
        if not chunk:
            continue
        if chunk.isdigit():
            tokens.append((0, int(chunk)))
        else:
            tokens.append((1, chunk))
    # Stable tiebreaker on original stripped string
    tokens.append((2, cleaned.lower()))
    return tuple(tokens)


def compute_sort_key(
    text: str,
    *,
    sort_type: str = "auto",
    explicit_value: Any = None,
) -> tuple[int, Any, tuple[tuple[int, object], ...]]:
    """Compute a strongly typed, always-comparable sort key for date / number / text columns."""
    st = (sort_type or "auto").lower()
    text_key = _text_collation_key(text)

    if st == "date":
        if isinstance(explicit_value, tuple):
            return (1, explicit_value, text_key)
        dt = parse_date_sort_value(str(explicit_value) if explicit_value is not None else text)
        if dt is not None:
            return (1, dt, text_key)
        return (0, (0, 0, 0, 0, 0, 0), text_key)

    if st == "number":
        if isinstance(explicit_value, (int, float)) and not isinstance(explicit_value, bool):
            return (1, float(explicit_value), text_key)
        num = parse_number_sort_value(str(explicit_value) if explicit_value is not None else text)
        if num is not None:
            return (1, num, text_key)
        return (0, float("-inf"), text_key)

    if st == "text":
        val_str = str(explicit_value) if explicit_value is not None else text
        tk = _text_collation_key(val_str)
        return (1 if tk else 0, tk, tk)

    # Auto mode: detect date -> pure/unit number -> natural text
    if isinstance(explicit_value, (int, float)) and not isinstance(explicit_value, bool):
        return (2, float(explicit_value), text_key)
    dt = parse_date_sort_value(text)
    if dt is not None:
        return (3, dt, text_key)
    if _SIZE_RE.match((text or "").strip()) or re.match(r"^\s*#?[+-]?\d+(?:\.\d+)?\s*(?:种|张|个|篇|次|km|%)?\s*$", (text or "").strip(), re.IGNORECASE):
        num = parse_number_sort_value(text)
        if num is not None:
            return (2, num, text_key)
    return (1 if text_key else 0, text_key, text_key)


class SortableTableWidgetItem(QTableWidgetItem):
    """QTableWidgetItem with intelligent Date / Number / Pinyin-Text comparison."""

    def __init__(
        self,
        text: str = "",
        *,
        sort_type: str = "auto",
        sort_value: Any = None,
    ) -> None:
        super().__init__(text)
        self.setData(SORT_TYPE_ROLE, sort_type)
        if sort_value is not None:
            self.setData(SORT_VALUE_ROLE, sort_value)

    def _sort_tuple(self) -> tuple[int, Any, tuple[tuple[int, object], ...]]:
        st = self.data(SORT_TYPE_ROLE)
        if not st:
            tbl = self.tableWidget()
            if tbl is not None:
                col_types = tbl.property("_column_sort_types")
                col = self.column()
                if isinstance(col_types, (list, tuple)) and 0 <= col < len(col_types):
                    st = col_types[col]
        return compute_sort_key(
            self.text(),
            sort_type=str(st or "auto"),
            explicit_value=self.data(SORT_VALUE_ROLE),
        )

    def __lt__(self, other: QTableWidgetItem) -> bool:
        k1 = self._sort_tuple()
        if isinstance(other, SortableTableWidgetItem):
            k2 = other._sort_tuple()
        else:
            st = str(self.data(SORT_TYPE_ROLE) or "auto")
            k2 = compute_sort_key(other.text(), sort_type=st)
        try:
            return k1 < k2
        except TypeError:
            return (k1[0], str(k1[1]), k1[2]) < (k2[0], str(k2[1]), k2[2])


def make_table_item(
    text: str,
    *,
    sort_type: str = "auto",
    sort_value: Any = None,
    align: Qt.AlignmentFlag | None = None,
    foreground: QColor | None = None,
    user_data: Any = None,
    tooltip: str = "",
) -> SortableTableWidgetItem:
    """Create a polished SortableTableWidgetItem with optional alignment, color, and UserRole data."""
    item = SortableTableWidgetItem(text, sort_type=sort_type, sort_value=sort_value)
    if align is not None:
        item.setTextAlignment(align)
    if foreground is not None:
        item.setForeground(foreground)
    if user_data is not None:
        item.setData(Qt.ItemDataRole.UserRole, user_data)
    if tooltip:
        item.setToolTip(tooltip)
    return item


class CrispTableHeaderView(QHeaderView):
    """Borderless, pixel-aligned horizontal header with crisp theme-tinted vector sort arrows."""

    def __init__(self, parent: QTableWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setHighlightSections(False)
        self.setSectionsClickable(True)
        self.setSortIndicatorShown(True)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumSectionSize(36)
        self.setFixedHeight(32)
        self._non_sortable: set[int] = set()

    def set_non_sortable_columns(self, cols: Sequence[int]) -> None:
        self._non_sortable = set(cols)

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        # Suppress Qt's tiny native sort indicator and draw our own crisp theme-colored arrow
        was_shown = self.isSortIndicatorShown()
        active_sort_col = self.sortIndicatorSection() if was_shown else -1
        sort_order = self.sortIndicatorOrder()

        if was_shown:
            self.setSortIndicatorShown(False)
        try:
            super().paintSection(painter, rect, logical_index)
        finally:
            if was_shown:
                self.setSortIndicatorShown(True)

        if (
            was_shown
            and logical_index == active_sort_col
            and logical_index not in self._non_sortable
            and rect.width() >= 28
        ):
            tok = get_active_theme()
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tok.primary))
            cx = float(rect.right() - 12)
            cy = float(rect.center().y()) + 0.5
            if sort_order == Qt.SortOrder.AscendingOrder:
                tri = QPolygonF([
                    QPointF(cx, cy - 3.5),
                    QPointF(cx - 4.0, cy + 2.5),
                    QPointF(cx + 4.0, cy + 2.5),
                ])
            else:
                tri = QPolygonF([
                    QPointF(cx - 4.0, cy - 2.5),
                    QPointF(cx + 4.0, cy - 2.5),
                    QPointF(cx, cy + 3.5),
                ])
            painter.drawPolygon(tri)
            painter.restore()


class TableSortController:
    """Manages clickable column sorting (date/number/text) without interfering with row repopulation."""

    def __init__(
        self,
        table: QTableWidget,
        column_types: Sequence[str],
        *,
        non_sortable_columns: Sequence[int] = (),
        on_after_sort: Callable[[int, Qt.SortOrder], None] | None = None,
    ) -> None:
        self.table = table
        self.column_types = tuple(column_types)
        self.non_sortable = set(non_sortable_columns)
        self._on_after_sort = on_after_sort
        self.active_column: int = -1
        self.active_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder

        hdr = table.horizontalHeader()
        if isinstance(hdr, CrispTableHeaderView):
            hdr.set_non_sortable_columns(non_sortable_columns)
        hdr.setSortIndicatorShown(False)
        hdr.sectionClicked.connect(self.on_section_clicked)

    def on_section_clicked(self, logical_index: int) -> None:
        if logical_index in self.non_sortable or logical_index < 0 or logical_index >= self.table.columnCount():
            return
        if self.active_column == logical_index:
            next_order = (
                Qt.SortOrder.DescendingOrder
                if self.active_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            col_type = self.column_types[logical_index] if logical_index < len(self.column_types) else "text"
            # Date & Number columns default to descending (newest / largest first); Text defaults to A->Z
            next_order = (
                Qt.SortOrder.DescendingOrder
                if col_type in ("date", "number")
                else Qt.SortOrder.AscendingOrder
            )
        self.sort_by(logical_index, next_order)

    def sort_by(self, column: int, order: Qt.SortOrder) -> None:
        if column in self.non_sortable or column < 0 or column >= self.table.columnCount():
            return
        self.active_column = column
        self.active_order = order
        hdr = self.table.horizontalHeader()
        hdr.setSortIndicatorShown(True)
        hdr.setSortIndicator(column, order)
        self.table.sortItems(column, order)
        if self._on_after_sort is not None:
            self._on_after_sort(column, order)

    def reapply_if_sorted(self) -> None:
        if self.active_column >= 0:
            self.sort_by(self.active_column, self.active_order)


class _RoundedTableFrameOverlay(QWidget):
    """Mouse-transparent anti-aliased rounded corner mask & seamless border overlay for QTableView/QTableWidget.

    In Qt6, child QHeaderView, viewport rows (including bottom selected/alternating rows), and scrollbars paint
    90-degree square corners that protrude over a rounded QTableWidget border. This zero-idle-CPU overlay paints
    the 4 anti-aliased outer corner spandrels in the exact enclosing container background color and seals the
    outer rounded frame cleanly on top of all child widgets.
    """

    def __init__(self, table: QTableView) -> None:
        super().__init__(table)
        self._table = table
        self.setObjectName("RoundedTableFrameOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setGeometry(table.rect())
        self.raise_()
        table.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._table:
            et = event.type()
            if et in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._table.rect())
                self.raise_()
                self.update()
            elif et in (
                QEvent.Type.StyleChange,
                QEvent.Type.PaletteChange,
                QEvent.Type.ChildAdded,
                QEvent.Type.LayoutRequest,
            ):
                self.raise_()
                self.update()
        return False

    def _resolve_outer_bg(self, tok: ThemeTokens) -> QColor:
        """Resolve the exact background color immediately behind this table so corner cutouts are invisible."""
        w = self._table.parentWidget()
        while w is not None:
            obj = w.objectName()
            if obj in ("InspectorCard", "SelectionHeroCard", "FieldGuideHero", "CommandPaletteCard") or isinstance(
                w, QGroupBox
            ):
                return QColor(tok.card_bg)
            if obj in ("NavSidebarPanel", "InspectorSidebarPanel"):
                return QColor(tok.chrome_bg)
            if obj in ("CentralStage", "FieldGuideView", "RegionalMapView"):
                return QColor(tok.stage_bg)
            if obj in ("TopHeaderBar", "LoupeTopBar", "CenterSubHeader") or isinstance(
                w, (QTabWidget, QDialog, QMainWindow)
            ):
                return QColor(tok.chrome_bg)
            w = w.parentWidget()
        return QColor(tok.chrome_bg)

    def paintEvent(self, _event) -> None:  # noqa: N802
        w = float(self.width())
        h = float(self.height())
        if w < 4.0 or h < 4.0:
            return
        tok = get_active_theme()
        radius = min(float(tok.radius_card), w * 0.5, h * 0.5)
        if radius <= 0.5:
            return

        outer_bg = self._resolve_outer_bg(tok)
        has_border = int(tok.card_border_px) > 0
        inset = 0.5 if has_border else 0.0
        inner_r = max(0.0, radius - inset)

        full_path = QPainterPath()
        full_path.addRect(QRectF(-0.5, -0.5, w + 1.0, h + 1.0))

        inner_path = QPainterPath()
        inner_path.addRoundedRect(QRectF(inset, inset, w - inset * 2.0, h - inset * 2.0), inner_r, inner_r)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # 1. Clip protruding square corners of QHeaderView, viewport rows & scrollbars with anti-aliased spandrels
        p.fillPath(full_path.subtracted(inner_path), outer_bg)
        # 2. Seal the rounded outer border cleanly over the clipped corners
        if has_border:
            pen = QPen(QColor(tok.border_card), max(1.0, float(tok.card_border_px)))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(inner_path)
        p.end()


def install_rounded_table_frame(table: QTableView) -> _RoundedTableFrameOverlay:
    """Attach the anti-aliased rounded corner mask & border overlay onto a QTableView/QTableWidget."""
    existing = getattr(table, "_rounded_frame_overlay", None)
    if isinstance(existing, _RoundedTableFrameOverlay):
        existing.setGeometry(table.rect())
        existing.raise_()
        existing.update()
        return existing
    ov = _RoundedTableFrameOverlay(table)
    table._rounded_frame_overlay = ov  # type: ignore[attr-defined]
    return ov


def configure_modern_table(
    table: QTableWidget,
    *,
    column_types: Sequence[str],
    initial_widths: Sequence[int | None] | None = None,
    fixed_columns: dict[int, int] | None = None,
    non_sortable_columns: Sequence[int] = (),
    stretch_last: bool = True,
    row_height: int = 32,
    on_after_sort: Callable[[int, Qt.SortOrder], None] | None = None,
) -> TableSortController:
    """Apply unified borderless-header alignment, draggable column widths, and smart column sorting."""
    fixed_map = dict(fixed_columns or {})
    table.setProperty("_column_sort_types", list(column_types))

    hdr = CrispTableHeaderView(table)
    table.setHorizontalHeader(hdr)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.setAlternatingRowColors(True)
    table.setShowGrid(True)
    table.setFrameShape(QFrame.Shape.StyledPanel)
    table.setWordWrap(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    # Keep Qt auto-sort off so programmatic repopulation never scrambles rows; controller sorts explicitly
    table.setSortingEnabled(False)

    col_count = table.columnCount()
    for col in range(col_count):
        if col in fixed_map:
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, fixed_map[col])
        else:
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            if initial_widths and col < len(initial_widths) and initial_widths[col]:
                table.setColumnWidth(col, int(initial_widths[col]))

    hdr.setStretchLastSection(stretch_last)

    ctrl = TableSortController(
        table,
        column_types,
        non_sortable_columns=non_sortable_columns,
        on_after_sort=on_after_sort,
    )
    table._sort_controller = ctrl  # type: ignore[attr-defined]
    install_rounded_table_frame(table)
    from bird_gallery.gui.motion_preview_18 import install_fluid_table_row_tracker

    install_fluid_table_row_tracker(table)
    return ctrl
