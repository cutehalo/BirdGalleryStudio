"""Three-column cascading dialog for exporting archived birding records to BirdReport (Zheng 4th .xls)
or eBird (AviList official 19-column Record Format Extended .csv) with automatic taxonomy translation.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIntValidator, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.birding_export import (
    PLATFORM_BIRDREPORT,
    PLATFORM_EBIRD,
    ResolvedPlatformSpecies,
    build_birding_export_filename,
    export_birding_records_ebird_csv,
    export_birding_records_xls,
    resolve_species_for_platform,
)
from bird_gallery.china_regions import PROVINCE_TO_EBIRD_CODE, normalize_province_name
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.table_utils import SortableTableWidgetItem, configure_modern_table
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme
from bird_gallery.taxonomy import TaxonomyMapper


class _CascadingSelectDelegate(QStyledItemDelegate):
    """High-contrast persistent selection highlight delegate for Date & Birding Spot columns."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        tok = get_active_theme()

        lst = self.parent()
        is_current = isinstance(lst, QListWidget) and lst.currentRow() == index.row()
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected) or is_current
        is_hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row_rect = QRectF(opt.rect).adjusted(3.0, 2.0, -3.0, -2.0)
        rad = min(float(tok.radius_item), row_rect.height() / 2.0)

        if is_selected:
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            painter.fillPath(path, QColor(tok.primary_container))
            painter.setPen(QPen(QColor(tok.primary_border), 1.0))
            painter.drawPath(path)

            bar_h = max(12.0, row_rect.height() - 10.0)
            bar_rect = QRectF(row_rect.left() + 3.5, row_rect.center().y() - bar_h / 2.0, 3.0, bar_h)
            bar_path = QPainterPath()
            bar_path.addRoundedRect(bar_rect, 1.5, 1.5)
            painter.fillPath(bar_path, QColor(tok.primary))
        elif is_hovered:
            hov_bg = QColor(255, 255, 255, 16) if tok.is_dark else QColor(15, 23, 42, 13)
            path = QPainterPath()
            path.addRoundedRect(row_rect, rad, rad)
            painter.fillPath(path, hov_bg)

        text_font = QFont(opt.font)
        if is_selected:
            text_font.setWeight(QFont.Weight.Bold)
        painter.setFont(text_font)
        painter.setPen(QColor(tok.on_primary_container if is_selected else tok.text_primary))

        left_pad = 13 if is_selected else 10
        right_pad = 24 if is_selected else 10
        text_rect = QRect(
            int(row_rect.left()) + left_pad,
            int(row_rect.top()),
            max(20, int(row_rect.width()) - left_pad - right_pad),
            int(row_rect.height()),
        )
        elided = painter.fontMetrics().elidedText(opt.text or "", Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

        if is_selected:
            chk_font = QFont(opt.font)
            chk_font.setWeight(QFont.Weight.Bold)
            painter.setFont(chk_font)
            painter.setPen(QColor(tok.primary))
            painter.drawText(
                QRect(int(row_rect.right()) - 20, int(row_rect.top()), 16, int(row_rect.height())),
                int(Qt.AlignmentFlag.AlignCenter),
                "✓",
            )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        sz = super().sizeHint(option, index)
        return QSize(sz.width(), max(32, sz.height() + 6))


class _QuantityEditDelegate(QStyledItemDelegate):
    """Compact zero-clipping numeric editor delegate for the Quantity column in the export table."""

    def createEditor(self, parent, option, index):  # noqa: N802
        tok = get_active_theme()
        editor = QLineEdit(parent)
        editor.setValidator(QIntValidator(1, 99999, editor))
        editor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        editor.setFrame(False)
        editor.setStyleSheet(
            f"QLineEdit {{"
            f"  background-color: {tok.input_bg};"
            f"  color: {tok.text_primary};"
            f"  border: 1.5px solid {tok.primary};"
            f"  border-radius: 5px;"
            f"  padding: 0px 4px;"
            f"  margin: 0px;"
            f"  min-height: 0px;"
            f"  font-size: 13px;"
            f"  font-weight: 600;"
            f"}}"
        )
        return editor

    def setEditorData(self, editor, index) -> None:  # noqa: N802
        if isinstance(editor, QLineEdit):
            editor.setText(str(index.data(Qt.ItemDataRole.EditRole) or "1").strip())
            editor.selectAll()

    def updateEditorGeometry(self, editor, option, index) -> None:  # noqa: N802
        rect = QRect(option.rect).adjusted(2, 2, -2, -2)
        if rect.height() < 26:
            cy = option.rect.center().y()
            rect.setTop(cy - 13)
            rect.setHeight(26)
        editor.setGeometry(rect)


class BirdingRecordExportDialog(QDialog):
    """Cascading Date -> Birding Spot -> Species export dialog supporting BirdReport (.xls) & eBird (.csv)."""

    _LAST_DIR_SETTING_KEY = "birding_record_export_last_dir"
    _PLATFORM_SETTING_KEY = "birding_record_export_platform"

    def __init__(
        self,
        parent: QWidget | None,
        db: GalleryDatabase,
        *,
        taxonomy: TaxonomyMapper | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.taxonomy = taxonomy if taxonomy is not None else TaxonomyMapper()
        self._dates_data: list[dict[str, object]] = []
        self._locations_data: list[dict[str, object]] = []
        self._species_data: list[dict[str, object]] = []
        self._session_meta: dict[str, object] = {}
        self._current_date: str = ""
        self._current_location_key: str = ""
        self._current_location_display: str = ""
        self._updating_table = False

        saved_plat = (self.db.get_setting(self._PLATFORM_SETTING_KEY, PLATFORM_BIRDREPORT) or PLATFORM_BIRDREPORT).strip()
        self._platform: str = PLATFORM_EBIRD if saved_plat == PLATFORM_EBIRD else PLATFORM_BIRDREPORT

        self.setWindowTitle("观鸟记录导出（观鸟记录中心 / eBird）")
        self.resize(1000, 650)
        self.setMinimumSize(800, 500)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # ---- Header & Export Platform Switcher ----
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        hdr_v = QVBoxLayout()
        hdr_v.setSpacing(2)
        lbl_title = QLabel("观鸟记录导出（日期 → 观鸟点 → 鸟种）")
        lbl_title.setObjectName("CardTitle")
        hdr_v.addWidget(lbl_title)
        lbl_sub = QLabel(
            "切换导出模板时自动对照平台名录转换鸟种命名：中国观鸟记录中心采用「郑四版」(.xls)，eBird 采用「AviList」(.csv)。"
        )
        lbl_sub.setObjectName("MutedHintLabel")
        lbl_sub.setWordWrap(True)
        hdr_v.addWidget(lbl_sub)
        top_row.addLayout(hdr_v, 1)

        # Segmented platform capsule
        plat_cap = QFrame()
        plat_cap.setObjectName("SegmentedCapsule")
        plat_lay = QHBoxLayout(plat_cap)
        plat_lay.setContentsMargins(3, 3, 3, 3)
        plat_lay.setSpacing(2)

        self.btn_plat_birdreport = QPushButton("观鸟记录中心 · 郑四版 (.xls)")
        self.btn_plat_ebird = QPushButton("eBird · AviList (.csv)")
        for b in (self.btn_plat_birdreport, self.btn_plat_ebird):
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            plat_lay.addWidget(b)
        self.btn_plat_birdreport.setChecked(self._platform == PLATFORM_BIRDREPORT)
        self.btn_plat_ebird.setChecked(self._platform == PLATFORM_EBIRD)

        self.platform_group = QButtonGroup(self)
        self.platform_group.setExclusive(True)
        self.platform_group.addButton(self.btn_plat_birdreport, 0)
        self.platform_group.addButton(self.btn_plat_ebird, 1)
        self.platform_group.idClicked.connect(self._on_platform_changed)
        top_row.addWidget(plat_cap, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(top_row)

        # ---- Optional eBird Protocol & Auto-Metadata Bar (visible only in eBird mode) ----
        self.ebird_opts_card = QFrame()
        self.ebird_opts_card.setObjectName("InspectorCard")
        eb_l = QHBoxLayout(self.ebird_opts_card)
        eb_l.setContentsMargins(12, 7, 12, 7)
        eb_l.setSpacing(10)

        lbl_proto = QLabel("eBird 协议")
        lbl_proto.setObjectName("SecondaryBodyLabel")
        eb_l.addWidget(lbl_proto)

        self.combo_ebird_protocol = QComboBox()
        self.combo_ebird_protocol.addItem("偶见观察 (Incidental)", "Incidental")
        self.combo_ebird_protocol.addItem("定点观测 (Stationary)", "Stationary")
        self.combo_ebird_protocol.addItem("历史记录 (Historical)", "Historical")
        self.combo_ebird_protocol.setToolTip("eBird 导入时使用的观测类型，默认 Incidental（偶见）无需额外填写行进距离")
        eb_l.addWidget(self.combo_ebird_protocol)

        self.chk_ebird_complete = QCheckBox("完整清单 (All Reported)")
        self.chk_ebird_complete.setChecked(False)
        self.chk_ebird_complete.setToolTip("勾选表示该次已记录所见全部鸟种（eBird All Observations Reported = Y）")
        eb_l.addWidget(self.chk_ebird_complete)

        eb_l.addStretch(1)
        self.lbl_ebird_meta = QLabel("")
        self.lbl_ebird_meta.setObjectName("MutedHintLabel")
        eb_l.addWidget(self.lbl_ebird_meta)
        self.ebird_opts_card.setVisible(self._platform == PLATFORM_EBIRD)
        root.addWidget(self.ebird_opts_card)

        # ---- 3-Pane Cascading Splitter ----
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Pane 1: Archived Dates
        pane_dates = QFrame()
        pane_dates.setObjectName("InspectorCard")
        d_lay = QVBoxLayout(pane_dates)
        d_lay.setContentsMargins(10, 10, 10, 10)
        d_lay.setSpacing(6)

        d_hdr = QHBoxLayout()
        lbl_d = QLabel("1. 选择日期")
        lbl_d.setObjectName("CardSectionTitle")
        self.lbl_date_count = QLabel("0 天")
        self.lbl_date_count.setObjectName("MutedHintLabel")
        d_hdr.addWidget(lbl_d)
        d_hdr.addStretch(1)
        d_hdr.addWidget(self.lbl_date_count)
        d_lay.addLayout(d_hdr)

        self.edit_date_filter = QLineEdit()
        self.edit_date_filter.setPlaceholderText("筛选日期（如 2026-12）...")
        self.edit_date_filter.setClearButtonEnabled(True)
        self.edit_date_filter.textChanged.connect(self._render_date_list)
        d_lay.addWidget(self.edit_date_filter)

        self.list_dates = QListWidget()
        self.list_dates.setAlternatingRowColors(False)
        self.list_dates.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_dates.setItemDelegate(_CascadingSelectDelegate(self.list_dates))
        self.list_dates.currentItemChanged.connect(self._on_date_selected)
        d_lay.addWidget(self.list_dates, 1)
        splitter.addWidget(pane_dates)

        # Pane 2: Locations for Selected Date (wide)
        pane_locs = QFrame()
        pane_locs.setObjectName("InspectorCard")
        l_lay = QVBoxLayout(pane_locs)
        l_lay.setContentsMargins(10, 10, 10, 10)
        l_lay.setSpacing(6)

        l_hdr = QHBoxLayout()
        lbl_l = QLabel("2. 选择当日观鸟点")
        lbl_l.setObjectName("CardSectionTitle")
        self.lbl_loc_count = QLabel("0 处")
        self.lbl_loc_count.setObjectName("MutedHintLabel")
        l_hdr.addWidget(lbl_l)
        l_hdr.addStretch(1)
        l_hdr.addWidget(self.lbl_loc_count)
        l_lay.addLayout(l_hdr)

        self.list_locations = QListWidget()
        self.list_locations.setAlternatingRowColors(False)
        self.list_locations.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_locations.setItemDelegate(_CascadingSelectDelegate(self.list_locations))
        self.list_locations.currentItemChanged.connect(self._on_location_selected)
        l_lay.addWidget(self.list_locations, 1)
        splitter.addWidget(pane_locs)

        # Pane 3: Species Selection & Quantity Table (no search filter box)
        pane_sp = QFrame()
        pane_sp.setObjectName("InspectorCard")
        s_lay = QVBoxLayout(pane_sp)
        s_lay.setContentsMargins(10, 10, 10, 10)
        s_lay.setSpacing(6)

        s_hdr = QHBoxLayout()
        lbl_s = QLabel("3. 选择导出鸟种")
        lbl_s.setObjectName("CardSectionTitle")
        self.lbl_selected_summary = QLabel("已选 0 / 0 种")
        self.lbl_selected_summary.setObjectName("MutedHintLabel")
        s_hdr.addWidget(lbl_s)
        s_hdr.addStretch(1)
        s_hdr.addWidget(self.lbl_selected_summary)
        s_lay.addLayout(s_hdr)

        s_tools = QHBoxLayout()
        s_tools.setSpacing(6)
        self.btn_select_all = QPushButton("全选")
        self.btn_select_none = QPushButton("清空")
        self.btn_invert = QPushButton("反选")
        self.btn_reset_qty = QPushButton("数量全置 1")
        for btn in (self.btn_select_all, self.btn_select_none, self.btn_invert, self.btn_reset_qty):
            btn.setObjectName("CompactActionBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            s_tools.addWidget(btn)
        s_tools.addStretch(1)
        self.btn_select_all.clicked.connect(lambda: self._set_all_visible_checked(True))
        self.btn_select_none.clicked.connect(lambda: self._set_all_visible_checked(False))
        self.btn_invert.clicked.connect(self._invert_visible_checked)
        self.btn_reset_qty.clicked.connect(self._reset_all_quantities_to_one)
        s_lay.addLayout(s_tools)

        self.tbl_species = QTableWidget(0, 4)
        self.tbl_species.setHorizontalHeaderLabels(["导出", self._species_col_header(), "数量", "照片"])
        configure_modern_table(
            self.tbl_species,
            column_types=("text", "text", "number", "number"),
            initial_widths=(58, 134, 72, 62),
            fixed_columns={0: 58},
            non_sortable_columns=(0,),
            stretch_last=True,
            row_height=34,
        )
        self.tbl_species.setItemDelegateForColumn(2, _QuantityEditDelegate(self.tbl_species))
        self.tbl_species.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.tbl_species.itemChanged.connect(self._on_species_item_changed)
        s_lay.addWidget(self.tbl_species, 1)

        self.lbl_rename_notice = QLabel("")
        self.lbl_rename_notice.setObjectName("AccentSecondaryLabel")
        self.lbl_rename_notice.setWordWrap(True)
        self.lbl_rename_notice.setVisible(False)
        s_lay.addWidget(self.lbl_rename_notice)

        splitter.addWidget(pane_sp)

        splitter.setSizes([230, 370, 355])
        root.addWidget(splitter, 1)

        # ---- Footer: Filename Preview + Export & Close ----
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.lbl_filename_preview = QLabel("导出文件名：-")
        self.lbl_filename_preview.setObjectName("SecondaryBodyLabel")
        footer.addWidget(self.lbl_filename_preview, 1)

        self.btn_export = QPushButton("")
        self.btn_export.setObjectName("PrimaryButton")
        self.btn_export.setMinimumHeight(34)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._on_export_clicked)
        footer.addWidget(self.btn_export)

        btn_close = QPushButton("关闭")
        btn_close.setObjectName("SubtleActionBtn")
        btn_close.setMinimumHeight(34)
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self._load_dates()

    # ---------------- Platform Switching ----------------

    def current_platform(self) -> str:
        return self._platform

    def set_platform(self, platform: str) -> None:
        target = PLATFORM_EBIRD if platform == PLATFORM_EBIRD else PLATFORM_BIRDREPORT
        self._platform = target
        self.btn_plat_birdreport.setChecked(target == PLATFORM_BIRDREPORT)
        self.btn_plat_ebird.setChecked(target == PLATFORM_EBIRD)
        self.db.set_setting(self._PLATFORM_SETTING_KEY, target)
        self.ebird_opts_card.setVisible(target == PLATFORM_EBIRD)
        self.tbl_species.setHorizontalHeaderLabels(["导出", self._species_col_header(), "数量", "照片"])
        self._refresh_platform_species_names_in_table()
        self._update_summary_and_preview()

    def _on_platform_changed(self, btn_id: int) -> None:
        self.set_platform(PLATFORM_EBIRD if btn_id == 1 else PLATFORM_BIRDREPORT)

    def _species_col_header(self) -> str:
        return "鸟种 (AviList)" if self._platform == PLATFORM_EBIRD else "中文名 (郑四版)"

    # ---------------- Data Loading & Cascading Selection ----------------

    def _load_dates(self) -> None:
        self._dates_data = self.db.get_archived_birding_dates()
        self.lbl_date_count.setText(f"{len(self._dates_data)} 天")
        self._render_date_list()

    def _render_date_list(self) -> None:
        kw = self.edit_date_filter.text().strip().lower()
        self.list_dates.blockSignals(True)
        self.list_dates.clear()
        for entry in self._dates_data:
            d_val = str(entry["date"] or "")
            disp_date = d_val if d_val else "未知日期"
            if kw and kw not in disp_date.lower():
                continue
            loc_cnt = int(entry["location_count"])
            sp_cnt = int(entry["species_count"])
            ph_cnt = int(entry["photo_count"])
            item = QListWidgetItem(f"{disp_date}   ({loc_cnt} 鸟点 · {sp_cnt} 种)")
            item.setData(Qt.ItemDataRole.UserRole, d_val)
            item.setToolTip(f"日期：{disp_date}\n观鸟点：{loc_cnt} 处\n已归档鸟种：{sp_cnt} 种（{ph_cnt} 张照片）")
            self.list_dates.addItem(item)
        self.list_dates.blockSignals(False)

        if self.list_dates.count() > 0:
            self.list_dates.setCurrentRow(0)
        else:
            self._current_date = ""
            self._locations_data = []
            self.list_locations.clear()
            self.lbl_loc_count.setText("0 处")
            self._clear_species_table()
            self._update_summary_and_preview()

    def _on_date_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            self._current_date = ""
            self._locations_data = []
            self.list_locations.clear()
            self.lbl_loc_count.setText("0 处")
            self._clear_species_table()
            self._update_summary_and_preview()
            return

        self._current_date = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self.list_dates.viewport().update()
        self._locations_data = self.db.get_archived_locations_for_date(self._current_date)
        self.lbl_loc_count.setText(f"{len(self._locations_data)} 处")

        self.list_locations.blockSignals(True)
        self.list_locations.clear()
        for loc in self._locations_data:
            disp = str(loc["display_name"])
            prov = str(loc["province"] or "")
            city = str(loc["city"] or "")
            sp_cnt = int(loc["species_count"])
            ph_cnt = int(loc["photo_count"])
            admin = "·".join(x for x in (prov, city) if x)
            sub = f" [{admin}]" if admin and admin not in disp else ""
            item = QListWidgetItem(f"{disp}{sub}   ({sp_cnt} 种)")
            item.setData(Qt.ItemDataRole.UserRole, str(loc["location_key"]))
            item.setData(Qt.ItemDataRole.UserRole + 1, disp)
            item.setToolTip(f"观鸟点：{disp}\n行政区：{admin or '未指定'}\n鸟种：{sp_cnt} 种（{ph_cnt} 张已归档照片）")
            self.list_locations.addItem(item)
        self.list_locations.blockSignals(False)

        if self.list_locations.count() > 0:
            self.list_locations.setCurrentRow(0)
        else:
            self._current_location_key = ""
            self._current_location_display = ""
            self._session_meta = {}
            self._clear_species_table()
            self._update_summary_and_preview()

    def _on_location_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            self._current_location_key = ""
            self._current_location_display = ""
            self._session_meta = {}
            self._clear_species_table()
            self._update_summary_and_preview()
            return

        self._current_location_key = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self._current_location_display = str(current.data(Qt.ItemDataRole.UserRole + 1) or "未填写观鸟点")
        self.list_locations.viewport().update()
        self._species_data = self.db.get_archived_species_for_date_location(
            self._current_date,
            self._current_location_key,
        )
        self._session_meta = self.db.get_archived_session_metadata(
            self._current_date,
            self._current_location_key,
        )
        self._populate_species_table()
        self._update_summary_and_preview()

    # ---------------- Species Table Management ----------------

    def _clear_species_table(self) -> None:
        self._updating_table = True
        self.tbl_species.setRowCount(0)
        self._species_data = []
        self._updating_table = False
        self.lbl_rename_notice.setVisible(False)

    def _format_cell_for_resolved(self, res: ResolvedPlatformSpecies) -> tuple[str, str, bool]:
        note = res.rename_note_for_platform(self._platform)
        if self._platform == PLATFORM_EBIRD:
            label = res.avilist_cn or res.avilist_en or res.source_cn
            if note:
                label = f"{label} ⇄"
            tip = (
                f"AviList 中文名（eBird 第1列）：{res.avilist_cn or '-'}\n"
                f"AviList 英文名：{res.avilist_en or '-'}\n"
                f"AviList 学名：{res.scientific_name or '-'}\n"
                f"郑四版中文名：{res.birdreport_cn or '-'}"
            )
            if note:
                tip = f"【平台名录已自动转换】{note}\n" + tip
            return label, tip, bool(note)

        label = res.birdreport_cn or res.source_cn
        if note:
            label = f"{label} ⇄"
        tip = f"郑四版中文名：{res.birdreport_cn}\n学名：{res.scientific_name or '-'}\nAviList：{res.avilist_cn} ({res.avilist_en})"
        if note:
            tip = f"【平台名录已自动转换】{note}\n" + tip
        return label, tip, bool(note)

    def _populate_species_table(self) -> None:
        self._updating_table = True
        self.tbl_species.setRowCount(len(self._species_data))
        renamed_examples: list[str] = []

        for row_idx, sp in enumerate(self._species_data):
            sp_cn = str(sp["species_cn"])
            sci = str(sp["scientific_name"] or "")
            ph_cnt = int(sp["photo_count"])
            res = resolve_species_for_platform(sp_cn, self.taxonomy, scientific_hint=sci)
            disp_label, tip_txt, was_renamed = self._format_cell_for_resolved(res)
            if was_renamed:
                renamed_examples.append(res.rename_note_for_platform(self._platform))

            chk_item = QTableWidgetItem("")
            chk_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            chk_item.setCheckState(Qt.CheckState.Checked)
            chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_species.setItem(row_idx, 0, chk_item)

            name_item = SortableTableWidgetItem(disp_label, sort_type="text", sort_value=disp_label)
            name_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            name_item.setData(Qt.ItemDataRole.UserRole, sp_cn)
            name_item.setData(Qt.ItemDataRole.UserRole + 1, sci)
            name_item.setToolTip(tip_txt)
            self.tbl_species.setItem(row_idx, 1, name_item)

            qty_item = SortableTableWidgetItem("1", sort_type="number", sort_value=1)
            qty_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable)
            qty_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            qty_item.setToolTip("默认数量为 1，双击单元格可修改具体观测数量")
            self.tbl_species.setItem(row_idx, 2, qty_item)

            cnt_item = SortableTableWidgetItem(f"{ph_cnt} 张", sort_type="number", sort_value=ph_cnt)
            cnt_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            cnt_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_species.setItem(row_idx, 3, cnt_item)

        self._updating_table = False
        self._refresh_species_row_styles()
        self._update_rename_notice(renamed_examples)

    def _refresh_platform_species_names_in_table(self) -> None:
        """Update displayed species names in-place when toggling BirdReport <-> eBird without losing check/qty state."""
        from bird_gallery.gui.table_utils import SORT_VALUE_ROLE

        self._updating_table = True
        renamed_examples: list[str] = []
        for row in range(self.tbl_species.rowCount()):
            name_it = self.tbl_species.item(row, 1)
            if name_it is None:
                continue
            raw_cn = str(name_it.data(Qt.ItemDataRole.UserRole) or name_it.text()).strip()
            sci_hint = str(name_it.data(Qt.ItemDataRole.UserRole + 1) or "").strip()
            res = resolve_species_for_platform(raw_cn, self.taxonomy, scientific_hint=sci_hint)
            disp_label, tip_txt, was_renamed = self._format_cell_for_resolved(res)
            if was_renamed:
                renamed_examples.append(res.rename_note_for_platform(self._platform))
            name_it.setText(disp_label)
            name_it.setData(SORT_VALUE_ROLE, disp_label)
            name_it.setToolTip(tip_txt)
        self._updating_table = False
        self._update_rename_notice(renamed_examples)

    def _update_rename_notice(self, renamed_notes: list[str]) -> None:
        if not renamed_notes:
            self.lbl_rename_notice.setVisible(False)
            return
        std_lbl = "AviList (eBird)" if self._platform == PLATFORM_EBIRD else "郑四版（观鸟记录中心）"
        preview = "；".join(renamed_notes[:2])
        suffix = f" 等共 {len(renamed_notes)} 种" if len(renamed_notes) > 2 else ""
        self.lbl_rename_notice.setText(f"⇄ 已自动按 {std_lbl} 名录转换：{preview}{suffix}")
        self.lbl_rename_notice.setVisible(True)

    def _refresh_species_row_styles(self) -> None:
        tok = get_active_theme()
        checked_bg = QColor(tok.primary_container)
        checked_bg.setAlpha(90 if tok.is_dark else 120)
        checked_fg = QColor(tok.text_primary)
        unchecked_fg = QColor(tok.text_muted)
        self._updating_table = True
        for row in range(self.tbl_species.rowCount()):
            chk = self.tbl_species.item(row, 0)
            is_checked = chk is not None and chk.checkState() == Qt.CheckState.Checked
            for col in range(self.tbl_species.columnCount()):
                cell = self.tbl_species.item(row, col)
                if cell is None:
                    continue
                if is_checked:
                    cell.setBackground(checked_bg)
                    cell.setForeground(checked_fg)
                    if col == 1:
                        f = cell.font()
                        f.setBold(True)
                        cell.setFont(f)
                else:
                    cell.setBackground(QColor(0, 0, 0, 0))
                    cell.setForeground(unchecked_fg)
                    if col == 1:
                        f = cell.font()
                        f.setBold(False)
                        cell.setFont(f)
        self._updating_table = False

    def _on_species_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table:
            return
        if item.column() == 2:
            raw = item.text().strip()
            try:
                val = max(1, int(raw))
            except ValueError:
                val = 1
            self._updating_table = True
            item.setText(str(val))
            if isinstance(item, SortableTableWidgetItem):
                from bird_gallery.gui.table_utils import SORT_VALUE_ROLE

                item.setData(SORT_VALUE_ROLE, val)
            self._updating_table = False
        elif item.column() == 0:
            self._refresh_species_row_styles()
        self._update_summary_and_preview()

    def _set_all_visible_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self._updating_table = True
        for row in range(self.tbl_species.rowCount()):
            it = self.tbl_species.item(row, 0)
            if it is not None:
                it.setCheckState(state)
        self._updating_table = False
        self._refresh_species_row_styles()
        self._update_summary_and_preview()

    def _invert_visible_checked(self) -> None:
        self._updating_table = True
        for row in range(self.tbl_species.rowCount()):
            it = self.tbl_species.item(row, 0)
            if it is not None:
                it.setCheckState(
                    Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
                )
        self._updating_table = False
        self._refresh_species_row_styles()
        self._update_summary_and_preview()

    def _reset_all_quantities_to_one(self) -> None:
        from bird_gallery.gui.table_utils import SORT_VALUE_ROLE

        self._updating_table = True
        for row in range(self.tbl_species.rowCount()):
            it = self.tbl_species.item(row, 2)
            if it is not None:
                it.setText("1")
                it.setData(SORT_VALUE_ROLE, 1)
        self._updating_table = False

    def selected_records(self) -> list[tuple[str, int]]:
        """Return currently checked `(source_species_cn, quantity)` pairs in display order."""
        return [(sp, qty) for sp, qty, _sci in self.selected_records_with_scientific()]

    def selected_records_with_scientific(self) -> list[tuple[str, int, str]]:
        """Return currently checked `(source_species_cn, quantity, scientific_name)` triples in display order."""
        out: list[tuple[str, int, str]] = []
        for row in range(self.tbl_species.rowCount()):
            chk = self.tbl_species.item(row, 0)
            name_it = self.tbl_species.item(row, 1)
            qty_it = self.tbl_species.item(row, 2)
            if chk is None or name_it is None or chk.checkState() != Qt.CheckState.Checked:
                continue
            sp = str(name_it.data(Qt.ItemDataRole.UserRole) or name_it.text()).strip()
            sci = str(name_it.data(Qt.ItemDataRole.UserRole + 1) or "").strip()
            if not sp:
                continue
            try:
                qty = max(1, int((qty_it.text() if qty_it is not None else "1").strip()))
            except ValueError:
                qty = 1
            out.append((sp, qty, sci))
        return out

    def suggested_filename(self) -> str:
        if not self._current_date and not self._current_location_display:
            return ""
        return build_birding_export_filename(
            self._current_date,
            self._current_location_display,
            platform=self._platform,
        )

    def _update_summary_and_preview(self) -> None:
        total = self.tbl_species.rowCount()
        selected = len(self.selected_records())
        self.lbl_selected_summary.setText(f"已选 {selected} / {total} 种")
        fname = self.suggested_filename()
        if fname and total > 0:
            self.lbl_filename_preview.setText(f"导出文件名：{fname}")
        elif not self._dates_data:
            self.lbl_filename_preview.setText("暂无已归档鸟种照片，请先为照片归类鸟种后再导出")
        else:
            self.lbl_filename_preview.setText("导出文件名：-")

        if self._platform == PLATFORM_EBIRD:
            self.btn_export.setText("导出 eBird (.csv)...")
            meta = self._session_meta or {}
            bits: list[str] = []
            prov = str(meta.get("province") or "")
            if prov:
                canon = normalize_province_name(prov)
                eb_code = PROVINCE_TO_EBIRD_CODE.get(canon, "")
                bits.append(f"省码: {eb_code or canon}")
            if meta.get("lat") is not None and meta.get("lng") is not None:
                bits.append(f"GPS: {float(meta['lat']):.4f}, {float(meta['lng']):.4f}")
            if meta.get("start_time"):
                bits.append(f"起始: {meta['start_time']}")
            self.lbl_ebird_meta.setText(" · ".join(bits) if bits else "坐标/时间可导入 eBird 后补充")
        else:
            self.btn_export.setText("导出观鸟记录中心 (.xls)...")

        self.btn_export.setEnabled(selected > 0)

    # ---------------- Export Action ----------------

    def _on_export_clicked(self) -> None:
        records = self.selected_records_with_scientific()
        if not records:
            QMessageBox.information(self, "未选择鸟种", "请至少勾选一种鸟类后再导出。")
            return

        default_name = self.suggested_filename() or (
            "eBird观鸟记录.csv" if self._platform == PLATFORM_EBIRD else "观鸟记录.xls"
        )
        last_dir = (self.db.get_setting(self._LAST_DIR_SETTING_KEY, "") or "").strip()
        base_dir = Path(last_dir) if last_dir and Path(last_dir).is_dir() else Path.home() / "Desktop"
        if not base_dir.is_dir():
            base_dir = Path.home()
        initial_path = str(base_dir / default_name)

        if self._platform == PLATFORM_EBIRD:
            file_filter = "eBird 记录格式 (*.csv)"
            dlg_title = "导出 eBird 观鸟记录 (eBird Record Format Extended .csv)"
        else:
            file_filter = "Excel 97-2003 工作簿 (*.xls)"
            dlg_title = "导出中国观鸟记录中心表格 (.xls)"

        chosen, _ = QFileDialog.getSaveFileName(self, dlg_title, initial_path, file_filter)
        if not chosen:
            return

        try:
            if self._platform == PLATFORM_EBIRD:
                meta = self._session_meta or {}
                saved_path = export_birding_records_ebird_csv(
                    Path(chosen),
                    records,
                    taxonomy=self.taxonomy,
                    date_str=self._current_date,
                    location_name=self._current_location_display,
                    province=str(meta.get("province") or ""),
                    lat=meta.get("lat"),  # type: ignore[arg-type]
                    lng=meta.get("lng"),  # type: ignore[arg-type]
                    start_time=str(meta.get("start_time") or ""),
                    protocol=str(self.combo_ebird_protocol.currentData() or "Incidental"),
                    duration_minutes=meta.get("duration_minutes"),  # type: ignore[arg-type]
                    all_reported=self.chk_ebird_complete.isChecked(),
                )
            else:
                saved_path = export_birding_records_xls(
                    Path(chosen),
                    records,
                    taxonomy=self.taxonomy,
                )
            self.db.set_setting(self._LAST_DIR_SETTING_KEY, str(saved_path.parent))
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", f"无法写入导出文件：\n{exc}")
            return

        box = QMessageBox(self)
        box.setWindowTitle("导出成功")
        box.setIcon(QMessageBox.Icon.Information)
        if self._platform == PLATFORM_EBIRD:
            box.setText(f"已按 AviList 名录导出 {len(records)} 种 eBird 观鸟记录！")
            box.setInformativeText(
                f"保存路径：{saved_path}\n\n导入方式：在 eBird 网页选择「Submit → Import Data」，格式选「eBird Record Format (Extended)」即可上传。"
            )
        else:
            box.setText(f"已按郑四版名录导出 {len(records)} 种观鸟记录！")
            box.setInformativeText(f"保存路径：{saved_path}")
        btn_open = box.addButton("打开所在目录", QMessageBox.ButtonRole.ActionRole)
        box.addButton("完成", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is btn_open:
            self._reveal_file(saved_path)

    @staticmethod
    def _reveal_file(path: Path) -> None:
        if not path.exists():
            return
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except OSError:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
