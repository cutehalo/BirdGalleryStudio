"""Spotlight / Raycast-style Global Command & Pinyin Jump Palette (Ctrl+K).

Features:
- Unified instant search across Actions, Photographed & Taxonomy Bird Species (with rare-kanji pinyin),
  Birding Locations, Albums, and Song-Dynasty Themes.
- Direct species assignment (`Shift+Enter` or dedicated row) when photos are currently selected.
- Custom high-craft QPainter rounded shadow card + custom item delegate matching all 4 themes seamlessly.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

from pypinyin import Style, lazy_pinyin
from PySide6.QtCore import (
    QAbstractListModel,
    QElapsedTimer,
    QEvent,
    QModelIndex,
    QPoint,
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
    QIcon,
    QKeyEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.motion import (
    SpringValue,
    _consume_dt,
    _make_precise_timer,
    sync_timer_to_screen,
)
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import get_active_theme


@dataclass(slots=True)
class CommandPaletteEntry:
    """Single searchable item inside the Ctrl+K Command Palette."""

    entry_id: str
    category: str  # "action" | "species" | "location" | "album" | "theme"
    title: str
    subtitle: str
    badge: str = ""
    shortcut: str = ""
    icon_name: str = ""
    species_cn: str = ""
    search_tokens: str = ""
    priority: int = 0
    action: Callable[[], None] | None = None
    alt_action: Callable[[], None] | None = None  # e.g., Shift+Enter assigns species to selected photos
    alt_hint: str = ""


_SCOPE_TABS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("action", "命令"),
    ("species", "鸟种"),
    ("location", "鸟点"),
    ("album", "相册"),
    ("theme", "外观"),
)

_CATEGORY_LABELS: dict[str, str] = {
    "action": "命令",
    "species": "鸟种",
    "location": "鸟点",
    "album": "相册",
    "theme": "外观",
}


@lru_cache(maxsize=4096)
def _pinyin_tokens(text: str) -> str:
    raw = (text or "").strip().lower()
    if not raw:
        return ""
    try:
        initials = "".join(lazy_pinyin(raw, style=Style.FIRST_LETTER))
        full = "".join(lazy_pinyin(raw, style=Style.NORMAL))
    except Exception:
        initials = ""
        full = ""
    return f"{raw} {initials} {full}".strip()


def _subsequence_match(needle: str, haystack: str) -> bool:
    if not needle:
        return True
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _score_entry(query_low: str, entry: CommandPaletteEntry) -> int:
    """Return >0 relevance score if *entry* matches *query_low*, else 0."""
    if not query_low:
        return 100 + entry.priority

    title_low = entry.title.lower()
    sub_low = entry.subtitle.lower()
    tok_low = entry.search_tokens.lower()

    if title_low == query_low:
        return 1000 + entry.priority
    if title_low.startswith(query_low):
        return 840 + entry.priority
    if query_low in title_low:
        return 720 + entry.priority
    parts = tok_low.split()
    for p in parts:
        if p == query_low:
            return 780 + entry.priority
        if p.startswith(query_low):
            return 640 + entry.priority
    if query_low in tok_low or query_low in sub_low:
        return 520 + entry.priority
    if len(query_low) >= 2 and _subsequence_match(query_low, "".join(parts)):
        return 340 + entry.priority
    return 0


class _CommandPaletteModel(QAbstractListModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[CommandPaletteEntry] = []

    def set_items(self, items: list[CommandPaletteEntry]) -> None:
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._items)

    def entry_at(self, row: int) -> CommandPaletteEntry | None:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        row = index.row()
        if not (0 <= row < len(self._items)):
            return None
        entry = self._items[row]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.title
        if role == Qt.ItemDataRole.UserRole:
            return entry
        return None


_SHARED_STICKERS: StickerIconProvider | None = None


def _get_shared_stickers() -> StickerIconProvider:
    global _SHARED_STICKERS
    if _SHARED_STICKERS is None:
        _SHARED_STICKERS = StickerIconProvider()
    return _SHARED_STICKERS


class _CommandPaletteDelegate(QStyledItemDelegate):
    """High-craft minimalist list row delegate with bird stickers, accent bar, and keycap pills."""

    ROW_H = 50

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stickers = _get_shared_stickers()
        self._icon_cache: dict[tuple[str, str, int], QIcon] = {}

    def clear_icon_cache(self) -> None:
        self._icon_cache.clear()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        return QSize(max(240, option.rect.width()), self.ROW_H)

    def _vector_icon(self, name: str, color_hex: str, size: int = 16) -> QIcon:
        key = (name, color_hex, size)
        ic = self._icon_cache.get(key)
        if ic is None:
            ic = get_svg_icon(name, color=color_hex, size=size)
            self._icon_cache[key] = ic
        return ic

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, CommandPaletteEntry):
            return

        tok = get_active_theme()
        is_sel = bool(option.state & option.state.State_Selected)
        is_hov = bool(option.state & option.state.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        outer = QRectF(option.rect).adjusted(6, 2, -6, -2)
        fluid_bg = isinstance(option.widget, _FluidPaletteListView)
        if is_sel and not fluid_bg:
            bg = QColor(tok.primary_container)
            bg.setAlpha(185 if tok.mode == "dark" else 225)
            painter.setBrush(bg)
            border_c = QColor(tok.primary_border)
            border_c.setAlpha(155 if tok.mode == "dark" else 130)
            painter.setPen(QPen(border_c, 1.0))
            painter.drawRoundedRect(outer, 9.0, 9.0)

            # Left accent indicator pill
            bar = QRectF(outer.left() + 2.0, outer.top() + 10.0, 3.0, outer.height() - 20.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tok.primary))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        elif is_hov and not is_sel:
            hov_c = QColor(tok.popup_hover_bg)
            hov_c.setAlpha(185)
            painter.setBrush(hov_c)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(outer, 9.0, 9.0)

        # 1. Leading icon container (30x30 soft tile or bird sticker)
        icon_box = QRectF(outer.left() + 12.0, outer.center().y() - 15.0, 30.0, 30.0)
        tile_bg = QColor(tok.control_bg if not is_sel else tok.card_bg)
        tile_bg.setAlpha(215 if tok.mode == "dark" else 240)
        painter.setBrush(tile_bg)
        tile_bd = QColor(tok.border_subtle)
        tile_bd.setAlpha(135)
        painter.setPen(QPen(tile_bd, 0.8))
        painter.drawRoundedRect(icon_box, 8.0, 8.0)

        drew_sticker = False
        if entry.species_cn and self._stickers.is_atlas_cached():
            st_ic = self._stickers.get_species_icon(entry.species_cn)
            if st_ic is not None and not st_ic.isNull():
                pm = st_ic.pixmap(24, 24)
                if not pm.isNull():
                    px_r = QRectF(
                        icon_box.center().x() - 12.0,
                        icon_box.center().y() - 12.0,
                        24.0,
                        24.0,
                    )
                    painter.drawPixmap(px_r.toRect(), pm)
                    drew_sticker = True

        if not drew_sticker:
            ic_name = entry.icon_name or {
                "action": "sparkles",
                "species": "book",
                "location": "map_pin",
                "album": "folder",
                "theme": "palette",
            }.get(entry.category, "search")
            ic_color = tok.primary if is_sel else tok.text_secondary
            ic = self._vector_icon(ic_name, ic_color, size=15)
            pm = ic.pixmap(16, 16)
            if not pm.isNull():
                painter.drawPixmap(
                    int(round(icon_box.center().x() - 8.0)),
                    int(round(icon_box.center().y() - 8.0)),
                    pm,
                )

        # 2. Right badges: shortcut keycap + category/count pill
        right_x = outer.right() - 12.0
        key_font = QFont(option.font)
        key_font.setPixelSize(11)
        key_font.setWeight(QFont.Weight.Medium)
        fm_key = QFontMetrics(key_font)

        if entry.shortcut:
            kw = fm_key.horizontalAdvance(entry.shortcut) + 14
            kr = QRectF(right_x - kw, outer.center().y() - 11.0, kw, 22.0)
            kbg = QColor(tok.card_bg if is_sel else tok.control_bg)
            kbg.setAlpha(235)
            painter.setBrush(kbg)
            painter.setPen(QPen(QColor(tok.border_card), 0.9))
            painter.drawRoundedRect(kr, 6.0, 6.0)
            painter.setFont(key_font)
            painter.setPen(QColor(tok.text_secondary))
            painter.drawText(kr, Qt.AlignmentFlag.AlignCenter, entry.shortcut)
            right_x = kr.left() - 7.0

        badge_text = entry.badge or _CATEGORY_LABELS.get(entry.category, "")
        if badge_text:
            bw = fm_key.horizontalAdvance(badge_text) + 14
            br = QRectF(right_x - bw, outer.center().y() - 10.5, bw, 21.0)
            if entry.category == "species" and entry.badge:
                bbg = QColor(tok.primary_container)
                bbg.setAlpha(195 if tok.mode == "dark" else 235)
                bfg = QColor(tok.on_primary_container)
            else:
                bbg = QColor(tok.control_bg)
                bbg.setAlpha(180)
                bfg = QColor(tok.text_muted)
            painter.setBrush(bbg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(br, 10.5, 10.5)
            painter.setFont(key_font)
            painter.setPen(bfg)
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, badge_text)
            right_x = br.left() - 10.0

        # 3. Title + Subtitle
        text_left = icon_box.right() + 11.0
        text_w = max(40.0, right_x - text_left)

        title_font = QFont(option.font)
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold if is_sel else QFont.Weight.Medium)
        fm_title = QFontMetrics(title_font)

        sub_font = QFont(option.font)
        sub_font.setPixelSize(11)
        fm_sub = QFontMetrics(sub_font)

        if entry.subtitle:
            title_r = QRectF(text_left, outer.top() + 6.0, text_w, 20.0)
            sub_r = QRectF(text_left, outer.top() + 26.0, text_w, 16.0)
            painter.setFont(title_font)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(
                title_r,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_title.elidedText(entry.title, Qt.TextElideMode.ElideRight, int(text_w)),
            )
            sub_txt = entry.subtitle
            if is_sel and entry.alt_hint:
                sub_txt = f"{sub_txt}  ·  {entry.alt_hint}"
            painter.setFont(sub_font)
            painter.setPen(QColor(tok.text_secondary if is_sel else tok.text_muted))
            painter.drawText(
                sub_r,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_sub.elidedText(sub_txt, Qt.TextElideMode.ElideRight, int(text_w)),
            )
        else:
            title_r = QRectF(text_left, outer.top(), text_w, outer.height())
            painter.setFont(title_font)
            painter.setPen(QColor(tok.text_primary))
            painter.drawText(
                title_r,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_title.elidedText(entry.title, Qt.TextElideMode.ElideRight, int(text_w)),
            )

        painter.restore()


class _FluidPaletteListView(QListView):
    """Raycast/Linear-style QListView painting a mercury-gliding selection pill behind row content."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pill_y = SpringValue(0.0, stiffness=450.0, damping=33.0)
        self._pill_h = SpringValue(float(_CommandPaletteDelegate.ROW_H), stiffness=450.0, damping=33.0)
        self._pill_initialized = False
        self._snap_next_pill = False
        self._last_pill_dirty: QRect | None = None
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        self.verticalScrollBar().valueChanged.connect(self._snap_to_current)

    def stop_motion(self) -> None:
        self._timer.stop()

    def snap_next_selection(self) -> None:
        self._snap_next_pill = True

    def _snap_to_current(self, *_args) -> None:
        cur = self.currentIndex()
        if not cur.isValid():
            self._pill_initialized = False
            self._timer.stop()
            return
        r = self.visualRect(cur)
        if not r.isEmpty():
            self._pill_y.snap(float(r.top()))
            self._pill_h.snap(float(r.height()))
            self._pill_initialized = True
        self._timer.stop()
        self.viewport().update()

    def sync_pill_to_index(self, index: QModelIndex, *, animate: bool = True) -> None:
        if not index.isValid():
            self._pill_initialized = False
            self._timer.stop()
            self.viewport().update()
            return
        r = self.visualRect(index)
        if r.isEmpty():
            return
        ty = float(r.top())
        th = float(r.height())
        if not animate or not self._pill_initialized or abs(ty - self._pill_y.value) > 420.0:
            self._pill_y.snap(ty)
            self._pill_h.snap(th)
            self._pill_initialized = True
            self._timer.stop()
            self.viewport().update()
            return
        self._pill_y.set_target(ty)
        self._pill_h.set_target(th)
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def currentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:  # noqa: N802
        super().currentChanged(current, previous)
        snap = self._snap_next_pill or not self.isVisible()
        self._snap_next_pill = False
        self.sync_pill_to_index(current, animate=(not snap))

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        prev_dirty = self._last_pill_dirty
        active = self._pill_y.step(dt)
        active |= self._pill_h.step(dt)
        vp = self.viewport()
        stretch = min(7.0, abs(self._pill_y.velocity) * 0.008)
        cur_dirty = QRect(
            0,
            int(self._pill_y.value - stretch - 6.0),
            max(1, vp.width()),
            int(self._pill_h.value + stretch * 2.0 + 12.0),
        )
        self._last_pill_dirty = cur_dirty
        dirty = cur_dirty if prev_dirty is None else prev_dirty.united(cur_dirty)
        clipped = dirty.intersected(vp.rect())
        if not clipped.isEmpty():
            vp.update(clipped)
        if not active:
            self._timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        cur = self.currentIndex()
        if cur.isValid():
            vr = self.visualRect(cur)
            vp = self.viewport()
            if not vr.isEmpty() and vr.intersects(vp.rect()):
                if not self._pill_initialized:
                    self._pill_y.snap(float(vr.top()))
                    self._pill_h.snap(float(vr.height()))
                    self._pill_initialized = True
                tok = get_active_theme()
                stretch = min(7.0, abs(self._pill_y.velocity) * 0.008)
                outer = QRectF(
                    6.0,
                    self._pill_y.value + 2.0 - stretch * 0.25,
                    max(24.0, float(vp.width()) - 12.0),
                    max(24.0, self._pill_h.value - 4.0 + stretch * 0.5),
                )
                painter = QPainter(vp)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                bg = QColor(tok.primary_container)
                bg.setAlpha(185 if tok.mode == "dark" else 225)
                painter.setBrush(bg)
                border_c = QColor(tok.primary_border)
                border_c.setAlpha(155 if tok.mode == "dark" else 130)
                painter.setPen(QPen(border_c, 1.0))
                painter.drawRoundedRect(outer, 9.0, 9.0)

                bar_h = max(14.0, outer.height() - 20.0 + stretch * 0.7)
                bar = QRectF(outer.left() + 2.0, outer.center().y() - bar_h * 0.5, 3.0, bar_h)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(tok.primary))
                painter.drawRoundedRect(bar, 1.5, 1.5)
                painter.end()
        super().paintEvent(event)


class CommandPaletteDialog(QDialog):
    """Frameless floating Spotlight / Raycast Command Palette triggered via Ctrl+K."""

    SHADOW_PAD = 16
    CARD_W = 640
    CARD_FIXED_H = 480

    def __init__(
        self,
        parent: QWidget,
        *,
        static_entries: list[CommandPaletteEntry],
        dynamic_species_provider: Callable[[str], list[CommandPaletteEntry]] | None = None,
        selected_count: int = 0,
        sticker_provider: StickerIconProvider | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CommandPaletteDialog")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Popup
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(False)

        self._static_entries = list(static_entries)
        self._dynamic_species_provider = dynamic_species_provider
        self._selected_count = max(0, int(selected_count))
        self._sticker_provider = sticker_provider
        self._active_scope = "all"
        self._executed_entry: CommandPaletteEntry | None = None
        self._executed_alt = False
        self._backdrop_scrim: QWidget | None = None
        self._bg_cache_key: tuple | None = None
        self._bg_cache_pm: QPixmap | None = None
        self._target_pos = QPoint(0, 0)
        self._entrance_y = SpringValue(0.0, stiffness=380.0, damping=30.0)
        self._entrance_alpha = SpringValue(1.0, stiffness=340.0, damping=28.0)
        self._entrance_clock = QElapsedTimer()
        self._entrance_timer = _make_precise_timer(self, self._tick_entrance)

        self._build_ui()
        self._apply_palette_style()
        self._rebuild_results()
        self._position_on_parent()

    @property
    def executed_entry(self) -> CommandPaletteEntry | None:
        return self._executed_entry

    @property
    def executed_alt(self) -> bool:
        return self._executed_alt

    def refresh_context(
        self,
        *,
        static_entries: list[CommandPaletteEntry],
        dynamic_species_provider: Callable[[str], list[CommandPaletteEntry]] | None = None,
        selected_count: int = 0,
        sticker_provider: StickerIconProvider | None = None,
    ) -> None:
        """Refresh entries & theme in-place so repeated Ctrl+K opens in <10ms with zero QSS rebuild."""
        self._static_entries = list(static_entries)
        self._dynamic_species_provider = dynamic_species_provider
        self._selected_count = max(0, int(selected_count))
        if sticker_provider is not None:
            self._sticker_provider = sticker_provider
            self._delegate._stickers = sticker_provider
        self._executed_entry = None
        self._executed_alt = False

        if self.lbl_sel_pill is not None:
            self.lbl_sel_pill.setVisible(self._selected_count > 0)
            if self._selected_count > 0:
                self.lbl_sel_pill.setText(f"已选 {self._selected_count} 张")

        tok = get_active_theme()
        theme_sig = (tok.skin, tok.mode)
        if getattr(self, "_applied_theme_sig", None) != theme_sig:
            self._bg_cache_key = None
            self._bg_cache_pm = None
            self._apply_palette_style()

        self._active_scope = "all"
        for k, btn in self.scope_buttons.items():
            btn.setChecked(k == "all")
        self.input_edit.blockSignals(True)
        self.input_edit.setText("")
        self.input_edit.blockSignals(False)
        self._rebuild_results()
        self._position_on_parent()

    def _build_ui(self) -> None:
        self.setFixedSize(self.CARD_W + self.SHADOW_PAD * 2, self.CARD_FIXED_H + self.SHADOW_PAD * 2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            self.SHADOW_PAD,
            self.SHADOW_PAD,
            self.SHADOW_PAD,
            self.SHADOW_PAD,
        )
        outer.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("CommandPaletteCard")
        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)
        outer.addWidget(self.card)

        # 1. Search Input Header
        search_bar = QFrame(self.card)
        search_bar.setObjectName("CommandPaletteSearchRow")
        search_bar.setFixedHeight(54)
        sb_lay = QHBoxLayout(search_bar)
        sb_lay.setContentsMargins(16, 8, 14, 8)
        sb_lay.setSpacing(10)

        self.lbl_search_icon = QLabel(search_bar)
        self.lbl_search_icon.setFixedSize(18, 18)
        sb_lay.addWidget(self.lbl_search_icon)

        self.input_edit = QLineEdit(search_bar)
        self.input_edit.setObjectName("CommandPaletteInput")
        self.input_edit.setPlaceholderText("搜索命令、鸟种（支持生僻字拼音）、观鸟点、相册或主题...")
        self.input_edit.setFrame(False)
        self.input_edit.textChanged.connect(self._rebuild_results)
        self.input_edit.installEventFilter(self)
        sb_lay.addWidget(self.input_edit, 1)

        self.lbl_sel_pill = QLabel(f"已选 {self._selected_count} 张", search_bar)
        self.lbl_sel_pill.setObjectName("CommandPaletteSelPill")
        sb_lay.addWidget(self.lbl_sel_pill)
        self.lbl_sel_pill.setVisible(self._selected_count > 0)

        self.lbl_esc_hint = QLabel("ESC", search_bar)
        self.lbl_esc_hint.setObjectName("CommandPaletteKeycap")
        sb_lay.addWidget(self.lbl_esc_hint)

        card_lay.addWidget(search_bar)

        # Hairline divider
        div1 = QFrame(self.card)
        div1.setObjectName("CommandPaletteDivider")
        div1.setFixedHeight(1)
        card_lay.addWidget(div1)

        # 2. Scope Pill Row
        scope_row = QFrame(self.card)
        scope_row.setObjectName("CommandPaletteScopeRow")
        scope_row.setFixedHeight(36)
        sc_lay = QHBoxLayout(scope_row)
        sc_lay.setContentsMargins(14, 5, 14, 5)
        sc_lay.setSpacing(6)

        self.scope_buttons: dict[str, QPushButton] = {}
        for key, label in _SCOPE_TABS:
            btn = QPushButton(label)
            btn.setObjectName("CommandPaletteScopeBtn")
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _c=False, k=key: self.set_scope(k))
            sc_lay.addWidget(btn)
            self.scope_buttons[key] = btn

        sc_lay.addStretch(1)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("CommandPaletteCountLabel")
        sc_lay.addWidget(self.lbl_count)
        card_lay.addWidget(scope_row)

        # 3. Results List
        self._model = _CommandPaletteModel(self)
        self._delegate = _CommandPaletteDelegate(self)
        if self._sticker_provider is not None:
            self._delegate._stickers = self._sticker_provider
        self.list_view = _FluidPaletteListView(self.card)
        self.list_view.setObjectName("CommandPaletteList")
        self.list_view.setModel(self._model)
        self.list_view.setItemDelegate(self._delegate)
        self.list_view.setFrameShape(QFrame.Shape.NoFrame)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setMouseTracking(True)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.list_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_view.clicked.connect(self._on_index_clicked)
        self.list_view.entered.connect(self._on_index_hovered)
        card_lay.addWidget(self.list_view, 1)

        # Empty state label (hidden when results exist)
        self.lbl_empty = QLabel("未找到匹配的命令、鸟种或地点，试试输入拼音首字母（如 ptcn / dj / sb）")
        self.lbl_empty.setObjectName("CommandPaletteEmpty")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setVisible(False)
        card_lay.addWidget(self.lbl_empty, 1)

        # 4. Subtle Footer Shortcut Bar
        div2 = QFrame(self.card)
        div2.setObjectName("CommandPaletteDivider")
        div2.setFixedHeight(1)
        card_lay.addWidget(div2)

        footer = QFrame(self.card)
        footer.setObjectName("CommandPaletteFooter")
        footer.setFixedHeight(30)
        ft_lay = QHBoxLayout(footer)
        ft_lay.setContentsMargins(16, 0, 16, 0)
        ft_lay.setSpacing(14)

        hint_text = "↑↓ 选择   ↵ 执行   Tab 切换分类"
        if self._selected_count > 0:
            hint_text += "   Shift+↵ 鸟种直接归类已选照片"
        lbl_foot = QLabel(hint_text)
        lbl_foot.setObjectName("CommandPaletteFooterText")
        ft_lay.addWidget(lbl_foot)
        ft_lay.addStretch(1)
        lbl_brand = QLabel("Ctrl+K 命令浮岛")
        lbl_brand.setObjectName("CommandPaletteFooterText")
        ft_lay.addWidget(lbl_brand)
        card_lay.addWidget(footer)

    def _apply_palette_style(self) -> None:
        tok = get_active_theme()
        self._applied_theme_sig = (tok.skin, tok.mode)
        ic = get_svg_icon("search", color=tok.primary, size=17)
        self.lbl_search_icon.setPixmap(ic.pixmap(18, 18))
        self._delegate.clear_icon_cache()

        is_dark = tok.mode == "dark"
        footer_bg = tok.sub_header_bg
        self.setStyleSheet(
            f"""
            QFrame#CommandPaletteCard {{
                background-color: transparent;
                border: none;
            }}
            QFrame#CommandPaletteSearchRow, QFrame#CommandPaletteScopeRow {{
                background: transparent;
                border: none;
            }}
            QFrame#CommandPaletteDivider {{
                background-color: {tok.border_subtle};
                border: none;
            }}
            QLineEdit#CommandPaletteInput {{
                background: transparent;
                border: none;
                color: {tok.text_primary};
                font-size: 15px;
                font-weight: 500;
                selection-background-color: {tok.primary};
                selection-color: {tok.on_primary};
                padding: 2px 0px;
            }}
            QLabel#CommandPaletteKeycap {{
                background-color: {tok.control_bg};
                color: {tok.text_muted};
                border: 1px solid {tok.border_card};
                border-radius: 5px;
                padding: 2px 6px;
                font-size: 10px;
                font-weight: 600;
            }}
            QLabel#CommandPaletteSelPill {{
                background-color: {tok.primary_container};
                color: {tok.on_primary_container};
                border: 1px solid {tok.primary_border};
                border-radius: 10px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#CommandPaletteScopeBtn {{
                background-color: transparent;
                color: {tok.text_secondary};
                border: 1px solid transparent;
                border-radius: 11px;
                padding: 2px 10px;
                font-size: 11px;
                font-weight: 500;
                min-height: 22px;
            }}
            QPushButton#CommandPaletteScopeBtn:hover {{
                background-color: {tok.control_hover_bg};
                color: {tok.text_primary};
            }}
            QPushButton#CommandPaletteScopeBtn:checked {{
                background-color: {tok.primary_container};
                color: {tok.on_primary_container};
                border: 1px solid {tok.primary_border};
                font-weight: 600;
            }}
            QLabel#CommandPaletteCountLabel, QLabel#CommandPaletteFooterText, QLabel#CommandPaletteEmpty {{
                color: {tok.text_muted};
                font-size: 11px;
                background: transparent;
            }}
            QListView#CommandPaletteList {{
                background: transparent;
                border: none;
                outline: none;
                padding: 4px 0px;
            }}
            QFrame#CommandPaletteFooter {{
                background-color: {footer_bg};
                border-bottom-left-radius: 14px;
                border-bottom-right-radius: 14px;
            }}
            """
        )

    def _position_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        top_left = parent.mapToGlobal(QPoint(0, 0))
        x = top_left.x() + max(0, (parent.width() - self.width()) // 2)
        y = top_left.y() + max(28, int(parent.height() * 0.13)) - self.SHADOW_PAD
        self._target_pos = QPoint(x, y)
        self.move(self._target_pos)

    def _show_backdrop_scrim(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self._hide_backdrop_scrim()
        tok = get_active_theme()
        scrim = QWidget(parent)
        scrim.setObjectName("CommandPaletteBackdropScrim")
        scrim.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        scrim.setGeometry(parent.rect())
        bg_css = "rgba(0, 0, 0, 76)" if tok.mode == "dark" else "rgba(22, 18, 14, 42)"
        scrim.setStyleSheet(f"background-color: {bg_css};")
        scrim.show()
        scrim.raise_()
        self._backdrop_scrim = scrim

    def _hide_backdrop_scrim(self) -> None:
        scrim = self._backdrop_scrim
        self._backdrop_scrim = None
        if scrim is not None:
            scrim.hide()
            scrim.deleteLater()

    def _start_entrance_motion(self) -> None:
        self._entrance_timer.stop()
        self._entrance_y.snap(-12.0)
        self._entrance_y.set_target(0.0)
        self._entrance_alpha.snap(0.06)
        self._entrance_alpha.set_target(1.0)
        self.move(self._target_pos.x(), self._target_pos.y() - 12)
        self.setWindowOpacity(0.06)
        sync_timer_to_screen(self._entrance_timer, self)
        self._entrance_clock.start()
        self._entrance_timer.start()

    def _tick_entrance(self) -> None:
        dt = _consume_dt(self._entrance_clock)
        active = self._entrance_y.step(dt)
        active |= self._entrance_alpha.step(dt)
        self.move(self._target_pos.x(), self._target_pos.y() + int(round(self._entrance_y.value)))
        self.setWindowOpacity(max(0.0, min(1.0, self._entrance_alpha.value)))
        if not active:
            self._entrance_timer.stop()
            self.move(self._target_pos)
            self.setWindowOpacity(1.0)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._show_backdrop_scrim()
        self._position_on_parent()
        self.list_view.snap_next_selection()
        if self.list_view.currentIndex().isValid():
            self.list_view.sync_pill_to_index(self.list_view.currentIndex(), animate=False)
        self._start_entrance_motion()
        self.input_edit.setFocus(Qt.FocusReason.PopupFocusReason)
        self.input_edit.selectAll()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._entrance_timer.stop()
        self.list_view.stop_motion()
        self.setWindowOpacity(1.0)
        self._hide_backdrop_scrim()
        super().hideEvent(event)

    def _ensure_bg_cache(self) -> QPixmap:
        tok = get_active_theme()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (self.width(), self.height(), tok.skin, tok.mode, round(dpr, 2))
        if self._bg_cache_pm is not None and self._bg_cache_key == key:
            return self._bg_cache_pm

        pw = max(1, int(round(self.width() * dpr)))
        ph = max(1, int(round(self.height() * dpr)))
        pm = QPixmap(pw, ph)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        is_dark = tok.mode == "dark"
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card_rect = QRectF(
            self.SHADOW_PAD,
            self.SHADOW_PAD,
            self.width() - self.SHADOW_PAD * 2,
            self.height() - self.SHADOW_PAD * 2,
        )

        for spread, alpha in ((13, 14), (8, 22), (4, 34)):
            sc = QColor(0, 0, 0, alpha if not is_dark else int(alpha * 1.6))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sc)
            painter.drawRoundedRect(
                card_rect.adjusted(-spread * 0.55, -spread * 0.25 + 4, spread * 0.55, spread * 0.75 + 4),
                14.0 + spread * 0.35,
                14.0 + spread * 0.35,
            )

        surface = QColor(tok.popup_bg)
        surface.setAlpha(248 if is_dark else 252)
        painter.setBrush(surface)
        painter.setPen(QPen(QColor(tok.border_card), 1.1))
        painter.drawRoundedRect(card_rect, 14.0, 14.0)

        hl = QColor(255, 255, 255, 22 if is_dark else 160)
        painter.setPen(QPen(hl, 1.0))
        painter.drawLine(
            QPoint(int(card_rect.left() + 16), int(card_rect.top() + 1)),
            QPoint(int(card_rect.right() - 16), int(card_rect.top() + 1)),
        )
        painter.end()

        self._bg_cache_key = key
        self._bg_cache_pm = pm
        return pm

    def paintEvent(self, event) -> None:  # noqa: N802
        pm = self._ensure_bg_cache()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, pm)

    def set_scope(self, scope: str) -> None:
        if scope not in self.scope_buttons:
            return
        self._active_scope = scope
        for k, btn in self.scope_buttons.items():
            btn.setChecked(k == scope)
        self._rebuild_results()
        self.input_edit.setFocus()

    def cycle_scope(self, step: int = 1) -> None:
        keys = [k for k, _ in _SCOPE_TABS]
        idx = keys.index(self._active_scope) if self._active_scope in keys else 0
        self.set_scope(keys[(idx + step) % len(keys)])

    def _rebuild_results(self) -> None:
        raw_q = self.input_edit.text().strip()
        q_low = raw_q.lower()

        candidates: list[CommandPaletteEntry] = list(self._static_entries)
        # Only query full 11k taxonomy when query has >= 2 chars (or non-ASCII Chinese char) for sub-5ms typing
        need_dyn = bool(raw_q) and (len(raw_q) >= 2 or not raw_q.isascii())
        if self._dynamic_species_provider is not None and need_dyn and self._active_scope in ("all", "species"):
            existing_ids = {e.entry_id for e in candidates}
            for dyn in self._dynamic_species_provider(raw_q):
                if dyn.entry_id not in existing_ids:
                    candidates.append(dyn)
                    existing_ids.add(dyn.entry_id)

        scored: list[tuple[int, int, CommandPaletteEntry]] = []
        for idx, entry in enumerate(candidates):
            if self._active_scope != "all" and entry.category != self._active_scope:
                continue
            sc = _score_entry(q_low, entry)
            if sc > 0:
                scored.append((sc, -idx, entry))

        scored.sort(key=lambda tup: (tup[0], tup[1]), reverse=True)
        limit = 16 if not q_low else 28
        results = [item[2] for item in scored[:limit]]

        self._model.set_items(results)
        has_rows = len(results) > 0
        self.list_view.setVisible(has_rows)
        self.lbl_empty.setVisible(not has_rows)
        self.lbl_count.setText(f"{len(scored)} 项" if scored else "")

        if has_rows:
            self.list_view.snap_next_selection()
            self.list_view.setCurrentIndex(self._model.index(0, 0))

    def _move_selection(self, delta: int) -> None:
        total = self._model.rowCount()
        if total <= 0:
            return
        cur = self.list_view.currentIndex()
        row = cur.row() if cur.isValid() else 0
        nxt = (row + delta) % total
        idx = self._model.index(nxt, 0)
        self.list_view.setCurrentIndex(idx)
        self.list_view.scrollTo(idx)

    def _on_index_hovered(self, index: QModelIndex) -> None:
        if index.isValid():
            self.list_view.setCurrentIndex(index)

    def _on_index_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        self._trigger_row(index.row(), alt=False)

    def _trigger_row(self, row: int, *, alt: bool = False) -> None:
        entry = self._model.entry_at(row)
        if entry is None:
            return
        fn = entry.alt_action if (alt and entry.alt_action is not None) else entry.action
        self._executed_entry = entry
        self._executed_alt = bool(alt and entry.alt_action is not None)
        self.accept()
        if fn is not None:
            QTimer.singleShot(0, fn)

    def trigger_current(self, *, alt: bool = False) -> bool:
        cur = self.list_view.currentIndex()
        if not cur.isValid():
            return False
        self._trigger_row(cur.row(), alt=alt)
        return True

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.input_edit and event.type() == QEvent.Type.KeyPress:
            kev: QKeyEvent = event
            key = kev.key()
            mods = kev.modifiers()
            if key == Qt.Key.Key_Down:
                self._move_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._move_selection(-1)
                return True
            if key == Qt.Key.Key_PageDown:
                self._move_selection(5)
                return True
            if key == Qt.Key.Key_PageUp:
                self._move_selection(-5)
                return True
            if key == Qt.Key.Key_Tab:
                self.cycle_scope(1)
                return True
            if key == Qt.Key.Key_Backtab:
                self.cycle_scope(-1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.trigger_current(alt=bool(mods & Qt.KeyboardModifier.ShiftModifier))
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(watched, event)


def build_command_palette_entries(win) -> tuple[list[CommandPaletteEntry], Callable[[str], list[CommandPaletteEntry]]]:
    """Assemble live actions, photographed species, spots, albums, and theme commands from MainWindow."""
    entries: list[CommandPaletteEntry] = []
    cur_mode = win.center_stack.currentIndex()
    if cur_mode == 0:
        selected = win._get_selected_photos()
    elif cur_mode == 1:
        selected = win._get_filmstrip_selected_photos()
    else:
        selected = []
    sel_count = len(selected)

    def _add_action(
        eid: str,
        title: str,
        subtitle: str,
        fn: Callable[[], None],
        *,
        shortcut: str = "",
        icon_name: str = "sparkles",
        extra_tokens: str = "",
        priority: int = 30,
        category: str = "action",
        badge: str = "",
    ) -> None:
        entries.append(
            CommandPaletteEntry(
                entry_id=eid,
                category=category,
                title=title,
                subtitle=subtitle,
                badge=badge,
                shortcut=shortcut,
                icon_name=icon_name,
                search_tokens=f"{_pinyin_tokens(title)} {extra_tokens}".strip(),
                priority=priority,
                action=fn,
            )
        )

    # 1. Core Actions & Navigation
    _add_action(
        "act:auto_species",
        "自动识鸟（鸟体定位 + 鸟种识别）",
        "先框选鸟体再调用 BirdTrace 分类，按概率分层筛查",
        win.open_auto_species_id_dialog,
        icon_name="sparkles",
        extra_tokens="zdsn ai shibie birdtrace yolo",
        priority=75,
    )
    _add_action(
        "act:focus_detect",
        "对焦检测（双依据鸟体清晰度评估）",
        "批量评估鸟体锐度与相机对焦点命中，绿黄红三色筛选",
        win.open_focus_detect_dialog,
        icon_name="focus",
        extra_tokens="djjc focus sharp qingxi",
        priority=72,
    )
    _add_action(
        "act:compare",
        "双图同步对比选片",
        "并排联动 1:1 / 200% 数毛对比选中照片或连拍组",
        lambda: win.open_compare_dialog(from_filmstrip=(win.center_stack.currentIndex() == 1)),
        shortcut="C",
        icon_name="compare",
        extra_tokens="stdb compare duibi",
        priority=65,
    )
    _add_action(
        "act:mode_grid",
        "切换至网格视图",
        "返回照片网格缩略图工作台",
        lambda: win._switch_center_mode(0),
        shortcut="G",
        icon_name="grid",
        extra_tokens="wg grid wangge",
        priority=58,
    )
    _add_action(
        "act:mode_loupe",
        "切换至查看视图（原图检视）",
        "放大查看当前选中原图及底部胶片栏",
        lambda: win._switch_center_mode(1),
        shortcut="E",
        icon_name="loupe",
        extra_tokens="ck loupe chakan",
        priority=57,
    )
    _add_action(
        "act:mode_guide",
        "切换至个人生涯鸟种图鉴",
        "浏览 1,508 种中国鸟类点亮图鉴与地区统计地图",
        lambda: win._switch_center_mode(2),
        shortcut="B",
        icon_name="book",
        extra_tokens="tj guide tujian life list",
        priority=59,
    )
    _add_action(
        "act:import",
        "导入照片到图库",
        "扫描本地文件夹导入新拍摄的鸟片（支持已整理/未整理）",
        win._prompt_import_folder,
        icon_name="import_folder",
        extra_tokens="drzp import daoru",
        priority=56,
    )
    _add_action(
        "act:checklists",
        "观鸟报告管理（记录中心 / eBird）",
        "同步或导入个人观鸟报告，归类时自动优先提示当日鸟种",
        lambda: win._open_checklist_manager_dialog(),
        icon_name="checklist",
        extra_tokens="gnbg checklist ebird birdreport",
        priority=54,
    )
    _add_action(
        "act:birding_export",
        "观鸟记录导出（.xls / eBird .csv）",
        "按日期 → 观鸟点 → 鸟种导出标准平台记录表",
        win.open_birding_record_export_dialog,
        icon_name="export",
        extra_tokens="gnjl export xls csv",
        priority=52,
    )
    _add_action(
        "act:repository",
        "仓库目录设置与照片入仓",
        "按自定义多级目录规则一键移动/复制照片入仓（支持撤销）",
        lambda: win.open_repository_dialog(),
        icon_name="folder",
        extra_tokens="ckrc repo rucang",
        priority=51,
    )
    _add_action(
        "act:watermark",
        "宋韵博物志水印出图",
        "为选中照片添加宣纸/青瓷/玄墨画框、拉丁学名与朱砂印章",
        lambda: win.open_watermark_studio(),
        icon_name="frame",
        extra_tokens="syct watermark shuiyin",
        priority=50,
    )
    _add_action(
        "act:stealth_share",
        "社媒分享导出（裁切 · 小红书/朋友圈预览 · 隐私脱敏）",
        "手工裁切、实时预览小红书/朋友圈发布效果，清除精确 GPS 并防压糊导出",
        lambda: win.open_stealth_share_dialog(),
        icon_name="shield",
        extra_tokens="smfx shemei fenxiang share xhs wechat pengyouquan xiaohongshu gps tuomin caiqie",
        priority=64,
    )
    _add_action(
        "act:copy_metadata",
        "复制当前照片元数据（鸟种 / 观鸟点 / 标签 / 相册）",
        "勾选样片字段复制到剪贴板，供跨照片批量快速同步",
        lambda: win.copy_photo_metadata(
            from_filmstrip=(win.center_stack.currentIndex() == 1),
            interactive=True,
        ),
        shortcut="Ctrl+Shift+C",
        icon_name="tag",
        extra_tokens="fzyshj fuzhi copy metadata yuanshuju niaozhong didian biaoqian",
        priority=62,
    )
    clip = getattr(win, "_metadata_clipboard", None)
    paste_sub = (
        f"立即套用「{clip.summary_text(win.taxonomy)}」到当前选中照片（支持 Ctrl+Z 撤销）"
        if (clip is not None and clip.selected_fields)
        else "先按 Ctrl+Shift+C 复制一张样片的元数据，再粘贴到目标照片"
    )
    _add_action(
        "act:paste_metadata",
        "粘贴已复制的元数据到选中照片",
        paste_sub,
        lambda: win.paste_photo_metadata(
            from_filmstrip=(win.center_stack.currentIndex() == 1),
        ),
        shortcut="Ctrl+Shift+V",
        icon_name="tag",
        extra_tokens="ztyshj zhantie paste metadata yuanshuju tongbu",
        priority=61 if (clip is not None and clip.selected_fields) else 44,
    )
    _add_action(
        "act:external_edit",
        "在外部后期软件中编辑选中照片（PS / DxO / LR）",
        "一键发送到默认后期软件，导出精修成片后自动继承鸟种/地点/标签",
        lambda: win.open_in_external_editor(),
        shortcut="Ctrl+E",
        icon_name="external_edit",
        extra_tokens="wbhq ps dxo lr lightroom photoshop topaz edit houqi",
        priority=63,
    )
    _add_action(
        "act:sync_edited",
        "扫描并继承外部精修成片元数据",
        "检查当前目录新导出的精修 JPG，自动关联原片并继承鸟种/地点/相册",
        lambda: win.sync_edited_derivatives_now(silent_if_none=False),
        icon_name="refresh",
        extra_tokens="tbjx sync edited jingxiu huiliu",
        priority=49,
    )
    _add_action(
        "act:footprint",
        "观鸟足迹地图与年度报告",
        "点亮全国观鸟足迹并导出 1080×1920 宋韵年度海报",
        win.open_footprint_report_dialog,
        icon_name="map_pin",
        extra_tokens="zj map poster haibao",
        priority=48,
    )
    _add_action(
        "act:locations",
        "鸟点地图与常用观鸟点",
        "管理常用观鸟点、省市坐标与 eBird 热点编号",
        win._open_location_manager_dialog,
        icon_name="map_pin",
        extra_tokens="nddt spot location",
        priority=46,
    )
    _add_action(
        "act:tags",
        "管理自定义特征标签",
        "新增或管理行为/羽态/氛围等鸟类特征标签",
        win.open_tag_manager_dialog,
        icon_name="tag",
        extra_tokens="tzbq tag biaoqian",
        priority=44,
    )
    _add_action(
        "act:zen_mode",
        "切换沉浸看图模式（收起/展开侧栏）",
        "一键隐藏或恢复左右导航与检视面板",
        win.toggle_zen_mode,
        shortcut="Tab",
        icon_name="sidebar_toggle",
        extra_tokens="cjkt zen fullscreen",
        priority=42,
    )
    _add_action(
        "act:focus_point_toggle",
        f"{'关闭' if win._show_focus_point else '开启'}相机对焦点框叠加",
        "在查看页原图上显示或隐藏 Sony / Nikon / Canon 真实对焦点",
        lambda: win.set_show_focus_point_enabled(not win._show_focus_point),
        icon_name="focus",
        extra_tokens="djd af focus point",
        priority=41,
    )
    _exp_params, _ = win.loupe_widget.current_exposure_boost()
    _add_action(
        "act:loupe_exposure_tool",
        "打开/收起快速曝光提亮小工具（暗部识鸟）",
        "非破坏性实时拉高曝光 EV 与暗部，辅助辨认逆光/林下黑鸟并联动 AI 识鸟",
        win.toggle_exposure_tool,
        shortcut="L",
        icon_name="sun",
        extra_tokens="bg tl exposure shadow light anbu shibie tiliang",
        priority=62,
    )
    _add_action(
        "act:loupe_exposure_auto",
        "一键智能提亮暗部主体",
        "自动测算当前鸟体（或框选区域）亮度并匹配最佳曝光与暗部提亮",
        win.trigger_auto_exposure_boost,
        icon_name="sun",
        extra_tokens="zntl auto exposure shadow anbu tiliang",
        priority=58,
    )
    if not _exp_params.is_identity:
        _add_action(
            "act:loupe_exposure_reset",
            f"重置预览曝光提亮（当前 {_exp_params.short_label()}）",
            "将查看页曝光补偿与暗部提亮恢复为原图 0.0 EV",
            win.reset_exposure_boost,
            icon_name="refresh",
            extra_tokens="czbg reset exposure tiliang",
            priority=59,
        )
    _add_action(
        "act:hero_morph_toggle",
        f"{'关闭' if getattr(win, '_hero_transition_enabled', True) else '开启'}共享元素飞入转场动画",
        "切换网格 ↔ 查看 / 图鉴 ↔ 网格的平滑飞入转场动效",
        lambda: win.set_hero_transition_enabled(not getattr(win, "_hero_transition_enabled", True)),
        icon_name="sparkles",
        extra_tokens="zc morph transition animation dongxiao",
        priority=40,
    )
    _add_action(
        "act:settings",
        "打开偏好设置",
        "连拍堆叠、名录标准、主题材质、AI 模型与更新设置",
        win.open_settings_dialog,
        shortcut="Ctrl+,",
        icon_name="settings",
        extra_tokens="phsz settings preferences",
        priority=45,
    )
    _add_action(
        "act:cleanup_missing_photos",
        "扫描并清理缺失原文件记录",
        "扫描图库中本地已删除的原文件记录并一键清理（自动保护未挂载外置盘）",
        win.open_missing_photos_cleanup_dialog,
        icon_name="trash",
        extra_tokens="ql qs sx missing cleanup shixiao qingli quesi",
        priority=46,
    )
    _add_action(
        "act:sort_species_taxonomy",
        "按鸟种分类（目·科）排序",
        "将已定种照片按目→科→种标准分类顺序排至前方，未定种自动后置（无鸟种时保持原序）",
        lambda: win.set_sort_mode("species_taxonomy"),
        icon_name="bird",
        extra_tokens="px nz fl sort species taxonomy order family mu ke",
        priority=57,
    )
    _add_action(
        "act:ui_studio",
        "打开 UI 控件设计工坊",
        "可视化微调按钮、圆角、胶囊与边框质感",
        win.open_ui_studio_dialog,
        icon_name="palette",
        extra_tokens="ui studio gongfang",
        priority=38,
    )
    if win.undo_manager.count > 0:
        _add_action(
            "act:undo",
            f"撤销上一步：{win.undo_manager.latest_description()}",
            f"当前可连续回溯 {win.undo_manager.count} 步操作",
            win.trigger_undo,
            shortcut="Ctrl+Z",
            icon_name="undo",
            extra_tokens="cx undo chexiao",
            priority=68,
        )

    # 2. Song-Dynasty Theme Switches
    theme_specs = [
        ("studio", "dark", "玄墨 · 暗房深色", "Obsidian 暗房低反光深色主题", "xm dark xuanmo"),
        ("nordic", "dark", "松烟 · 雅致墨绿", "Songyan 柔和松烟墨绿深色主题", "sy dark songyan"),
        ("studio", "light", "青瓷 · 宋韵浅青", "Qingci 清润天青色浅色主题", "qc light qingci"),
        ("nordic", "light", "宣纸 · 温润米白", "Xuanzhi 复古宣纸暖白浅色主题", "xz light xuanzhi"),
    ]
    for skin_k, mode_k, t_name, t_desc, t_tok in theme_specs:
        is_cur = (win._ui_skin == skin_k and win._ui_mode == mode_k)
        _add_action(
            f"theme:{skin_k}:{mode_k}",
            f"切换主题：{t_name}",
            t_desc,
            lambda s=skin_k, m=mode_k: win.set_ui_theme(skin=s, mode=m),
            category="theme",
            badge="当前" if is_cur else "主题",
            icon_name="palette",
            extra_tokens=f"zhuti theme {t_tok}",
            priority=22 if not is_cur else 15,
        )

    # 3. Photographed Species in Gallery (with direct jump + Shift+Enter quick assign!)
    def _assign_species_to_selected(sp_cn: str) -> None:
        cur_m = win.center_stack.currentIndex()
        if cur_m == 0:
            cur_sel = win._get_selected_photos()
        elif cur_m == 1:
            cur_sel = win._get_filmstrip_selected_photos()
        else:
            cur_sel = []
        ids = win.catalog.ensure_indexed(cur_sel)
        if not ids:
            win._notify_toast("请先在网格或胶片栏中选中至少 1 张照片")
            return
        with win.undo_manager.record(ids, f"命令浮岛归类「{sp_cn}」"):
            win.catalog.assign_species(ids, sp_cn)
        win._on_photos_modified(f"✓ 已将 {len(ids)} 张照片归类为「{sp_cn}」")

    lit_species_names: set[str] = set()
    try:
        summaries = win.db.get_photographed_species_summary()
    except Exception:
        summaries = []

    for row in summaries:
        raw_cn = str(row.get("species_cn") or "").strip()
        if not raw_cn:
            continue
        sci = str(row.get("scientific_name") or "").strip()
        disp_cn = win.taxonomy.display_name_for(raw_cn, sci)
        cnt = int(row.get("photo_count") or 0)
        lit_species_names.add(disp_cn)
        taxon = win.taxonomy.lookup_by_cn(disp_cn) or win.taxonomy.lookup_by_cn(raw_cn) or (
            win.taxonomy.lookup(sci) if sci else None
        )
        if taxon is not None:
            py_tok = f"{disp_cn} {raw_cn} {taxon.pinyin_initials} {taxon.pinyin_full} {taxon.scientific_name} {taxon.common_name_en}"
        else:
            py_tok = f"{_pinyin_tokens(disp_cn)} {sci}"
        entries.append(
            CommandPaletteEntry(
                entry_id=f"sp:view:{disp_cn}",
                category="species",
                title=disp_cn,
                subtitle=f"{sci or '已点亮鸟种'} · 回车查看该鸟种照片",
                badge=f"{cnt} 张",
                species_cn=disp_cn,
                search_tokens=py_tok.strip(),
                priority=min(62, 26 + cnt),
                action=lambda sp=disp_cn: win._jump_to_species_photos(sp),
                alt_action=(lambda sp=disp_cn: _assign_species_to_selected(sp)) if sel_count > 0 else None,
                alt_hint=f"Shift+↵ 标为已选 {sel_count} 张" if sel_count > 0 else "",
            )
        )

    # 4. Birding Locations / Spots
    try:
        locs = win.catalog.get_location_albums()
    except Exception:
        locs = []
    from bird_gallery.models import FilterQuery

    for loc_key, loc_label, cnt in locs:
        if loc_key == "__unlocated__" or not loc_label:
            continue
        entries.append(
            CommandPaletteEntry(
                entry_id=f"loc:{loc_key}",
                category="location",
                title=loc_label,
                subtitle="观鸟点照片筛选",
                badge=f"{cnt} 张",
                icon_name="map_pin",
                search_tokens=f"{_pinyin_tokens(loc_label)} dian spot location",
                priority=min(48, 20 + cnt),
                action=lambda lk=loc_key, lb=loc_label: win._on_nav_filter_selected(
                    FilterQuery(location_key=lk), f"观鸟点：{lb}"
                ),
            )
        )

    # 5. Custom Virtual Albums
    try:
        albums = win.catalog.list_albums()
    except Exception:
        albums = []
    for alb in albums:
        entries.append(
            CommandPaletteEntry(
                entry_id=f"alb:{alb.album_id}",
                category="album",
                title=alb.name,
                subtitle="自定义虚拟相册",
                badge=f"{alb.photo_count} 张",
                icon_name="folder",
                search_tokens=f"{_pinyin_tokens(alb.name)} album xiangce",
                priority=32,
                action=lambda aid=alb.album_id, aname=alb.name: win._on_nav_filter_selected(
                    FilterQuery(album_id=aid), f"相册：{aname}"
                ),
            )
        )

    # 6. Dynamic Taxonomy Search Provider (China-first 1,508 entries for ~3ms typing, global fallback only if <3 hits)
    def _dynamic_species_search(query: str) -> list[CommandPaletteEntry]:
        q = (query or "").strip()
        if not q:
            return []
        hits = win.taxonomy.search(q, china_only=True, limit=10)
        if len(hits) < 3:
            hits = win.taxonomy.search(q, china_only=False, limit=10)
        dyn_entries: list[CommandPaletteEntry] = []
        for rank, tax in enumerate(hits):
            disp_cn = win.taxonomy.display_name_for(tax.common_name_cn, tax.scientific_name)
            if sel_count > 0:
                dyn_entries.append(
                    CommandPaletteEntry(
                        entry_id=f"sp:assign:{disp_cn}",
                        category="species",
                        title=f"归类为「{disp_cn}」",
                        subtitle=f"{tax.scientific_name} · {tax.family_cn} · 将已选 {sel_count} 张照片标为此鸟种",
                        badge="一键归类",
                        species_cn=disp_cn,
                        search_tokens=f"{disp_cn} {tax.pinyin_initials} {tax.pinyin_full} {tax.scientific_name} {q}",
                        priority=55 - rank,
                        action=lambda sp=disp_cn: _assign_species_to_selected(sp),
                    )
                )
            elif disp_cn not in lit_species_names:
                dyn_entries.append(
                    CommandPaletteEntry(
                        entry_id=f"sp:guide:{disp_cn}",
                        category="species",
                        title=disp_cn,
                        subtitle=f"{tax.scientific_name} · {tax.order_cn} > {tax.family_cn} · 尚未点亮（前往图鉴查看）",
                        badge="未点亮",
                        species_cn=disp_cn,
                        search_tokens=f"{disp_cn} {tax.pinyin_initials} {tax.pinyin_full} {tax.scientific_name} {q}",
                        priority=25 - rank,
                        action=lambda sp=disp_cn: _open_species_in_guide(win, sp),
                    )
                )
        return dyn_entries

    return entries, _dynamic_species_search


def _open_species_in_guide(win, species_cn: str) -> None:
    win._switch_center_mode(2)
    if hasattr(win, "field_guide_view") and hasattr(win.field_guide_view, "search_edit"):
        win.field_guide_view.search_edit.setText(species_cn)
