"""Personal Birding Checklists Sync / Import & Management Dialog (BirdReport.cn ID/URL Sync + Excel/CSV + eBird)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, QItemSelectionModel, QSignalBlocker, QStringListModel, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCompleter,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.checklists import (
    ParsedChecklistDraft,
    PersonalChecklistService,
    normalize_date_str,
)
from bird_gallery.gui.table_utils import configure_modern_table, make_table_item
from bird_gallery.gui.theme import (
    DatePickerLineEdit,
    enable_windows_dark_titlebar,
    get_active_theme,
    style_completer_popup,
)
from bird_gallery.gui.workers import WorkerTracker
from bird_gallery.models import BirdingChecklist, ChecklistItem
from bird_gallery.taxonomy import compute_pinyin_fields


class _BirdReportSyncWorker(QThread):
    status_changed = Signal(str)
    finished_ok = Signal(object)  # list[BirdingChecklist]
    failed = Signal(str)

    def __init__(self, db_path_str: str, raw_id_or_url: str) -> None:
        super().__init__()
        self.db_path_str = db_path_str
        self.raw_id_or_url = raw_id_or_url

    def run(self) -> None:
        try:
            from bird_gallery.db import GalleryDatabase

            svc = PersonalChecklistService(GalleryDatabase(self.db_path_str))
            res = svc.sync_birdreport_by_id_or_url(
                self.raw_id_or_url,
                on_status=lambda msg: self.status_changed.emit(msg),
            )
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _EBirdChecklistSyncWorker(QThread):
    finished_ok = Signal(object)  # list[BirdingChecklist]
    failed = Signal(str)

    def __init__(self, db_path_str: str, raw_ids: str) -> None:
        super().__init__()
        self.db_path_str = db_path_str
        self.raw_ids = raw_ids

    def run(self) -> None:
        try:
            from bird_gallery.db import GalleryDatabase

            svc = PersonalChecklistService(GalleryDatabase(self.db_path_str))
            res = svc.sync_ebird_checklists(self.raw_ids)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _CheckableChecklistTable(QTableWidget):
    """Table supporting both single-click checkbox multi-toggle (Col 0) and Shift/Ctrl/drag ExtendedSelection."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self.indexAt(event.position().toPoint())
            if idx.isValid() and idx.column() == 0 and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                sel_model = self.selectionModel()
                if sel_model is not None:
                    sel_model.select(
                        idx,
                        QItemSelectionModel.SelectionFlag.Toggle | QItemSelectionModel.SelectionFlag.Rows,
                    )
                    sel_model.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
                event.accept()
                return
        super().mousePressEvent(event)


class ChecklistManagerDialog(QDialog):
    """Manage personal birding checklists & sync directly via BirdReport.cn ID/URL, XLSX/CSV, or eBird S-ID."""

    checklists_changed = Signal()
    jump_to_date_requested = Signal(str)  # YYYY-MM-DD

    def __init__(
        self,
        parent: QWidget | None,
        checklist_service: PersonalChecklistService,
        *,
        initial_date: str = "",
        initial_location: str = "",
    ) -> None:
        super().__init__(parent)
        self.svc = checklist_service
        self._tracker = WorkerTracker(self)
        self._checklists: list[BirdingChecklist] = []
        self._checklist_by_id: dict[int, BirdingChecklist] = {}
        self._current_draft: ParsedChecklistDraft | None = None

        self.setWindowTitle("📋 个人观鸟记录同步与管理（支持报告导出 Excel 批量拆分导入 / ID 链接同步）")
        self.resize(1200, 740)
        enable_windows_dark_titlebar(self)

        default_d = normalize_date_str(initial_date) or date.today().isoformat()

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # ================= LEFT PANE: Saved Personal Checklists & Species Detail =================
        self.left_box = QGroupBox("📚 已同步的本人观鸟记录单（自动关联同日照片优先推荐鸟种）")
        left_v = QVBoxLayout(self.left_box)
        left_v.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        filter_row.addWidget(QLabel("筛选:"))
        self.edit_filter_date = QLineEdit()
        self.edit_filter_date.setPlaceholderText("输入日期(如 2025-04)、地点、省市或报告编号筛选...")
        self.edit_filter_date.setClearButtonEnabled(True)
        self.edit_filter_date.textChanged.connect(lambda _t: self._refresh_checklists_table())
        filter_row.addWidget(self.edit_filter_date, 1)

        self.btn_select_all_cl = QPushButton("全选")
        self.btn_select_all_cl.setObjectName("SubtleActionBtn")
        self.btn_select_all_cl.setToolTip("全选当前列表中的所有观鸟记录（Ctrl+A）")
        self.btn_select_all_cl.clicked.connect(self.select_all_checklists)
        filter_row.addWidget(self.btn_select_all_cl)

        self.btn_clear_sel_cl = QPushButton("取消选择")
        self.btn_clear_sel_cl.setObjectName("SubtleActionBtn")
        self.btn_clear_sel_cl.setToolTip("取消当前多选状态")
        self.btn_clear_sel_cl.clicked.connect(self.cl_table_clear_selection)
        filter_row.addWidget(self.btn_clear_sel_cl)
        left_v.addLayout(filter_row)

        self.cl_table = _CheckableChecklistTable(0, 5)
        self.cl_table.setHorizontalHeaderLabels(["✓", "观测日期", "观鸟点 / 省市", "鸟种数", "来源 / 编号"])
        self._cl_sort = configure_modern_table(
            self.cl_table,
            column_types=("text", "date", "text", "number", "text"),
            initial_widths=(None, 108, 210, 78, 130),
            fixed_columns={0: 36},
            non_sortable_columns=(0,),
            stretch_last=True,
            on_after_sort=lambda _c, _o: self._sync_row_check_marks(set(self._selected_checklist_rows())),
        )
        self.cl_table.horizontalHeader().sectionClicked.connect(self._on_header_section_clicked)
        self.cl_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cl_table.setToolTip(
            "提示：点击表头可升降序排列，拖拽列边线可调整列宽；点击左侧勾选框可逐条多选，也可按住 Shift 连选或 Ctrl 多选后批量删除"
        )
        self.cl_table.itemSelectionChanged.connect(self._on_checklist_selected)
        self._del_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.cl_table)
        self._del_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._del_shortcut.activated.connect(self._delete_selected_checklists)
        left_v.addWidget(self.cl_table, 3)

        self.lbl_detail_header = QLabel("记录明细：（在上方选择记录查看，支持勾选或 Shift 连选批量删除）")
        self.lbl_detail_header.setObjectName("AccentPrimaryLabel")
        left_v.addWidget(self.lbl_detail_header)

        self.items_table = QTableWidget(0, 3)
        self.items_table.setHorizontalHeaderLabels(["鸟种中文名", "拉丁学名", "观测数量"])
        self._items_sort = configure_modern_table(
            self.items_table,
            column_types=("text", "text", "number"),
            initial_widths=(175, 220, 96),
            stretch_last=True,
        )
        left_v.addWidget(self.items_table, 3)

        cl_btn_row = QHBoxLayout()
        cl_btn_row.setSpacing(6)
        self.btn_jump_photos = QPushButton("📸 查看该日照片")
        self.btn_jump_photos.clicked.connect(self._jump_to_selected_date)

        self.btn_add_sp = QPushButton("➕ 手动补录鸟种")
        self.btn_add_sp.clicked.connect(self._manual_add_species_to_selected)

        self.btn_del_cl = QPushButton("🗑 删除所选")
        self.btn_del_cl.clicked.connect(lambda: self._delete_selected_checklists())

        self.btn_clear_all_cl = QPushButton("🧹 清空全部")
        self.btn_clear_all_cl.setObjectName("DangerSubtleBtn")
        self.btn_clear_all_cl.setToolTip("一键清空所有已导入的观鸟记录（不会删除任何照片）")
        self.btn_clear_all_cl.clicked.connect(lambda: self._clear_all_checklists())

        for b in (self.btn_jump_photos, self.btn_add_sp, self.btn_del_cl, self.btn_clear_all_cl):
            cl_btn_row.addWidget(b)
        left_v.addLayout(cl_btn_row)

        splitter.addWidget(self.left_box)

        # ================= RIGHT PANE: Sync / Import Channels =================
        right_box = QGroupBox("📥 同步本人观鸟记录")
        right_v = QVBoxLayout(right_box)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        right_v.addWidget(self.tabs, 1)

        # ---- Tab 1: BirdReport.cn Direct ID / URL Sync (Primary) + Optional Text Paste ----
        tab_br = QWidget()
        br_v = QVBoxLayout(tab_br)
        br_v.setSpacing(10)

        # Primary Box: Direct Report ID or Report URL Sync!
        id_sync_grp = QGroupBox("🔗 填写「报告ID」或「报告链接」一键获取鸟种（推荐）")
        id_sync_v = QVBoxLayout(id_sync_grp)
        id_sync_v.setSpacing(8)

        lbl_id_guide = QLabel(
            "只需输入中国观鸟记录中心的<b>报告编号 ID</b>（如 <code>2026112501740</code>）或直接粘贴<b>报告网页链接</b>"
            "（<code>https://www.birdreport.cn/home/record/page.html?param=...</code>），点击同步即可自动提取观测日期、地点与全部鸟种信息！<br>"
            "（注：粘贴完整报告链接通常无需验证直接秒抓；若仅填数字报告ID首次查询触发记录中心官方滑块验证，在弹出窗口滑一下即可自动完成抓取并关闭窗口。）"
        )
        lbl_id_guide.setWordWrap(True)
        lbl_id_guide.setObjectName("SecondaryBodyLabel")
        id_sync_v.addWidget(lbl_id_guide)

        input_row = QHBoxLayout()
        self.edit_br_id_or_url = QLineEdit()
        self.edit_br_id_or_url.setPlaceholderText(
            "输入报告ID（如 2026112501740）或粘贴报告链接（https://www.birdreport.cn/home/record/page.html?param=...）"
        )
        self.edit_br_id_or_url.setClearButtonEnabled(True)
        self.edit_br_id_or_url.setMinimumHeight(34)
        self.edit_br_id_or_url.returnPressed.connect(self._start_birdreport_id_sync)
        input_row.addWidget(self.edit_br_id_or_url, 1)

        self.btn_sync_br_id = QPushButton("🔄 获取报告鸟种")
        self.btn_sync_br_id.setObjectName("PrimaryButton")
        self.btn_sync_br_id.setMinimumHeight(34)
        self.btn_sync_br_id.setMinimumWidth(135)
        self.btn_sync_br_id.clicked.connect(self._start_birdreport_id_sync)
        input_row.addWidget(self.btn_sync_br_id)
        id_sync_v.addLayout(input_row)

        self.lbl_br_sync_status = QLabel("就绪：支持单个或多个报告ID / 报告链接（空格或逗号分隔）。")
        self.lbl_br_sync_status.setWordWrap(True)
        self.lbl_br_sync_status.setObjectName("StatusBannerBox")
        id_sync_v.addWidget(self.lbl_br_sync_status)
        br_v.addWidget(id_sync_grp)

        # Secondary Box: Offline / WeChat Text Paste Fallback
        paste_grp = QGroupBox("📋 备选方式：直接粘贴小程序文案 / 任意鸟单文本解析")
        paste_v = QVBoxLayout(paste_grp)
        paste_v.setSpacing(6)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(6)

        self.edit_paste_date = DatePickerLineEdit(default_d)
        self.edit_paste_date.setMinimumWidth(140)
        self.edit_paste_date.setMaximumWidth(158)
        self.edit_paste_date.setMinimumHeight(30)
        self.edit_paste_date.setToolTip("输入观鸟日期（YYYY-MM-DD）或点击右侧日历图标选择")

        self._paste_loc_candidates: dict[str, dict[str, object]] = {}
        self._selected_paste_loc_meta: dict[str, object] | None = None

        self.edit_paste_loc = QLineEdit(initial_location.strip())
        self.edit_paste_loc.setPlaceholderText("搜鸟点 / eBird 热点(中文·拼音·L码)")
        self.edit_paste_loc.setMinimumWidth(100)
        self.edit_paste_loc.setClearButtonEnabled(True)
        self.edit_paste_loc.setMinimumHeight(30)
        self.edit_paste_loc.textEdited.connect(self._on_paste_loc_text_edited)

        self._paste_loc_completer_model = QStringListModel(self)
        self._paste_loc_completer = QCompleter(self._paste_loc_completer_model, self)
        self._paste_loc_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._paste_loc_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._paste_loc_completer.setMaxVisibleItems(14)
        self._paste_loc_completer.activated.connect(self._on_paste_loc_completer_activated)
        style_completer_popup(self._paste_loc_completer)
        self.edit_paste_loc.setCompleter(self._paste_loc_completer)

        self.btn_paste_loc_browse = QPushButton("▾")
        self.btn_paste_loc_browse.setObjectName("CompactIconBtn")
        self.btn_paste_loc_browse.setFixedSize(30, 30)
        self.btn_paste_loc_browse.setToolTip("展开我的常用鸟点 / eBird 热点搜索建议")
        self.btn_paste_loc_browse.clicked.connect(
            lambda: self._on_paste_loc_text_edited(self.edit_paste_loc.text(), force_popup=True)
        )

        meta_row.addWidget(QLabel("日期:"))
        meta_row.addWidget(self.edit_paste_date, 0)
        meta_row.addSpacing(4)
        meta_row.addWidget(QLabel("地点:"))
        meta_row.addWidget(self.edit_paste_loc, 1)
        meta_row.addWidget(self.btn_paste_loc_browse, 0)
        paste_v.addLayout(meta_row)

        self.edit_paste_text = QPlainTextEdit()
        self.edit_paste_text.setPlaceholderText(
            "若不联网或从微信群/小程序复制了纯文字鸟单（如：黑脸琵鹭 12、普通翠鸟 2），也可粘贴于此解析..."
        )
        self.edit_paste_text.textChanged.connect(self._preview_paste_parse)
        paste_v.addWidget(self.edit_paste_text, 1)

        self.lbl_parse_preview = QLabel("")
        self.lbl_parse_preview.setWordWrap(True)
        self.lbl_parse_preview.setObjectName("AccentSecondaryLabel")
        paste_v.addWidget(self.lbl_parse_preview)

        paste_btn_row = QHBoxLayout()
        btn_clear_paste = QPushButton("清空文本")
        btn_clear_paste.clicked.connect(self.edit_paste_text.clear)
        self.btn_save_paste = QPushButton("保存粘贴文本鸟单")
        self.btn_save_paste.clicked.connect(self._save_pasted_checklist)
        paste_btn_row.addWidget(btn_clear_paste)
        paste_btn_row.addWidget(self.btn_save_paste, 1)
        paste_v.addLayout(paste_btn_row)

        br_v.addWidget(paste_grp, 1)
        self.tabs.addTab(tab_br, "观鸟记录中心同步")

        # ---- Tab 2: Import Excel (.xlsx) / CSV / MyEBirdData.csv ----
        tab_file = QWidget()
        file_v = QVBoxLayout(tab_file)
        file_v.setSpacing(10)

        self.lbl_file_desc = QLabel(
            "<b>观鸟记录中心导出说明：</b>打开 <a href='https://www.birdreport.cn/'>https://www.birdreport.cn/</a> 登入后导出定点记+随手记报告文件。<br><br>"
            "支持一键导入以下所有表格格式：<br>"
            "1. 中国观鸟记录中心「定点记+随手记报告记录导出 (.xlsx / .csv)」——自动按「报告编号」拆分为独立观鸟记录，"
            "仅提取「观测开始时间」的开始日期（YYYY-MM-DD，忽略具体时间），并完整读取观测点名称、省市及鸟种数量<br>"
            "2. eBird 官网「Download My Data」导出的个人全量历史记录包 <code>MyEBirdData.csv</code><br>"
            "3. 任意包含「鸟种 / 中文名、数量（及可选日期、地点）」列的 Excel / CSV 文件。"
        )
        self.lbl_file_desc.setWordWrap(True)
        self.lbl_file_desc.setOpenExternalLinks(True)
        self.lbl_file_desc.setObjectName("SecondaryBodyLabel")
        file_v.addWidget(self.lbl_file_desc)

        file_form = QFormLayout()
        self.edit_file_default_date = QLineEdit(default_d)
        self.edit_file_default_date.setPlaceholderText("仅当表格不含日期/观测开始时间列时生效")
        self.edit_file_default_loc = QLineEdit(initial_location.strip())
        self.edit_file_default_loc.setPlaceholderText("仅当表格不含观测点名称/地点列时生效")
        file_form.addRow("无日期列备用日期:", self.edit_file_default_date)
        file_form.addRow("无地点列备用地点:", self.edit_file_default_loc)
        file_v.addLayout(file_form)

        file_btn_row = QHBoxLayout()
        self.btn_pick_file = QPushButton("📂 选择 .xlsx / .csv 记录文件并导入...")
        self.btn_pick_file.setObjectName("PrimaryButton")
        self.btn_pick_file.setMinimumHeight(36)
        self.btn_pick_file.clicked.connect(self._import_from_file_dialog)
        file_btn_row.addWidget(self.btn_pick_file, 1)
        file_v.addLayout(file_btn_row)

        quick_links_row = QHBoxLayout()
        quick_links_row.setSpacing(8)
        btn_birdreport_web = QPushButton("🌐 打开中国观鸟记录中心")
        btn_birdreport_web.setObjectName("SubtleActionBtn")
        btn_birdreport_web.setMinimumHeight(32)
        btn_birdreport_web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://www.birdreport.cn/")))
        quick_links_row.addWidget(btn_birdreport_web, 1)

        btn_ebird_dl = QPushButton("🌐 打开 eBird 个人数据导出页")
        btn_ebird_dl.setObjectName("SubtleActionBtn")
        btn_ebird_dl.setMinimumHeight(32)
        btn_ebird_dl.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ebird.org/downloadMyData")))
        quick_links_row.addWidget(btn_ebird_dl, 1)
        file_v.addLayout(quick_links_row)

        self.lbl_file_result = QLabel("")
        self.lbl_file_result.setWordWrap(True)
        self.lbl_file_result.setObjectName("AccentPrimaryLabel")
        file_v.addWidget(self.lbl_file_result)
        file_v.addStretch(1)

        self.tabs.addTab(tab_file, "导入数据")

        # ---- Tab 3: eBird Checklist S-Code Online Sync ----
        tab_ebird = QWidget()
        eb_v = QVBoxLayout(tab_ebird)
        eb_v.setSpacing(10)

        lbl_eb_desc = QLabel(
            "如果你同时使用 eBird 记录观鸟，只需粘贴一条或多条 eBird 清单编号（S 开头）或网页链接，"
            "即可通过 eBird 官方接口直接拉取该清单的日期、观鸟点（含省市坐标）及全部鸟种！"
        )
        lbl_eb_desc.setWordWrap(True)
        lbl_eb_desc.setObjectName("SecondaryBodyLabel")
        eb_v.addWidget(lbl_eb_desc)

        eb_key_row = QHBoxLayout()
        eb_key_row.addWidget(QLabel("eBird API Key:"))
        self.edit_eb_key = QLineEdit(self.svc.ebird_svc.get_api_key())
        self.edit_eb_key.setPlaceholderText("与常用鸟点共享同一个免费 eBird API Key")
        self.edit_eb_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        eb_key_row.addWidget(self.edit_eb_key, 1)
        eb_v.addLayout(eb_key_row)

        self.edit_eb_sub_ids = QPlainTextEdit()
        self.edit_eb_sub_ids.setMaximumHeight(120)
        self.edit_eb_sub_ids.setPlaceholderText(
            "粘贴一个或多个清单编号或链接（每行一个或空格分隔），例如：\n"
            "S198273645\n"
            "https://ebird.org/checklist/S198273645"
        )
        eb_v.addWidget(self.edit_eb_sub_ids)

        self.btn_sync_eb_cl = QPushButton("🔄 在线同步 eBird 清单")
        self.btn_sync_eb_cl.setObjectName("PrimaryButton")
        self.btn_sync_eb_cl.setMinimumHeight(36)
        self.btn_sync_eb_cl.clicked.connect(self._start_ebird_checklist_sync)
        eb_v.addWidget(self.btn_sync_eb_cl)

        self.lbl_eb_sync_status = QLabel("")
        self.lbl_eb_sync_status.setWordWrap(True)
        self.lbl_eb_sync_status.setObjectName("AccentPrimaryLabel")
        eb_v.addWidget(self.lbl_eb_sync_status)
        eb_v.addStretch(1)

        self.tabs.addTab(tab_ebird, "ebird清单同步")

        splitter.addWidget(right_box)
        splitter.setSizes([560, 620])

        # Bottom Row
        bot_row = QHBoxLayout()
        bot_row.addStretch(1)
        btn_done = QPushButton("完成关闭")
        btn_done.clicked.connect(self.accept)
        bot_row.addWidget(btn_done)
        root.addLayout(bot_row)

        self._refresh_checklists_table(select_date=initial_date)
        self.edit_br_id_or_url.setFocus()

    # ---------------- Left Pane Logic ----------------

    def select_all_checklists(self) -> None:
        if self.cl_table.rowCount() > 0:
            self.cl_table.selectAll()

    def cl_table_clear_selection(self) -> None:
        self.cl_table.clearSelection()

    def _on_header_section_clicked(self, logical_index: int) -> None:
        if logical_index != 0 or self.cl_table.rowCount() == 0:
            return
        if len(self._selected_checklist_rows()) == self.cl_table.rowCount():
            self.cl_table.clearSelection()
        else:
            self.cl_table.selectAll()

    def _checklist_for_row(self, row: int) -> BirdingChecklist | None:
        if row < 0 or row >= self.cl_table.rowCount():
            return None
        it = self.cl_table.item(row, 0)
        if it is not None:
            cid = it.data(Qt.ItemDataRole.UserRole)
            if isinstance(cid, int) and cid in self._checklist_by_id:
                return self._checklist_by_id[cid]
        if 0 <= row < len(self._checklists):
            return self._checklists[row]
        return None

    def _selected_checklist_rows(self) -> list[int]:
        sel_model = self.cl_table.selectionModel()
        if sel_model is None:
            return []
        rows = sorted({idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < self.cl_table.rowCount()})
        return rows

    def selected_checklists(self) -> list[BirdingChecklist]:
        out: list[BirdingChecklist] = []
        for r in self._selected_checklist_rows():
            cl = self._checklist_for_row(r)
            if cl is not None:
                out.append(cl)
        return out

    def _sync_row_check_marks(self, selected_rows_set: set[int]) -> None:
        tok = get_active_theme()
        checked_fg = QColor(tok.primary)
        unchecked_fg = QColor(tok.text_muted)
        with QSignalBlocker(self.cl_table):
            for r_idx in range(self.cl_table.rowCount()):
                it = self.cl_table.item(r_idx, 0)
                if it is None:
                    continue
                is_sel = r_idx in selected_rows_set
                it.setText("☑" if is_sel else "☐")
                it.setForeground(checked_fg if is_sel else unchecked_fg)

    def _refresh_checklists_table(self, select_date: str = "") -> None:
        tok = get_active_theme()
        kw_filter = self.edit_filter_date.text().strip()
        total_in_db = self.svc.db.count_checklists()
        self._checklists = self.svc.db.list_checklists(keyword=kw_filter, include_items=False, limit=5000)
        if kw_filter:
            self.left_box.setTitle(
                f"📚 已同步的本人观鸟记录单（筛选出 {len(self._checklists)} / {total_in_db} 篇 · 支持多选批量删除）"
            )
        else:
            self.left_box.setTitle(
                f"📚 已同步的本人观鸟记录单（共 {total_in_db} 篇 · 支持勾选或 Shift 连选批量删除）"
            )
        self.btn_clear_all_cl.setEnabled(total_in_db > 0)
        self.btn_select_all_cl.setEnabled(len(self._checklists) > 0)

        self._checklist_by_id = {cl.checklist_id: cl for cl in self._checklists}
        src_labels = {"birdreport": "记录中心", "ebird": "eBird", "manual": "手动录入"}
        target_cid: int | None = None
        with QSignalBlocker(self.cl_table):
            self.cl_table.clearSelection()
            self.cl_table.setRowCount(len(self._checklists))
            for r_idx, cl in enumerate(self._checklists):
                chk_item = make_table_item(
                    "☐",
                    sort_type="text",
                    align=Qt.AlignmentFlag.AlignCenter,
                    foreground=QColor(tok.text_muted),
                    user_data=cl.checklist_id,
                )

                dt_lbl = cl.obs_date
                loc_parts = [x for x in (cl.admin_label, cl.location_name) if x]
                loc_lbl = " · ".join(loc_parts) if loc_parts else "（未填地点）"
                src_txt = src_labels.get(cl.source, cl.source)
                if cl.external_id:
                    src_txt = f"{src_txt} · {cl.external_id}"

                self.cl_table.setItem(r_idx, 0, chk_item)
                self.cl_table.setItem(r_idx, 1, make_table_item(dt_lbl, sort_type="date"))
                self.cl_table.setItem(r_idx, 2, make_table_item(loc_lbl, sort_type="text"))
                self.cl_table.setItem(
                    r_idx,
                    3,
                    make_table_item(
                        f"{cl.species_count} 种",
                        sort_type="number",
                        sort_value=cl.species_count,
                        align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    ),
                )
                self.cl_table.setItem(r_idx, 4, make_table_item(src_txt, sort_type="text"))
                if select_date and cl.obs_date == select_date[:10] and target_cid is None:
                    target_cid = cl.checklist_id
            self._cl_sort.reapply_if_sorted()

        target_row = 0
        if target_cid is not None:
            for r_idx in range(self.cl_table.rowCount()):
                it0 = self.cl_table.item(r_idx, 0)
                if it0 is not None and it0.data(Qt.ItemDataRole.UserRole) == target_cid:
                    target_row = r_idx
                    break

        if self._checklists:
            self.cl_table.selectRow(target_row)
            self._on_checklist_selected()
        else:
            self.items_table.setRowCount(0)
            self._update_delete_button_state(0)
            if kw_filter and total_in_db > 0:
                self.lbl_detail_header.setText(f"未找到匹配「{kw_filter}」的观鸟记录")
            else:
                self.lbl_detail_header.setText("暂无观鸟记录（请在右侧导入 Excel/CSV 或输入报告ID/链接同步）")

    def _update_delete_button_state(self, sel_count: int) -> None:
        self.btn_clear_sel_cl.setEnabled(sel_count > 0)
        self.btn_del_cl.setEnabled(sel_count > 0)
        self.btn_jump_photos.setEnabled(sel_count == 1)
        self.btn_add_sp.setEnabled(sel_count == 1)
        if sel_count <= 1:
            self.btn_del_cl.setText("🗑 删除所选 (1)" if sel_count == 1 else "🗑 删除所选")
            self.btn_del_cl.setObjectName("")
        else:
            self.btn_del_cl.setText(f"🗑 批量删除 ({sel_count} 篇)")
            self.btn_del_cl.setObjectName("DangerPrimaryBtn")
        st = self.btn_del_cl.style()
        if st is not None:
            st.unpolish(self.btn_del_cl)
            st.polish(self.btn_del_cl)

    def _selected_checklist(self) -> BirdingChecklist | None:
        rows = self._selected_checklist_rows()
        if not rows:
            cl = self._checklist_for_row(self.cl_table.currentRow())
            return self.svc.db.get_checklist(cl.checklist_id) if cl is not None else None
        cur = self.cl_table.currentRow()
        target_r = cur if cur in rows else rows[-1]
        cl = self._checklist_for_row(target_r)
        return self.svc.db.get_checklist(cl.checklist_id) if cl is not None else None

    def _on_checklist_selected(self) -> None:
        sel_rows = self._selected_checklist_rows()
        self._sync_row_check_marks(set(sel_rows))
        self._update_delete_button_state(len(sel_rows))

        if not sel_rows:
            self.items_table.setRowCount(0)
            self.lbl_detail_header.setText("未选中记录（点击行或左侧勾选框可单选/多选）")
            return

        cl = self._selected_checklist()
        if cl is None:
            self.items_table.setRowCount(0)
            return

        if len(sel_rows) > 1:
            selected_cls = self.selected_checklists()
            total_sp_records = sum(c.species_count for c in selected_cls)
            self.lbl_detail_header.setText(
                f"☑ 已多选 {len(sel_rows)} 篇观鸟记录（合计 {total_sp_records} 条鸟种记录 · 可点击下方「批量删除」或按 Delete 键）"
            )
        else:
            loc = cl.location_name or cl.admin_label or "未命名地点"
            ext = f" [{cl.external_id}]" if cl.external_id else ""
            self.lbl_detail_header.setText(f"📋 {cl.obs_date}{ext} · {loc}（共 {len(cl.items)} 种）")

        self.items_table.setRowCount(len(cl.items))
        for idx, it in enumerate(cl.items):
            self.items_table.setItem(idx, 0, make_table_item(it.common_name_cn, sort_type="text"))
            self.items_table.setItem(idx, 1, make_table_item(it.scientific_name or "-", sort_type="text"))
            self.items_table.setItem(
                idx,
                2,
                make_table_item(
                    it.count_str,
                    sort_type="number",
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                ),
            )
        self._items_sort.reapply_if_sorted()

    def _jump_to_selected_date(self) -> None:
        cl = self._selected_checklist()
        if cl is None:
            return
        self.jump_to_date_requested.emit(cl.obs_date)
        self.accept()

    def _manual_add_species_to_selected(self) -> None:
        cl = self._selected_checklist()
        if cl is None:
            QMessageBox.information(self, "提示", "请先在左侧选择一篇观鸟记录。")
            return
        txt, ok = QInputDialog.getText(self, "补录鸟种", "输入鸟种中文名、拼音首字母(如 ptcn)或学名（可加空格写数量，如：普通翠鸟 2）：")
        if not ok or not txt.strip():
            return
        parts = txt.strip().split()
        cnt = 1
        sp_raw = txt.strip()
        if len(parts) >= 2 and parts[-1].isdigit():
            cnt = int(parts[-1])
            sp_raw = " ".join(parts[:-1])

        taxon = self.svc.resolve_species_any(sp_raw)
        if taxon is None:
            matches = self.svc.taxonomy.search(sp_raw, limit=1, prefer_china=True)
            taxon = matches[0] if matches else None

        cn = taxon.common_name_cn if taxon else sp_raw
        sci = taxon.scientific_name if taxon else ""
        cl.items.append(ChecklistItem(common_name_cn=cn, scientific_name=sci, count_num=cnt, count_str=str(cnt)))
        self.svc.db.upsert_checklist(
            cl.obs_date,
            cl.items,
            checklist_id=cl.checklist_id,
            obs_time=cl.obs_time,
            source=cl.source,
            external_id=cl.external_id,
            location_name=cl.location_name,
            province=cl.province,
            city=cl.city,
            ebird_loc_id=cl.ebird_loc_id,
            lat=cl.lat,
            lng=cl.lng,
            notes=cl.notes,
        )
        self._refresh_checklists_table(select_date=cl.obs_date)
        self.checklists_changed.emit()

    def _delete_selected_checklists(self, *, confirm: bool = True) -> int:
        chosen = self.selected_checklists()
        if not chosen:
            return 0

        if confirm:
            if len(chosen) == 1:
                only = chosen[0]
                prompt = f"确定删除 {only.obs_date}（{only.location_name or '未填地点'}）的观鸟记录吗？"
                title = "删除记录"
            else:
                preview_lines = [
                    f"• {c.obs_date} · {c.location_name or c.admin_label or '未填地点'}（{c.species_count} 种）"
                    for c in chosen[:5]
                ]
                if len(chosen) > 5:
                    preview_lines.append(f"• ... 等共 {len(chosen)} 篇记录")
                prompt = (
                    f"确定批量删除选中的 {len(chosen)} 篇观鸟记录吗？\n\n"
                    + "\n".join(preview_lines)
                    + "\n\n（注：仅删除观鸟报告单，不会删除您的任何照片。）"
                )
                title = "批量删除观鸟记录"

            ans = QMessageBox.question(self, title, prompt)
            if ans != QMessageBox.StandardButton.Yes:
                return 0

        deleted = self.svc.db.delete_checklists([c.checklist_id for c in chosen])
        self._refresh_checklists_table()
        self.checklists_changed.emit()
        return deleted

    def _delete_selected_checklist(self) -> None:
        self._delete_selected_checklists(confirm=True)

    def _clear_all_checklists(self, *, confirm: bool = True) -> int:
        total = self.svc.db.count_checklists()
        if total <= 0:
            return 0
        if confirm:
            ans = QMessageBox.question(
                self,
                "清空全部观鸟记录",
                f"确定要一次性清空全部 {total} 篇已导入的观鸟记录吗？\n\n（注：仅清空观鸟报告单，不会删除您的任何照片或鸟种标签。）",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return 0
        deleted = self.svc.db.clear_all_checklists()
        self._refresh_checklists_table()
        self.checklists_changed.emit()
        return deleted

    # ---------------- Right Pane: Tab 1 (BirdReport ID / URL Sync + Paste) ----------------

    def _start_birdreport_id_sync(self) -> None:
        raw = self.edit_br_id_or_url.text().strip()
        if not raw:
            QMessageBox.information(
                self,
                "请输入报告ID或链接",
                "请输入中国观鸟记录中心的报告编号（如 2026112501740）或粘贴报告链接（https://www.birdreport.cn/home/record/page.html?param=...）。",
            )
            return

        from bird_gallery.birdreport_sync import parse_birdreport_inputs

        targets = parse_birdreport_inputs(raw)
        if not targets:
            QMessageBox.warning(
                self,
                "格式提示",
                "未识别到有效的观鸟记录中心报告编号（如 2026112501740）或报告链接（https://www.birdreport.cn/home/record/page.html?param=...）。",
            )
            return

        self.btn_sync_br_id.setEnabled(False)
        self.lbl_br_sync_status.setText("🔄 正在调用本机 Edge/Chrome 浏览器获取观鸟记录中心报告（如需验证请在弹出窗口中完成）...")

        worker = _BirdReportSyncWorker(str(self.svc.db.db_path), raw)
        worker.status_changed.connect(self.lbl_br_sync_status.setText)
        worker.finished_ok.connect(self._on_birdreport_sync_done)
        worker.failed.connect(lambda err, fallback_url=targets[0].start_url: self._on_birdreport_sync_failed(err, fallback_url))
        self._tracker.start(worker)

    def _on_birdreport_sync_done(self, res_obj: object) -> None:
        self.btn_sync_br_id.setEnabled(True)
        synced: list[BirdingChecklist] = res_obj  # type: ignore[assignment]
        if synced:
            self.edit_br_id_or_url.clear()
            first = synced[0]
            total_sp = sum(c.species_count for c in synced)
            loc_info = f" · {first.location_name}" if first.location_name else ""
            ext_info = f" {first.external_id}" if first.external_id else ""
            self.lbl_br_sync_status.setText(
                f"✓ 同步成功！报告{ext_info}（{first.obs_date}{loc_info}，共 {total_sp} 种鸟类）已保存并关联同日照片！"
            )
            self._refresh_checklists_table(select_date=first.obs_date)
            self.checklists_changed.emit()
            return
        self.lbl_br_sync_status.setText("⚠ 未提取到有效鸟种数据，可点击重试或在下方直接粘贴/导入表格。")

    def _on_birdreport_sync_failed(self, err: str, fallback_url: str = "") -> None:
        self.btn_sync_br_id.setEnabled(True)
        self.lbl_br_sync_status.setText(f"⚠ 同步未完成：{err}")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("观鸟记录中心同步提示")
        box.setText(f"{err}\n\n您也可以在系统浏览器中打开报告页面，复制鸟种列表粘贴到下方，或直接导入导出的 Excel/CSV 表格。")
        btn_open = box.addButton("🌐 在浏览器打开报告页", QMessageBox.ButtonRole.ActionRole) if fallback_url else None
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if btn_open is not None and box.clickedButton() == btn_open:
            QDesktopServices.openUrl(QUrl(fallback_url))

    def _get_paste_date_str(self) -> str:
        return normalize_date_str(self.edit_paste_date.text().strip()) or self.edit_paste_date.text().strip()

    def _set_paste_date_str(self, raw_date: str) -> None:
        norm = normalize_date_str(raw_date) or date.today().isoformat()
        with QSignalBlocker(self.edit_paste_date):
            self.edit_paste_date.setText(norm)

    def _on_paste_loc_text_edited(self, text: str, *, force_popup: bool = False) -> None:
        kw = text.strip()
        kw_low = kw.lower()
        if self._selected_paste_loc_meta is not None and kw != str(self._selected_paste_loc_meta.get("name") or ""):
            self._selected_paste_loc_meta = None

        items: list[str] = []
        candidates: dict[str, dict[str, object]] = {}
        seen_names: set[str] = set()

        # 1. 我的鸟点 (Favorite locations — supports name, eBird name/L-code, province/city, & Pinyin fuzzy match)
        for fav in self.svc.ebird_svc.list_favorites():
            matched = not kw
            if not matched:
                py_init, py_full = compute_pinyin_fields(fav.name)
                hay = " ".join(
                    [
                        fav.name.lower(),
                        (fav.ebird_loc_name or "").lower(),
                        (fav.ebird_loc_id or "").lower(),
                        (fav.province or "").lower(),
                        (fav.city or "").lower(),
                        py_init,
                        py_full,
                    ]
                )
                matched = kw_low in hay
            if matched:
                extra_parts: list[str] = []
                if fav.admin_label:
                    extra_parts.append(fav.admin_label)
                if fav.ebird_loc_id:
                    extra_parts.append(fav.ebird_loc_id)
                suffix = f" [{' · '.join(extra_parts)}]" if extra_parts else ""
                label = f"⭐ {fav.name}{suffix}"
                items.append(label)
                candidates[label] = {
                    "name": fav.name,
                    "ebird_loc_id": fav.ebird_loc_id or "",
                    "lat": fav.lat,
                    "lng": fav.lng,
                    "province": fav.province or "",
                    "city": fav.city or "",
                }
                seen_names.add(fav.name)

        # 2. eBird 热点模糊搜索 (supports Chinese, English, Pinyin initials, & L-code)
        if kw:
            for hs in self.svc.ebird_svc.search_cached_hotspots(kw, limit=15):
                sp_info = f" · {hs.num_species}种" if hs.num_species else ""
                label = f"🧭 {hs.loc_name} [{hs.loc_id}{sp_info}]"
                if label not in candidates:
                    items.append(label)
                    candidates[label] = {
                        "name": hs.loc_name,
                        "ebird_loc_id": hs.loc_id,
                        "lat": hs.lat,
                        "lng": hs.lng,
                        "province": "",
                        "city": "",
                    }

        # 3. 历史观鸟点兜底
        for hist in self.svc.db.list_distinct_location_names():
            if hist in seen_names:
                continue
            if not kw:
                matched = True
            else:
                py_init, py_full = compute_pinyin_fields(hist)
                matched = kw_low in hist.lower() or kw_low in py_init or kw_low in py_full
            if matched:
                label = f"📍 {hist}"
                items.append(label)
                candidates[label] = {
                    "name": hist,
                    "ebird_loc_id": "",
                    "lat": None,
                    "lng": None,
                    "province": "",
                    "city": "",
                }
                if len(items) >= 22:
                    break

        self._paste_loc_candidates = candidates
        self._paste_loc_completer_model.setStringList(items[:22])
        if items and (kw or force_popup):
            self._paste_loc_completer.complete()

    def _on_paste_loc_completer_activated(self, label: str) -> None:
        meta = self._paste_loc_candidates.get(label)
        clean_name = str(meta["name"]) if meta is not None else label.strip()
        self._selected_paste_loc_meta = meta

        def _apply_clean_name() -> None:
            self.edit_paste_loc.setText(clean_name)

        QTimer.singleShot(0, _apply_clean_name)

    def _preview_paste_parse(self) -> None:
        raw = self.edit_paste_text.toPlainText()
        if not raw.strip():
            self._current_draft = None
            self.lbl_parse_preview.clear()
            return

        if self.svc.is_tabular_checklist_text(raw):
            self._current_draft = None
            line_cnt = sum(1 for ln in raw.splitlines() if ln.strip()) - 1
            self.lbl_parse_preview.setText(
                f"✓ 检测到导出的多列记录表格（约 {max(1, line_cnt)} 行），点击下方「保存粘贴文本鸟单」即可按报告编号自动拆分导入！"
            )
            return

        cur_date = self._get_paste_date_str()
        cur_loc = self.edit_paste_loc.text().strip()
        direct = self.svc.parse_birdreport_text(raw)
        draft = self.svc.parse_birdreport_text(
            raw,
            default_date=cur_date,
            default_location=cur_loc,
        )
        self._current_draft = draft
        if direct.obs_date and direct.obs_date != cur_date:
            self._set_paste_date_str(direct.obs_date)
        if direct.location_name and direct.location_name != cur_loc:
            self._selected_paste_loc_meta = None
            self.edit_paste_loc.setText(direct.location_name)

        if not draft.items:
            self.lbl_parse_preview.setText("尚未识别出标准中文鸟名")
        else:
            preview_names = "、".join(f"{it.common_name_cn}({it.count_str})" for it in draft.items[:10])
            more = f" 等共 {len(draft.items)} 种" if len(draft.items) > 10 else f"（共 {len(draft.items)} 种）"
            self.lbl_parse_preview.setText(f"✓ 识别预览：{preview_names}{more}")

    def _save_pasted_checklist(self) -> None:
        raw = self.edit_paste_text.toPlainText()
        cur_date = self._get_paste_date_str()
        cur_loc = self.edit_paste_loc.text().strip()

        if self.svc.is_tabular_checklist_text(raw):
            try:
                cl_cnt, sp_cnt = self.svc.import_tabular_text(
                    raw,
                    default_date=cur_date,
                    default_location=cur_loc,
                )
            except Exception as exc:
                QMessageBox.warning(self, "无法保存", str(exc))
                return
            self.edit_paste_text.clear()
            self._selected_paste_loc_meta = None
            self.edit_paste_loc.clear()
            self.lbl_parse_preview.setText(f"✓ 已按报告编号拆分保存 {cl_cnt} 篇观鸟记录（累计 {sp_cnt} 条鸟种记录）")
            self._refresh_checklists_table()
            self.checklists_changed.emit()
            return

        draft = self.svc.parse_birdreport_text(
            raw,
            default_date=cur_date,
            default_location=cur_loc,
        )
        # Honor user-edited Date / Location fields first; fall back to text-parsed values only when blank
        draft.obs_date = cur_date or draft.obs_date
        draft.location_name = cur_loc or draft.location_name
        if (
            self._selected_paste_loc_meta is not None
            and cur_loc == str(self._selected_paste_loc_meta.get("name") or "")
        ):
            if self._selected_paste_loc_meta.get("ebird_loc_id"):
                draft.ebird_loc_id = str(self._selected_paste_loc_meta["ebird_loc_id"])
            if self._selected_paste_loc_meta.get("lat") is not None:
                draft.lat = float(self._selected_paste_loc_meta["lat"])  # type: ignore[arg-type]
            if self._selected_paste_loc_meta.get("lng") is not None:
                draft.lng = float(self._selected_paste_loc_meta["lng"])  # type: ignore[arg-type]
            if self._selected_paste_loc_meta.get("province"):
                draft.province = str(self._selected_paste_loc_meta["province"])
            if self._selected_paste_loc_meta.get("city"):
                draft.city = str(self._selected_paste_loc_meta["city"])

        try:
            saved = self.svc.save_parsed_draft(draft, source="birdreport")
        except ValueError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return

        self.edit_paste_text.clear()
        self._selected_paste_loc_meta = None
        self.edit_paste_loc.clear()
        self.lbl_parse_preview.setText(f"✓ 已保存 {saved.obs_date} 鸟单（共 {saved.species_count} 种）")
        self._refresh_checklists_table(select_date=saved.obs_date)
        self.checklists_changed.emit()

    # ---------------- Right Pane: Tab 2 (File Import) ----------------

    def _import_from_file_dialog(self) -> None:
        file_str, _ = QFileDialog.getOpenFileName(
            self,
            "选择观鸟记录表格文件 (.xlsx / .csv)",
            str(Path.home()),
            "观鸟记录文件 (*.xlsx *.csv *.tsv *.txt);;所有文件 (*.*)",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if not file_str:
            return
        try:
            cl_cnt, sp_cnt = self.svc.import_checklist_file(
                file_str,
                default_date=self.edit_file_default_date.text().strip(),
                default_location=self.edit_file_default_loc.text().strip(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return

        self.lbl_file_result.setText(f"✓ 导入成功！共归档 {cl_cnt} 篇观鸟记录（累计 {sp_cnt} 条鸟种记录）。")
        self._refresh_checklists_table()
        self.checklists_changed.emit()

    # ---------------- Right Pane: Tab 3 (eBird S-ID Sync) ----------------

    def _start_ebird_checklist_sync(self) -> None:
        key = self.edit_eb_key.text().strip()
        if key:
            self.svc.ebird_svc.set_api_key(key)
        if not self.svc.ebird_svc.get_api_key():
            QMessageBox.warning(self, "缺少 API Key", "请先填入免费的 eBird API Key。")
            return

        raw_ids = self.edit_eb_sub_ids.toPlainText().strip()
        if not raw_ids:
            QMessageBox.information(self, "提示", "请输入至少一个 eBird 清单编号（如 S198273645）或链接。")
            return

        self.btn_sync_eb_cl.setEnabled(False)
        self.lbl_eb_sync_status.setText("正在连接 eBird 官方服务器同步清单...")

        worker = _EBirdChecklistSyncWorker(str(self.svc.db.db_path), raw_ids)
        worker.finished_ok.connect(self._on_ebird_sync_done)
        worker.failed.connect(self._on_ebird_sync_failed)
        self._tracker.start(worker)

    def _on_ebird_sync_done(self, res_obj: object) -> None:
        self.btn_sync_eb_cl.setEnabled(True)
        synced: list[BirdingChecklist] = res_obj  # type: ignore[assignment]
        if not synced:
            self.lbl_eb_sync_status.setText("⚠ 未能拉取到有效鸟种数据，请检查清单编号是否正确。")
            return
        total_sp = sum(c.species_count for c in synced)
        self.edit_eb_sub_ids.clear()
        self.lbl_eb_sync_status.setText(f"✓ 同步成功！已拉取 {len(synced)} 篇 eBird 清单（共 {total_sp} 种鸟类）。")
        self._refresh_checklists_table(select_date=synced[0].obs_date)
        self.checklists_changed.emit()

    def _on_ebird_sync_failed(self, err: str) -> None:
        self.btn_sync_eb_cl.setEnabled(True)
        self.lbl_eb_sync_status.setText("")
        QMessageBox.warning(self, "eBird 同步失败", err)

    def done(self, result: int) -> None:
        self._tracker.shutdown(800)
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._tracker.shutdown(800)
        super().closeEvent(event)
