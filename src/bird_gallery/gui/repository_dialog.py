"""Visual Photo Repository configuration, composable folder-level builder, ingest preview, and undo dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.catalog import CatalogService
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.navigator_panel import FastFolderPickerDialog
from bird_gallery.gui.table_utils import configure_modern_table, make_table_item
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme
from bird_gallery.models import FilterQuery, PhotoRecord
from bird_gallery.repository import (
    REPO_PRESETS,
    REPO_TOKEN_MAP,
    REPO_TOKENS,
    IngestMode,
    PhotoRepositoryService,
    RepositoryConfig,
    RepositoryPlan,
)


class RepositoryDialog(QDialog):
    """3-tab studio dialog for configuring the archive repository, running move/copy ingest, and undoing batches."""

    repository_changed = Signal(str)  # status toast message whenever config/ingest/undo mutates state

    def __init__(
        self,
        parent: QWidget | None,
        catalog: CatalogService,
        repo_service: PhotoRepositoryService,
        *,
        selected_photos: list[PhotoRecord] | None = None,
        initial_tab: int = 0,
        on_before_file_ops: Callable[[set[str]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.repo_service = repo_service
        self._selected_photos = list(selected_photos or [])
        self._on_before_file_ops = on_before_file_ops
        self._config: RepositoryConfig = self.repo_service.load_config()
        self._current_plan: RepositoryPlan | None = None
        self._last_batch_id: int | None = None
        self._did_change = False
        self._syncing_level_ui = False

        self.setWindowTitle("照片仓库目录管理与智能入仓")
        self.resize(900, 660)
        self._build_ui()
        self._load_config_into_ui()
        self._reload_history_table()

        if initial_tab == 1 and self._config.is_configured:
            self.tabs.setCurrentIndex(1)
            self._refresh_ingest_plan()
        elif initial_tab == 2:
            self.tabs.setCurrentIndex(2)
        else:
            self.tabs.setCurrentIndex(0)

    @property
    def modified(self) -> bool:
        return self._did_change

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_window_theme_chrome(self)

    # ---------------- UI Construction ----------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        root.addWidget(self.tabs, 1)

        self._build_tab_config()
        self._build_tab_ingest()
        self._build_tab_history()
        self.tabs.currentChanged.connect(self._on_tab_changed)

        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("SubtleActionBtn")
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        root.addLayout(foot)

    def _build_tab_config(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(6, 12, 6, 8)
        lay.setSpacing(10)

        # 1. Root folder selector card
        root_card = QFrame()
        root_card.setObjectName("InspectorCard")
        rc_l = QVBoxLayout(root_card)
        rc_l.setContentsMargins(12, 10, 12, 10)
        rc_l.setSpacing(6)

        lbl_r = QLabel("仓库根目录（专门用于存放整理归档后的照片）")
        lbl_r.setObjectName("CardSectionTitle")
        rc_l.addWidget(lbl_r)

        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self.edit_root_dir = QLineEdit()
        self.edit_root_dir.setPlaceholderText("选择或输入本地仓库目录路径（例如 D:\\鸟羽集仓库）")
        self.edit_root_dir.textChanged.connect(self._update_preview_path)
        path_row.addWidget(self.edit_root_dir, 1)

        self.btn_pick_root = QPushButton("选择目录...")
        self.btn_pick_root.setObjectName("SubtleActionBtn")
        self.btn_pick_root.setIcon(get_svg_icon("folder", color=get_active_theme().text_primary, size=14))
        self.btn_pick_root.setIconSize(QSize(14, 14))
        self.btn_pick_root.clicked.connect(self._pick_root_dir)
        path_row.addWidget(self.btn_pick_root)

        self.btn_open_root = QPushButton("打开目录")
        self.btn_open_root.setObjectName("SubtleActionBtn")
        self.btn_open_root.clicked.connect(self._open_root_dir)
        path_row.addWidget(self.btn_open_root)
        rc_l.addLayout(path_row)
        lay.addWidget(root_card)

        # 2. Quick Presets
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lbl_pre = QLabel("常用目录模板：")
        lbl_pre.setObjectName("MutedHintLabel")
        preset_row.addWidget(lbl_pre)
        for pname, plevels in REPO_PRESETS:
            b = QPushButton(pname)
            b.setObjectName("CompactActionBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, lvls=plevels: self._apply_preset(lvls))
            preset_row.addWidget(b)
        preset_row.addStretch(1)
        lay.addLayout(preset_row)

        # 3. Composable Level Builder (Left: folder hierarchy levels, Right: selectable token bricks)
        builder_row = QHBoxLayout()
        builder_row.setSpacing(10)

        # Left card: folder hierarchy
        lvl_card = QFrame()
        lvl_card.setObjectName("InspectorCard")
        lvl_v = QVBoxLayout(lvl_card)
        lvl_v.setContentsMargins(12, 10, 12, 10)
        lvl_v.setSpacing(8)

        lbl_lv = QLabel("目录父子层级（从上到下依次为父目录 → 子目录）")
        lbl_lv.setObjectName("CardSectionTitle")
        lvl_v.addWidget(lbl_lv)

        self.list_levels = QListWidget()
        self.list_levels.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list_levels.currentRowChanged.connect(self._on_level_row_selected)
        lvl_v.addWidget(self.list_levels, 1)

        lvl_btns = QHBoxLayout()
        lvl_btns.setSpacing(6)
        self.btn_add_level = QPushButton("＋ 新增子层级")
        self.btn_add_level.setObjectName("PrimaryButton")
        self.btn_add_level.clicked.connect(self._add_level)
        self.btn_move_up = QPushButton("▲ 上移")
        self.btn_move_up.setObjectName("SubtleActionBtn")
        self.btn_move_up.clicked.connect(lambda: self._move_level(-1))
        self.btn_move_down = QPushButton("▼ 下移")
        self.btn_move_down.setObjectName("SubtleActionBtn")
        self.btn_move_down.clicked.connect(lambda: self._move_level(1))
        self.btn_del_level = QPushButton("删除该层")
        self.btn_del_level.setObjectName("DangerActionBtn")
        self.btn_del_level.clicked.connect(self._remove_level)
        for b in (self.btn_add_level, self.btn_move_up, self.btn_move_down, self.btn_del_level):
            lvl_btns.addWidget(b)
        lvl_v.addLayout(lvl_btns)
        builder_row.addWidget(lvl_card, 5)

        # Right card: module bricks for the currently selected level
        tok_card = QFrame()
        tok_card.setObjectName("InspectorCard")
        tok_v = QVBoxLayout(tok_card)
        tok_v.setContentsMargins(12, 10, 12, 10)
        tok_v.setSpacing(8)

        tok_hdr = QHBoxLayout()
        self.lbl_active_level = QLabel("为当前层级组合模块积木（可多选拼在同一目录名）")
        self.lbl_active_level.setObjectName("CardSectionTitle")
        tok_hdr.addWidget(self.lbl_active_level, 1)
        tok_hdr.addWidget(QLabel("同层连接符:"))
        self.combo_sep = QComboBox()
        self.combo_sep.addItem("下划线 ( _ )", "_")
        self.combo_sep.addItem("短横线 ( - )", "-")
        self.combo_sep.addItem("中圆点 ( · )", "·")
        self.combo_sep.addItem("空格", " ")
        self.combo_sep.currentIndexChanged.connect(self._on_separator_changed)
        tok_hdr.addWidget(self.combo_sep)
        tok_v.addLayout(tok_hdr)

        self._token_buttons: dict[str, QPushButton] = {}
        group_titles = [
            ("taxonomy", "鸟类分类"),
            ("time", "拍摄时间"),
            ("location", "拍摄地点"),
            ("meta", "特征标签"),
        ]
        for g_key, g_title in group_titles:
            g_lbl = QLabel(g_title)
            g_lbl.setObjectName("MutedHintLabel")
            tok_v.addWidget(g_lbl)

            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 2)
            grid.setHorizontalSpacing(6)
            grid.setVerticalSpacing(6)
            items = [t for t in REPO_TOKENS if t.group == g_key]
            for idx, spec in enumerate(items):
                btn = QPushButton(f"{spec.label}  ({spec.sample})")
                btn.setObjectName("TagFilterChip")
                btn.setCheckable(True)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, k=spec.key: self._on_token_toggled(k))
                self._token_buttons[spec.key] = btn
                grid.addWidget(btn, idx // 2, idx % 2)
            tok_v.addLayout(grid)

        tok_v.addStretch(1)
        builder_row.addWidget(tok_card, 6)
        lay.addLayout(builder_row, 1)

        # 4. Live Path Preview + Default Options + Save Bar
        prev_card = QFrame()
        prev_card.setObjectName("ExifPlaque")
        pv_l = QVBoxLayout(prev_card)
        pv_l.setContentsMargins(12, 9, 12, 9)
        pv_l.setSpacing(6)

        self.lbl_preview_summary = QLabel("")
        self.lbl_preview_summary.setObjectName("MutedHintLabel")
        pv_l.addWidget(self.lbl_preview_summary)

        self.lbl_preview_path = QLabel("")
        self.lbl_preview_path.setObjectName("ExifCameraLine")
        self.lbl_preview_path.setWordWrap(True)
        pv_l.addWidget(self.lbl_preview_path)
        lay.addWidget(prev_card)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(12)
        opt_row.addWidget(QLabel("默认入仓方式："))
        self.rb_cfg_move = QRadioButton("移动入仓（迁入仓库并更新图库路径）")
        self.rb_cfg_copy = QRadioButton("复制入仓（保留原位置文件）")
        self._cfg_mode_group = QButtonGroup(self)
        self._cfg_mode_group.addButton(self.rb_cfg_move, 0)
        self._cfg_mode_group.addButton(self.rb_cfg_copy, 1)
        opt_row.addWidget(self.rb_cfg_move)
        opt_row.addWidget(self.rb_cfg_copy)

        self.chk_skip_unclassified = QCheckBox("跳过尚未归类鸟种的照片")
        opt_row.addWidget(self.chk_skip_unclassified)
        opt_row.addStretch(1)

        self.btn_save_cfg = QPushButton("保存配置")
        self.btn_save_cfg.setObjectName("SubtleActionBtn")
        self.btn_save_cfg.clicked.connect(self._save_config_clicked)
        opt_row.addWidget(self.btn_save_cfg)

        self.btn_go_ingest = QPushButton("保存并前往入仓 →")
        self.btn_go_ingest.setObjectName("PrimaryButton")
        self.btn_go_ingest.clicked.connect(self._save_and_go_ingest)
        opt_row.addWidget(self.btn_go_ingest)
        lay.addLayout(opt_row)

        self.tabs.addTab(tab, "1. 目录结构配置")

    def _build_tab_ingest(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(6, 12, 6, 8)
        lay.setSpacing(10)

        ctrl_card = QFrame()
        ctrl_card.setObjectName("InspectorCard")
        cc = QVBoxLayout(ctrl_card)
        cc.setContentsMargins(12, 10, 12, 10)
        cc.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(12)
        row1.addWidget(QLabel("入仓范围："))
        self.rb_scope_outside = QRadioButton("所有仓库目录外的图库照片")
        self.rb_scope_selected = QRadioButton(f"仅当前选中的照片 ({len(self._selected_photos)} 张)")
        self.rb_scope_selected.setEnabled(len(self._selected_photos) > 0)
        self._scope_group = QButtonGroup(self)
        self._scope_group.addButton(self.rb_scope_outside, 0)
        self._scope_group.addButton(self.rb_scope_selected, 1)
        if self._selected_photos:
            self.rb_scope_selected.setChecked(True)
        else:
            self.rb_scope_outside.setChecked(True)
        self._scope_group.idClicked.connect(lambda _i: self._refresh_ingest_plan())
        row1.addWidget(self.rb_scope_outside)
        row1.addWidget(self.rb_scope_selected)

        self.chk_include_in_repo = QCheckBox("同时重排仓库内不符合当前规则的照片")
        self.chk_include_in_repo.toggled.connect(lambda _c: self._refresh_ingest_plan())
        row1.addWidget(self.chk_include_in_repo)
        row1.addStretch(1)
        cc.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(12)
        row2.addWidget(QLabel("本次执行方式："))
        self.rb_run_move = QRadioButton("移动入仓（原文件移至仓库，数据库同步更新，可撤销）")
        self.rb_run_copy = QRadioButton("复制入仓（保留原文件，在仓库生成副本，可撤销）")
        self._run_mode_group = QButtonGroup(self)
        self._run_mode_group.addButton(self.rb_run_move, 0)
        self._run_mode_group.addButton(self.rb_run_copy, 1)
        self._run_mode_group.idClicked.connect(lambda _i: self._refresh_ingest_plan())
        row2.addWidget(self.rb_run_move)
        row2.addWidget(self.rb_run_copy)
        row2.addStretch(1)

        btn_refresh = QPushButton("刷新预览")
        btn_refresh.setObjectName("SubtleActionBtn")
        btn_refresh.clicked.connect(self._refresh_ingest_plan)
        row2.addWidget(btn_refresh)
        cc.addLayout(row2)
        lay.addWidget(ctrl_card)

        self.lbl_plan_summary = QLabel("请先在「目录结构配置」中设置仓库根目录。")
        self.lbl_plan_summary.setObjectName("SecondaryBodyLabel")
        lay.addWidget(self.lbl_plan_summary)

        self.table_plan = QTableWidget(0, 4)
        self.table_plan.setHorizontalHeaderLabels(["文件名", "鸟种", "目标仓库路径", "状态"])
        self._plan_sort = configure_modern_table(
            self.table_plan,
            column_types=("text", "text", "text", "text"),
            initial_widths=(175, 130, 310, 145),
            stretch_last=True,
        )
        lay.addWidget(self.table_plan, 1)

        run_row = QHBoxLayout()
        run_row.setSpacing(8)
        self.btn_undo_last = QPushButton("↶ 撤销刚才的入仓")
        self.btn_undo_last.setObjectName("SubtleActionBtn")
        self.btn_undo_last.setVisible(False)
        self.btn_undo_last.clicked.connect(self._undo_last_batch)
        run_row.addWidget(self.btn_undo_last)
        run_row.addStretch(1)

        self.btn_execute = QPushButton("执行入仓")
        self.btn_execute.setObjectName("PrimaryButton")
        self.btn_execute.setMinimumWidth(160)
        self.btn_execute.setMinimumHeight(34)
        self.btn_execute.clicked.connect(self._execute_ingest)
        run_row.addWidget(self.btn_execute)
        lay.addLayout(run_row)

        self.tabs.addTab(tab, "2. 入仓预览与执行")

    def _build_tab_history(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(6, 12, 6, 8)
        lay.setSpacing(10)

        hint = QLabel(
            "所有移动/复制入仓操作均持久化记录在此（重启软件后仍可撤销）。"
            "撤销移动会将照片移回原目录并恢复图库路径；撤销复制会安全删除仓库中生成的副本并清理空文件夹。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("MutedHintLabel")
        lay.addWidget(hint)

        self.table_history = QTableWidget(0, 6)
        self.table_history.setHorizontalHeaderLabels(["批次", "时间", "方式", "照片数", "目录格式", "状态"])
        self._history_sort = configure_modern_table(
            self.table_history,
            column_types=("number", "date", "text", "number", "text", "text"),
            initial_widths=(64, 152, 68, 82, 235, 145),
            stretch_last=True,
        )
        self.table_history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table_history.itemSelectionChanged.connect(self._sync_history_buttons)
        lay.addWidget(self.table_history, 1)

        h_row = QHBoxLayout()
        h_row.addStretch(1)
        self.btn_undo_selected_batch = QPushButton("↶ 撤销选中的入仓批次")
        self.btn_undo_selected_batch.setObjectName("DangerActionBtn")
        self.btn_undo_selected_batch.setEnabled(False)
        self.btn_undo_selected_batch.clicked.connect(self._undo_selected_history_batch)
        h_row.addWidget(self.btn_undo_selected_batch)
        lay.addLayout(h_row)

        self.tabs.addTab(tab, "3. 入仓历史与撤销")

    # ---------------- Config Tab Logic ----------------

    def _load_config_into_ui(self) -> None:
        self.edit_root_dir.setText(self._config.root_dir)
        sep_idx = self.combo_sep.findData(self._config.separator)
        if sep_idx >= 0:
            self.combo_sep.setCurrentIndex(sep_idx)
        self.rb_cfg_move.setChecked(self._config.default_mode == "move")
        self.rb_cfg_copy.setChecked(self._config.default_mode == "copy")
        self.rb_run_move.setChecked(self._config.default_mode == "move")
        self.rb_run_copy.setChecked(self._config.default_mode == "copy")
        self.chk_skip_unclassified.setChecked(self._config.skip_unclassified)
        self._rebuild_levels_list(select_row=0)
        self._update_preview_path()

    def _pick_root_dir(self) -> None:
        picker = FastFolderPickerDialog(self, "选择照片仓库根目录")
        if picker.exec() == QDialog.DialogCode.Accepted:
            chosen = picker.selected_folder()
            if chosen:
                self.edit_root_dir.setText(chosen)

    def _open_root_dir(self) -> None:
        raw_dir = self.edit_root_dir.text().strip()
        if not raw_dir:
            QMessageBox.information(self, "未设置仓库目录", "请先选择一个仓库目录路径。")
            return
        p = Path(raw_dir)
        if not p.exists():
            QMessageBox.information(self, "目录不存在", "请先选择一个已存在的仓库目录（或执行入仓时将自动创建）。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _apply_preset(self, preset_levels: list[list[str]]) -> None:
        self._config.levels = [list(lvl) for lvl in preset_levels]
        self._rebuild_levels_list(select_row=0)
        self._update_preview_path()

    def _rebuild_levels_list(self, *, select_row: int = 0) -> None:
        self._syncing_level_ui = True
        self.list_levels.clear()
        sep = self._current_separator()
        for idx, lvl in enumerate(self._config.levels):
            labels = sep.join(REPO_TOKEN_MAP[k].label for k in lvl if k in REPO_TOKEN_MAP) or "（空层级·请在右侧勾选）"
            item = QListWidgetItem(f"第 {idx + 1} 级目录：{labels}")
            self.list_levels.addItem(item)
        if self.list_levels.count() > 0:
            row = max(0, min(select_row, self.list_levels.count() - 1))
            self.list_levels.setCurrentRow(row)
        self._syncing_level_ui = False
        self._on_level_row_selected(self.list_levels.currentRow())

    def _current_separator(self) -> str:
        return str(self.combo_sep.currentData() or "_")

    def _on_separator_changed(self) -> None:
        self._config.separator = self._current_separator()
        self._rebuild_levels_list(select_row=self.list_levels.currentRow())
        self._update_preview_path()

    def _on_level_row_selected(self, row: int) -> None:
        if self._syncing_level_ui:
            return
        valid = 0 <= row < len(self._config.levels)
        self.btn_move_up.setEnabled(valid and row > 0)
        self.btn_move_down.setEnabled(valid and row < len(self._config.levels) - 1)
        self.btn_del_level.setEnabled(valid and len(self._config.levels) > 1)
        if not valid:
            return
        cur_tokens = set(self._config.levels[row])
        self.lbl_active_level.setText(f"第 {row + 1} 级目录包含的模块积木（可多选组合）")
        for key, btn in self._token_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key in cur_tokens)
            btn.blockSignals(False)

    def _on_token_toggled(self, token_key: str) -> None:
        row = self.list_levels.currentRow()
        if not (0 <= row < len(self._config.levels)):
            return
        lvl = list(self._config.levels[row])
        checked = self._token_buttons[token_key].isChecked()
        if checked and token_key not in lvl:
            lvl.append(token_key)
        elif (not checked) and token_key in lvl:
            if len(lvl) == 1:
                # Prevent emptying the only token in a level; remind user to delete level instead
                self._token_buttons[token_key].blockSignals(True)
                self._token_buttons[token_key].setChecked(True)
                self._token_buttons[token_key].blockSignals(False)
                return
            lvl.remove(token_key)
        self._config.levels[row] = lvl
        self._rebuild_levels_list(select_row=row)
        self._update_preview_path()

    def _add_level(self) -> None:
        # Pick a sensible unused token as default for the new child level
        used = {t for lvl in self._config.levels for t in lvl}
        default_tok = next(
            (k for k in ("species_cn", "date", "location", "family_cn", "order_cn", "year", "primary_tag") if k not in used),
            "date",
        )
        self._config.levels.append([default_tok])
        self._rebuild_levels_list(select_row=len(self._config.levels) - 1)
        self._update_preview_path()

    def _move_level(self, delta: int) -> None:
        row = self.list_levels.currentRow()
        target = row + delta
        if not (0 <= row < len(self._config.levels) and 0 <= target < len(self._config.levels)):
            return
        self._config.levels[row], self._config.levels[target] = (
            self._config.levels[target],
            self._config.levels[row],
        )
        self._rebuild_levels_list(select_row=target)
        self._update_preview_path()

    def _remove_level(self) -> None:
        row = self.list_levels.currentRow()
        if len(self._config.levels) <= 1 or not (0 <= row < len(self._config.levels)):
            return
        self._config.levels.pop(row)
        self._rebuild_levels_list(select_row=max(0, row - 1))
        self._update_preview_path()

    def _collect_config_from_ui(self) -> RepositoryConfig:
        mode: IngestMode = "copy" if self.rb_cfg_copy.isChecked() else "move"
        return RepositoryConfig(
            root_dir=self.edit_root_dir.text().strip(),
            levels=[list(lvl) for lvl in self._config.levels if lvl],
            separator=self._current_separator(),
            default_mode=mode,
            skip_unclassified=self.chk_skip_unclassified.isChecked(),
        )

    def _update_preview_path(self) -> None:
        cfg = self._collect_config_from_ui()
        self.lbl_preview_summary.setText(f"目录结构模板：{cfg.format_template_summary()}")
        self.lbl_preview_path.setText(f"示例归档路径：{cfg.preview_sample_path()}")

    def _save_config_clicked(self) -> bool:
        cfg = self._collect_config_from_ui()
        if not cfg.root_dir:
            QMessageBox.warning(self, "请设置仓库目录", "请先选择或输入一个仓库根目录路径。")
            return False
        self._config = self.repo_service.save_config(cfg)
        self.rb_run_move.setChecked(self._config.default_mode == "move")
        self.rb_run_copy.setChecked(self._config.default_mode == "copy")
        self._did_change = True
        self.repository_changed.emit(f"✓ 已保存仓库目录配置：{self._config.format_template_summary()}")
        return True

    def _save_and_go_ingest(self) -> None:
        if self._save_config_clicked():
            self.tabs.setCurrentIndex(1)
            self._refresh_ingest_plan()

    # ---------------- Ingest Preview & Execute Tab Logic ----------------

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self._refresh_ingest_plan()
        elif idx == 2:
            self._reload_history_table()

    def _refresh_ingest_plan(self) -> None:
        cfg = self._collect_config_from_ui()
        if not cfg.root_dir:
            self._current_plan = None
            self.table_plan.setRowCount(0)
            self.lbl_plan_summary.setText("尚未设置仓库根目录，请先在「1. 目录结构配置」中指定仓库目录。")
            self.btn_execute.setEnabled(False)
            return

        mode: IngestMode = "copy" if self.rb_run_copy.isChecked() else "move"
        include_in_repo = self.chk_include_in_repo.isChecked()
        if self.rb_scope_selected.isChecked() and self._selected_photos:
            # Ensure latest metadata from DB for selected photos
            ids = self.catalog.ensure_indexed(self._selected_photos)
            candidates = [p for pid in ids if (p := self.catalog.db.get_photo(pid, include_detections=False)) is not None]
        else:
            candidates = self.catalog.db.query_photos(
                FilterQuery(include_rejected=False, limit=100_000)
            )

        plan = self.repo_service.plan_ingest(
            candidates,
            cfg,
            mode=mode,
            include_in_repo=include_in_repo,
        )
        self._current_plan = plan

        planned_cnt = len(plan.planned_items)
        sidecar_cnt = plan.planned_sidecar_count
        mode_txt = "移动" if mode == "move" else "复制"
        sc_note = f"（含 {sidecar_cnt} 个同名附属文件）" if sidecar_cnt > 0 else ""
        self.lbl_plan_summary.setText(
            f"预览结果（{mode_txt} → {cfg.root_dir}）："
            f"将入仓 {planned_cnt} 张{sc_note} · 已在仓库跳过 {plan.skipped_in_repo_count} 张 · "
            f"未归类跳过 {plan.skipped_unclassified_count} 张 · 原文件缺失 {plan.missing_count} 张"
        )
        self.btn_execute.setEnabled(planned_cnt > 0)
        self.btn_execute.setText(f"执行{mode_txt}入仓 ({planned_cnt} 张)")

        tok = get_active_theme()
        # Show planned items first, capped at 500 preview rows for instant UI responsiveness
        ordered_items = sorted(plan.items, key=lambda it: (0 if it.status == "planned" else 1))
        shown = ordered_items[:500]
        self.table_plan.setUpdatesEnabled(False)
        self.table_plan.setRowCount(len(shown))
        for r_idx, it in enumerate(shown):
            muted = QColor(tok.text_muted) if it.status != "planned" else None
            i_name = make_table_item(it.source_path.name, sort_type="text", foreground=muted)
            i_sp = make_table_item(it.photo.display_species_full, sort_type="text", foreground=muted)
            i_dst = make_table_item(str(Path(it.relative_folder) / it.target_path.name), sort_type="text", foreground=muted)
            st_txt = it.reason or it.status
            if it.status == "planned" and it.sidecars:
                sc_exts = ", ".join(sc_src.suffix.lower() for sc_src, _ in it.sidecars[:3])
                if len(it.sidecars) > 3:
                    sc_exts += "…"
                st_txt = f"{st_txt} (+{len(it.sidecars)} 附属: {sc_exts})"
            i_st = make_table_item(st_txt, sort_type="text", foreground=muted)
            self.table_plan.setItem(r_idx, 0, i_name)
            self.table_plan.setItem(r_idx, 1, i_sp)
            self.table_plan.setItem(r_idx, 2, i_dst)
            self.table_plan.setItem(r_idx, 3, i_st)
        self._plan_sort.reapply_if_sorted()
        self.table_plan.setUpdatesEnabled(True)

    def _execute_ingest(self) -> None:
        if self._current_plan is None or not self._current_plan.planned_items:
            return
        # Persist current config before running
        cfg = self._collect_config_from_ui()
        self._config = self.repo_service.save_config(cfg)

        plan = self._current_plan
        cnt = len(plan.planned_items)
        sc_cnt = plan.planned_sidecar_count
        mode_lbl = "移动" if plan.mode == "move" else "复制"
        sc_line = f"同时同步{mode_lbl} {sc_cnt} 个同名附属文件（如 .acr / .xmp 等）。\n" if sc_cnt > 0 else ""
        extra = (
            "原位置文件将迁入仓库目录，图库数据库会自动同步最新路径（所有鸟种、标签、相册与封面完整保留）。"
            if plan.mode == "move"
            else "原位置文件保持不变，会在仓库目录中按规则生成整理副本。"
        )
        ans = QMessageBox.question(
            self,
            f"确认{mode_lbl}入仓",
            f"即将{mode_lbl} {cnt} 张照片到仓库目录：\n{cfg.root_dir}\n"
            f"目录结构：{cfg.format_template_summary()}\n"
            f"{sc_line}\n{extra}\n\n"
            "完成后随时可一键撤销，是否立即执行？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        if self._on_before_file_ops is not None:
            self._on_before_file_ops({str(it.source_path) for it in plan.planned_items})

        report = self.repo_service.execute_plan(plan)
        if report.succeeded > 0:
            self._did_change = True
            self._last_batch_id = report.batch_id
            self.btn_undo_last.setVisible(report.batch_id is not None)
            sc_toast = f"（含 {report.sidecar_succeeded} 个附属文件）" if report.sidecar_succeeded > 0 else ""
            self.repository_changed.emit(f"✓ 已{mode_lbl} {report.succeeded} 张照片{sc_toast}进入仓库（可随时撤销）")

        self._reload_history_table()
        self._refresh_ingest_plan()

        err_msg = ""
        if report.errors:
            preview_errs = "\n".join(f"- {n}: {e}" for n, e in report.errors[:5])
            err_msg = f"\n\n失败 {report.failed + report.sidecar_failed} 项：\n{preview_errs}"
        sc_done = f"\n同步附属文件：{report.sidecar_succeeded} 个" if report.sidecar_succeeded > 0 else ""
        QMessageBox.information(
            self,
            f"{mode_lbl}入仓完成",
            f"成功{mode_lbl}：{report.succeeded} 张{sc_done}\n跳过：{report.skipped} 张\n失败：{report.failed} 张{err_msg}",
        )

    def _undo_last_batch(self) -> None:
        if self._last_batch_id is None:
            return
        self._perform_undo_batch(self._last_batch_id)

    # ---------------- History & Undo Tab Logic ----------------

    def _reload_history_table(self) -> None:
        batches = self.catalog.db.list_repository_batches(limit=60)
        tok = get_active_theme()
        self.table_history.setRowCount(len(batches))
        for r_idx, b in enumerate(batches):
            bid = int(b["id"])
            is_undone = bool(b["is_undone"])
            mode_txt = "移动" if str(b["mode"]) == "move" else "复制"
            status_txt = f"已撤销 ({str(b['undone_at'] or '')[:16].replace('T', ' ')})" if is_undone else "可撤销"
            muted = QColor(tok.text_muted) if is_undone else None
            col_specs = [
                (f"#{bid}", "number", bid, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, (bid, is_undone, mode_txt, int(b["item_count"]))),
                (str(b["created_at"] or "")[:19].replace("T", " "), "date", None, None, None),
                (mode_txt, "text", None, Qt.AlignmentFlag.AlignCenter, None),
                (f"{int(b['item_count'])} 张", "number", int(b["item_count"]), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, None),
                (str(b["template"] or ""), "text", None, None, None),
                (status_txt, "text", None, None, None),
            ]
            for c_idx, (val, stype, sval, align, udata) in enumerate(col_specs):
                item = make_table_item(
                    val,
                    sort_type=stype,
                    sort_value=sval,
                    align=align,
                    foreground=muted,
                    user_data=udata,
                )
                self.table_history.setItem(r_idx, c_idx, item)
        self._history_sort.reapply_if_sorted()
        self._sync_history_buttons()

    def _sync_history_buttons(self) -> None:
        row = self.table_history.currentRow()
        if row < 0:
            self.btn_undo_selected_batch.setEnabled(False)
            return
        first_item = self.table_history.item(row, 0)
        payload = first_item.data(Qt.ItemDataRole.UserRole) if first_item is not None else None
        self.btn_undo_selected_batch.setEnabled(bool(payload) and not bool(payload[1]))

    def _undo_selected_history_batch(self) -> None:
        row = self.table_history.currentRow()
        if row < 0:
            return
        first_item = self.table_history.item(row, 0)
        payload = first_item.data(Qt.ItemDataRole.UserRole) if first_item is not None else None
        if not payload or payload[1]:
            return
        self._perform_undo_batch(int(payload[0]))

    def _perform_undo_batch(self, batch_id: int) -> None:
        from bird_gallery.repository import SIDECAR_EXTENSIONS

        items = self.catalog.db.get_repository_batch_items(batch_id)
        if not items:
            return
        sc_cnt = sum(
            1
            for r in items
            if r["photo_id"] is None and Path(str(r["target_path"])).suffix.lower() in SIDECAR_EXTENSIONS
        )
        photo_cnt = len(items) - sc_cnt
        sc_hint = f"及 {sc_cnt} 个附属文件" if sc_cnt > 0 else ""
        ans = QMessageBox.question(
            self,
            "确认撤销入仓批次",
            f"确定要撤销批次 #{batch_id}（共 {photo_cnt} 张照片{sc_hint}）吗？\n\n"
            "• 若为「移动入仓」：文件将移回原目录，图库路径同步恢复；\n"
            "• 若为「复制入仓」：将删除仓库中此次生成的副本文件。\n"
            "同时自动清理因此留下的空子目录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        if self._on_before_file_ops is not None:
            self._on_before_file_ops({str(r["target_path"]) for r in items})

        res = self.repo_service.undo_batch(batch_id)
        if res.restored > 0 or res.sidecar_restored > 0:
            self._did_change = True
            if self._last_batch_id == batch_id:
                self._last_batch_id = None
                self.btn_undo_last.setVisible(False)
            sc_undo_note = f"（含 {res.sidecar_restored} 个附属文件）" if res.sidecar_restored > 0 else ""
            self.repository_changed.emit(f"✓ 已撤销入仓批次 #{batch_id}（恢复 {res.restored} 张照片{sc_undo_note}）")

        self._reload_history_table()
        if self.tabs.currentIndex() == 1:
            self._refresh_ingest_plan()

        err_msg = ""
        if res.errors:
            err_msg = "\n\n跳过/失败：\n" + "\n".join(f"- {n}: {e}" for n, e in res.errors[:5])
        sc_undo_done = f"（含 {res.sidecar_restored} 个附属文件）" if res.sidecar_restored > 0 else ""
        QMessageBox.information(
            self,
            "撤销完成",
            f"批次 #{batch_id} 已撤销：成功恢复 {res.restored} 张{sc_undo_done}，失败 {res.failed} 项。{err_msg}",
        )
