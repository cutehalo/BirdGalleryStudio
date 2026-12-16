"""Reusable China 2-level Administrative Region (Province <-> City/District) selector with Pinyin fuzzy search."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QObject, QRect, QStringListModel, QTimer, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QMouseEvent
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QCompleter

from bird_gallery.china_regions import (
    ALL_CITIES,
    CityEntry,
    format_province_display_name,
    get_city_entry,
    get_province_center,
    list_cities,
    list_provinces,
    normalize_province_name,
    search_cities,
)
from bird_gallery.gui.theme import style_completer_popup
from bird_gallery.taxonomy import compute_pinyin_fields


_PROVINCE_EXTRA_PINYIN: dict[str, tuple[str, str]] = {
    "西藏": ("xz", "xizang"),
    "重庆": ("cq", "chongqing"),
    "陕西": ("sx", "shaanxi"),
}


def _build_province_index() -> list[tuple[str, str, str, str, str, str]]:
    """Return `(canon_name, display_name, short_py_init, short_py_full, full_py_init, full_py_full)`."""
    out: list[tuple[str, str, str, str, str, str]] = []
    for p in list_provinces():
        disp = format_province_display_name(p)
        if p in _PROVINCE_EXTRA_PINYIN:
            s_init, s_full = _PROVINCE_EXTRA_PINYIN[p]
        else:
            s_init, s_full = compute_pinyin_fields(p)
        f_init, f_full = compute_pinyin_fields(disp)
        out.append((p, disp, s_init, s_full, f_init, f_full))
    return out


_PROVINCE_INDEX: list[tuple[str, str, str, str, str, str]] = _build_province_index()


def search_provinces(keyword: str, limit: int = 34) -> list[str]:
    """Fuzzy search China's 34 provinces by Chinese name, Pinyin initials (e.g. 'gd', 'xj'), or full Pinyin.

    Returns UI display names (full official names for the 5 autonomous regions).
    """
    kw = keyword.strip().lower()
    if not kw:
        return [disp for _, disp, *_ in _PROVINCE_INDEX[:limit]]

    norm = normalize_province_name(keyword)
    kw_raw = keyword.strip()
    scored: list[tuple[int, str]] = []
    for canon, disp, s_init, s_full, f_init, f_full in _PROVINCE_INDEX:
        if canon == norm or disp == kw_raw or canon == kw_raw:
            scored.append((0, disp))
        elif (
            disp.startswith(kw_raw)
            or canon.startswith(kw_raw)
            or s_init == kw
            or s_full == kw
            or f_init == kw
            or f_full == kw
        ):
            scored.append((1, disp))
        elif (
            s_init.startswith(kw)
            or s_full.startswith(kw)
            or f_init.startswith(kw)
            or f_full.startswith(kw)
        ):
            scored.append((2, disp))
        elif kw in disp.lower() or kw in s_init or kw in s_full or kw in f_init or kw in f_full:
            scored.append((3, disp))
    scored.sort(key=lambda x: (x[0], len(x[1])))
    return [p for _, p in scored[:limit]]


def _calc_items_popup_width(view: QAbstractItemView | None, items: list[str], *, max_visible: int = 14) -> int:
    """Compute a snug popup width matching the longest item text plus QSS padding & scrollbar."""
    if view is None:
        return 112
    font = QFont(view.font())
    # QSS applies font-size: 12px on completer popups; ensure metrics never underestimate
    if font.pixelSize() < 12 and font.pointSize() < 10:
        font.setPixelSize(13)
    fm = QFontMetrics(font)
    max_text_w = max((fm.horizontalAdvance(s) for s in items if s), default=56)
    sb_w = (max(14, view.verticalScrollBar().sizeHint().width()) + 6) if len(items) > max_visible else 0
    # Account for QSS border(2) + view padding(8) + item horizontal padding(20) + breathing room(14) = 44px
    return max(96, max_text_w + 44 + sb_w)


def _fit_combo_view_width(combo: QComboBox) -> None:
    view = combo.view()
    if view is None:
        return
    items = [combo.itemText(i) for i in range(combo.count()) if combo.itemText(i)]
    w = _calc_items_popup_width(view, items, max_visible=combo.maxVisibleItems())
    view.setTextElideMode(Qt.TextElideMode.ElideNone)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setMinimumWidth(w)
    view.setMaximumWidth(16777215)


def _show_fitted_completer(completer: QCompleter, combo: QComboBox, items: list[str]) -> None:
    popup = completer.popup()
    w = _calc_items_popup_width(popup, items, max_visible=completer.maxVisibleItems())
    if popup is not None:
        popup.setTextElideMode(Qt.TextElideMode.ElideNone)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        popup.setMinimumWidth(w)
        popup.setMaximumWidth(w + 12)
    completer.complete(QRect(0, 0, w, combo.height()))


class ChinaRegionComboLinker(QObject):
    """Attaches 1st/2nd-level linked China administrative region selection + Pinyin search to two QComboBoxes.

    Features:
    - Click dropdown OR type Chinese / Pinyin initials (e.g. `gd` -> `广东`, `sz` -> `深圳市`, `hd` -> `海淀区`).
    - 1st -> 2nd cascade: selecting a province immediately loads its cities/districts into `combo_city`.
    - 2nd -> 1st reverse linkage: typing/selecting a city (even when province is blank) auto-fills its province.
    - Emits `region_changed(province, city, lat, lng)` whenever a valid province or city is chosen so
      callers (such as `MapPickerDialog`) can fly/locate immediately.
    """

    region_changed = Signal(str, str, object, object)  # province, city, lat|None, lng|None

    def __init__(
        self,
        combo_prov: QComboBox,
        combo_city: QComboBox,
        *,
        prov_placeholder: str = "选/搜省(拼音如 gd)",
        city_placeholder: str = "选/搜市(拼音如 sz)",
        empty_prov_label: str = "",
        empty_city_label: str = "",
        on_changed: Callable[[str, str, float | None, float | None], None] | None = None,
    ) -> None:
        super().__init__(combo_prov)
        self.combo_prov = combo_prov
        self.combo_city = combo_city
        self._empty_prov_label = empty_prov_label
        self._empty_city_label = empty_city_label
        self._syncing = False
        self._city_label_map: dict[str, CityEntry] = {}

        if on_changed is not None:
            self.region_changed.connect(on_changed)

        # Configure editable province combo with Pinyin fuzzy completer
        self.combo_prov.setEditable(True)
        self.combo_prov.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo_prov.clear()
        self.combo_prov.addItem(empty_prov_label, "")
        for p in list_provinces():
            self.combo_prov.addItem(format_province_display_name(p), p)
        _fit_combo_view_width(self.combo_prov)
        if self.combo_prov.lineEdit() is not None:
            self.combo_prov.lineEdit().setPlaceholderText(prov_placeholder)
            self.combo_prov.lineEdit().textEdited.connect(self._on_prov_text_edited)
            self.combo_prov.lineEdit().returnPressed.connect(self._commit_typed_province)
            self.combo_prov.lineEdit().installEventFilter(self)

        self._prov_model = QStringListModel(self.combo_prov)
        self._prov_completer = QCompleter(self._prov_model, self.combo_prov)
        self._prov_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._prov_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._prov_completer.setMaxVisibleItems(14)
        self._prov_completer.activated.connect(self._on_prov_completer_activated)
        style_completer_popup(self._prov_completer)
        self.combo_prov.setCompleter(self._prov_completer)
        self.combo_prov.currentIndexChanged.connect(self._on_prov_index_changed)

        # Configure editable city combo with Pinyin fuzzy completer (supports both scoped & nationwide search)
        self.combo_city.setEditable(True)
        self.combo_city.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo_city.clear()
        self.combo_city.addItem(empty_city_label, "")
        _fit_combo_view_width(self.combo_city)
        if self.combo_city.lineEdit() is not None:
            self.combo_city.lineEdit().setPlaceholderText(city_placeholder)
            self.combo_city.lineEdit().textEdited.connect(self._on_city_text_edited)
            self.combo_city.lineEdit().returnPressed.connect(self._commit_typed_city)
            self.combo_city.lineEdit().installEventFilter(self)

        self._city_model = QStringListModel(self.combo_city)
        self._city_completer = QCompleter(self._city_model, self.combo_city)
        self._city_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._city_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._city_completer.setMaxVisibleItems(14)
        self._city_completer.activated.connect(self._on_city_completer_activated)
        style_completer_popup(self._city_completer)
        self.combo_city.setCompleter(self._city_completer)
        self.combo_city.currentIndexChanged.connect(self._on_city_index_changed)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Clicking anywhere in the province/city textbox opens or toggles its dropdown list."""
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            if event.button() == Qt.MouseButton.LeftButton:
                if watched is self.combo_prov.lineEdit():
                    popup = self._prov_completer.popup()
                    if popup is not None and popup.isVisible():
                        popup.hide()
                    else:
                        QTimer.singleShot(0, self._open_prov_dropdown)
                elif watched is self.combo_city.lineEdit():
                    popup = self._city_completer.popup()
                    if popup is not None and popup.isVisible():
                        popup.hide()
                    else:
                        QTimer.singleShot(0, self._open_city_dropdown)
        return super().eventFilter(watched, event)

    def _open_prov_dropdown(self) -> None:
        items = search_provinces("", limit=40)
        self._prov_model.setStringList(items)
        _show_fitted_completer(self._prov_completer, self.combo_prov, items)
        le = self.combo_prov.lineEdit()
        if le is not None and le.text():
            le.selectAll()

    def _open_city_dropdown(self) -> None:
        cur_prov = self.current_province()
        entries = list_cities(cur_prov) if cur_prov else ALL_CITIES
        self._city_label_map.clear()
        labels: list[str] = []
        for ce in entries:
            if cur_prov:
                lbl = ce.city
            else:
                lbl = f"{ce.city} · {format_province_display_name(ce.province)}"
            self._city_label_map[lbl] = ce
            labels.append(lbl)
        self._city_model.setStringList(labels)
        if labels:
            _show_fitted_completer(self._city_completer, self.combo_city, labels)
        le = self.combo_city.lineEdit()
        if le is not None and le.text():
            le.selectAll()

    def refresh_theme(self) -> None:
        style_completer_popup(self._prov_completer)
        style_completer_popup(self._city_completer)

    def current_province(self) -> str:
        txt = self.combo_prov.currentText().strip()
        if txt == self._empty_prov_label:
            return ""
        return normalize_province_name(txt)

    def current_city(self) -> str:
        txt = self.combo_city.currentText().strip()
        if txt == self._empty_city_label:
            return ""
        # Strip optional " · 省" suffix if present
        if " · " in txt:
            txt = txt.split(" · ", 1)[0].strip()
        return txt

    def set_region(self, province: str, city: str = "", *, emit: bool = False) -> None:
        """Programmatically set `(province, city)` and populate the linked city list."""
        prov_norm = normalize_province_name(province)
        city_clean = city.strip()
        self._syncing = True
        try:
            p_idx = self.combo_prov.findData(prov_norm) if prov_norm else 0
            if p_idx >= 0:
                self.combo_prov.setCurrentIndex(p_idx)
            else:
                self.combo_prov.setCurrentText(format_province_display_name(prov_norm))
            if self.combo_prov.lineEdit() is not None:
                self.combo_prov.lineEdit().setCursorPosition(0)

            self._reload_cities_for_province(prov_norm)
            if city_clean:
                c_idx = self.combo_city.findData(city_clean)
                if c_idx < 0:
                    stripped = city_clean.rstrip("市区县州盟")
                    for i in range(1, self.combo_city.count()):
                        item_val = str(self.combo_city.itemData(i) or "")
                        if item_val.startswith(stripped):
                            c_idx = i
                            break
                if c_idx >= 0:
                    self.combo_city.setCurrentIndex(c_idx)
                else:
                    self.combo_city.setCurrentText(city_clean)
            else:
                self.combo_city.setCurrentIndex(0)
            if self.combo_city.lineEdit() is not None:
                self.combo_city.lineEdit().setCursorPosition(0)
        finally:
            self._syncing = False

        if emit:
            self._emit_current_region()

    def _reload_cities_for_province(self, province: str) -> None:
        self.combo_city.clear()
        self.combo_city.addItem(self._empty_city_label, "")
        for ce in list_cities(province):
            self.combo_city.addItem(ce.city, ce.city)
        _fit_combo_view_width(self.combo_city)

    def _emit_current_region(self) -> None:
        prov = self.current_province()
        city = self.current_city()
        lat: float | None = None
        lng: float | None = None
        if city:
            ce = get_city_entry(prov, city)
            if ce is not None:
                prov = ce.province
                lat, lng = ce.lat, ce.lng
        elif prov:
            pc = get_province_center(prov)
            if pc is not None:
                lat, lng = pc[0], pc[1]
        self.region_changed.emit(prov, city, lat, lng)

    # ---------------- Province Handlers ----------------

    def _on_prov_text_edited(self, text: str) -> None:
        if self._syncing:
            return
        kw = text.strip()
        matches = search_provinces(kw, limit=34 if not kw else 14)
        self._prov_model.setStringList(matches)
        if matches:
            _show_fitted_completer(self._prov_completer, self.combo_prov, matches)

    def _on_prov_completer_activated(self, prov: str) -> None:
        QTimer.singleShot(0, lambda p=prov: self.set_region(p, "", emit=True))

    def _commit_typed_province(self) -> None:
        kw = self.combo_prov.currentText().strip()
        if not kw or kw == self._empty_prov_label:
            self.set_region("", "", emit=True)
            return
        matches = search_provinces(kw, limit=1)
        if matches:
            self.set_region(matches[0], "", emit=True)

    def _on_prov_index_changed(self, idx: int) -> None:
        if self._syncing:
            return
        prov = str(self.combo_prov.itemData(idx) or "") if idx >= 0 else ""
        self._syncing = True
        try:
            self._reload_cities_for_province(prov)
            self.combo_city.setCurrentIndex(0)
        finally:
            self._syncing = False
        self._emit_current_region()

    # ---------------- City Handlers (with 2nd -> 1st reverse linkage!) ----------------

    def _on_city_text_edited(self, text: str) -> None:
        if self._syncing:
            return
        kw = text.strip()
        cur_prov = self.current_province()
        if not kw or kw == self._empty_city_label:
            if cur_prov:
                entries = list_cities(cur_prov)
                labels_all = [ce.city for ce in entries]
                self._city_label_map = {ce.city: ce for ce in entries}
                self._city_model.setStringList(labels_all)
                if labels_all:
                    _show_fitted_completer(self._city_completer, self.combo_city, labels_all)
            else:
                self._city_label_map.clear()
                self._city_model.setStringList([])
            return

        scoped = search_cities(kw, province=cur_prov, limit=14) if cur_prov else []
        results = scoped if scoped else search_cities(kw, province="", limit=14)

        self._city_label_map.clear()
        labels: list[str] = []
        for ce in results:
            lbl = (
                ce.city
                if (cur_prov and ce.province == cur_prov)
                else f"{ce.city} · {format_province_display_name(ce.province)}"
            )
            self._city_label_map[lbl] = ce
            labels.append(lbl)

        self._city_model.setStringList(labels)
        if labels:
            _show_fitted_completer(self._city_completer, self.combo_city, labels)

    def _on_city_completer_activated(self, label: str) -> None:
        ce = self._city_label_map.get(label)
        if ce is not None:
            QTimer.singleShot(0, lambda entry=ce: self.set_region(entry.province, entry.city, emit=True))

    def _commit_typed_city(self) -> None:
        kw = self.combo_city.currentText().strip()
        if not kw or kw == self._empty_city_label:
            self._emit_current_region()
            return
        if kw in self._city_label_map:
            ce = self._city_label_map[kw]
            self.set_region(ce.province, ce.city, emit=True)
            return
        cur_prov = self.current_province()
        hits = search_cities(kw, province=cur_prov, limit=1) or search_cities(kw, province="", limit=1)
        if hits:
            self.set_region(hits[0].province, hits[0].city, emit=True)

    def _on_city_index_changed(self, idx: int) -> None:
        if self._syncing:
            return
        city = str(self.combo_city.itemData(idx) or "") if idx >= 0 else ""
        if city:
            self._emit_current_region()
