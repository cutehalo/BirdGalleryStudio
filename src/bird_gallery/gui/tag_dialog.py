"""Multi-select bird trait tagging dialog and custom tag/category manager dialog."""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.table_utils import CrispTableHeaderView, compute_sort_key
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme
from bird_gallery.models import TagDefinition


class _SortableTagTreeItem(QTreeWidgetItem):
    """Tree table row supporting natural text (col 0) and numeric photo-count (col 1) sorting."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        col = tree.sortColumn() if tree is not None else 0
        stype = "number" if col == 1 else "text"
        k1 = compute_sort_key(self.text(col), sort_type=stype)
        k2 = compute_sort_key(other.text(col), sort_type=stype)
        try:
            return k1 < k2
        except TypeError:
            return str(k1) < str(k2)


class TagManagerDialog(QDialog):
    """Manage built-in and custom bird trait tags & categories (deleting cascades to tagged photos)."""

    tags_modified = Signal()

    def __init__(self, parent: QWidget | None, db: GalleryDatabase) -> None:
        super().__init__(parent)
        self.db = db
        self._did_modify = False

        self.setWindowTitle("管理鸟类特征标签与分类")
        self.resize(560, 520)
        self._build_ui()
        self._reload_tree()

    @property
    def modified(self) -> bool:
        return self._did_modify

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_window_theme_chrome(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hint = QLabel(
            "可自由新增标签或输入新分类名创建自定义分类。删除任意标签或分类时，已打上该标签的照片也会自动清除对应标签。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("MutedHintLabel")
        root.addWidget(hint)

        # Add new tag bar
        add_card = QFrame()
        add_card.setObjectName("InspectorCard")
        add_l = QHBoxLayout(add_card)
        add_l.setContentsMargins(10, 10, 10, 10)
        add_l.setSpacing(8)

        self.combo_category = QComboBox()
        self.combo_category.setEditable(True)
        self.combo_category.setMinimumWidth(120)
        self.combo_category.lineEdit().setPlaceholderText("选择或输入新分类")
        add_l.addWidget(QLabel("分类:"))
        add_l.addWidget(self.combo_category)

        self.edit_tag_name = QLineEdit()
        self.edit_tag_name.setPlaceholderText("输入新标签名（如：贴水飞行、哑光背景）")
        self.edit_tag_name.returnPressed.connect(self._on_add_tag)
        add_l.addWidget(self.edit_tag_name, 1)

        self.btn_add = QPushButton("＋ 添加标签")
        self.btn_add.setObjectName("PrimaryButton")
        self.btn_add.clicked.connect(self._on_add_tag)
        add_l.addWidget(self.btn_add)
        root.addWidget(add_card)

        # Tree grouped by category
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["分类 / 标签名称", "已标记照片数"])
        self.tree.setIndentation(18)
        self.tree.setAlternatingRowColors(True)
        hdr = CrispTableHeaderView(self.tree)
        self.tree.setHeader(hdr)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 360)
        self.tree.setColumnWidth(1, 130)
        hdr.setStretchLastSection(True)
        hdr.setSortIndicatorShown(False)
        self._tree_sort_col = -1
        self._tree_sort_order = Qt.SortOrder.AscendingOrder
        hdr.sectionClicked.connect(self._on_tree_header_clicked)
        self.tree.itemSelectionChanged.connect(self._sync_action_buttons)
        root.addWidget(self.tree, 1)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_rename = QPushButton("重命名")
        self.btn_rename.setObjectName("SubtleActionBtn")
        self.btn_rename.clicked.connect(self._on_rename_selected)
        btn_row.addWidget(self.btn_rename)

        self.btn_delete = QPushButton("删除所选（同步清除图片标签）")
        self.btn_delete.setObjectName("DangerActionBtn")
        self.btn_delete.clicked.connect(self._on_delete_selected)
        btn_row.addWidget(self.btn_delete)

        btn_row.addStretch(1)

        btn_close = QPushButton("完成")
        btn_close.setObjectName("PrimaryButton")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        self._sync_action_buttons()

    def _reload_tree(self) -> None:
        defs = self.db.list_tag_definitions(include_usage=True)
        grouped: OrderedDict[str, list[TagDefinition]] = OrderedDict()
        for td in defs:
            grouped.setdefault(td.category, []).append(td)

        cur_cat = self.combo_category.currentText().strip()
        self.combo_category.blockSignals(True)
        self.combo_category.clear()
        for cat in grouped.keys():
            self.combo_category.addItem(cat)
        if not grouped:
            self.combo_category.addItem("自定义")
        if cur_cat:
            self.combo_category.setEditText(cur_cat)
        self.combo_category.blockSignals(False)

        self.tree.clear()
        tok = get_active_theme()
        cat_font = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
        for cat, items in grouped.items():
            total_usage = sum(it.usage_count for it in items)
            cat_node = _SortableTagTreeItem(self.tree, [f"{cat}  ({len(items)} 个标签)", f"{total_usage} 次标记"])
            cat_node.setFont(0, cat_font)
            cat_node.setForeground(1, QColor(tok.text_muted))
            cat_node.setData(0, Qt.ItemDataRole.UserRole, ("category", cat, len(items), total_usage))
            cat_node.setExpanded(True)
            for td in items:
                suffix = "" if td.is_builtin else "  [自定义]"
                child = _SortableTagTreeItem(cat_node, [f"{td.name}{suffix}", f"{td.usage_count} 张"])
                child.setData(0, Qt.ItemDataRole.UserRole, ("tag", td))
                if td.usage_count == 0:
                    child.setForeground(1, QColor(tok.text_muted))

        if self._tree_sort_col >= 0:
            self.tree.sortItems(self._tree_sort_col, self._tree_sort_order)
        self._sync_action_buttons()

    def _on_tree_header_clicked(self, logical_index: int) -> None:
        if self._tree_sort_col == logical_index:
            next_order = (
                Qt.SortOrder.DescendingOrder
                if self._tree_sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            next_order = Qt.SortOrder.DescendingOrder if logical_index == 1 else Qt.SortOrder.AscendingOrder
        self._tree_sort_col = logical_index
        self._tree_sort_order = next_order
        hdr = self.tree.header()
        hdr.setSortIndicatorShown(True)
        hdr.setSortIndicator(logical_index, next_order)
        self.tree.sortItems(logical_index, next_order)

    def _sync_action_buttons(self) -> None:
        item = self.tree.currentItem()
        payload = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if not payload:
            self.btn_rename.setEnabled(False)
            self.btn_delete.setEnabled(False)
            return
        kind = payload[0]
        self.btn_rename.setEnabled(kind == "tag")
        self.btn_delete.setEnabled(True)

    def _on_add_tag(self) -> None:
        cat = self.combo_category.currentText().strip() or "自定义"
        name = self.edit_tag_name.text().strip()
        if not name:
            QMessageBox.information(self, "请输入标签名", "请先输入要新增的标签名称。")
            return
        try:
            self.db.create_tag_definition(cat, name, is_builtin=False)
        except ValueError as exc:
            QMessageBox.warning(self, "无法添加标签", str(exc))
            return
        self.edit_tag_name.clear()
        self._did_modify = True
        self._reload_tree()
        self.tags_modified.emit()

    def _on_rename_selected(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if not payload or payload[0] != "tag":
            return
        td: TagDefinition = payload[1]
        new_name, ok = QInputDialog.getText(self, "重命名标签", "输入新的标签名称：", text=td.name)
        if not ok or not new_name.strip() or new_name.strip() == td.name:
            return
        try:
            self.db.rename_tag_definition(td.tag_id, new_name.strip())
        except ValueError as exc:
            QMessageBox.warning(self, "无法重命名", str(exc))
            return
        self._did_modify = True
        self._reload_tree()
        self.tags_modified.emit()

    def _on_delete_selected(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if not payload:
            return
        kind = payload[0]
        if kind == "tag":
            td: TagDefinition = payload[1]
            usage_tip = (
                f"\n\n⚠️ 当前有 {td.usage_count} 张照片已打上该标签，删除后将自动清除这些照片上的「{td.name}」标签。"
                if td.usage_count > 0
                else ""
            )
            ans = QMessageBox.question(
                self,
                "确认删除标签",
                f"确定要删除标签「{td.name}」（所属分类：{td.category}）吗？{usage_tip}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self.db.delete_tag_definition(td.tag_id)
            self._did_modify = True
            self._reload_tree()
            self.tags_modified.emit()
        elif kind == "category":
            cat_name = str(payload[1])
            tag_cnt = int(payload[2])
            usage_cnt = int(payload[3])
            ans = QMessageBox.question(
                self,
                "确认删除标签分类",
                f"确定要删除整个分类「{cat_name}」（共 {tag_cnt} 个标签）吗？\n\n"
                f"⚠️ 该分类下所有标签将被删除，涉及的 {usage_cnt} 处照片标签记录也会自动一并清除。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self.db.delete_tag_category(cat_name)
            self._did_modify = True
            self._reload_tree()
            self.tags_modified.emit()


class PhotoTagsDialog(QDialog):
    """Multi-select bird trait tagging popup (supports tri-state batch editing & inline custom tag management)."""

    definitions_changed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        db: GalleryDatabase,
        photo_ids: list[int],
        *,
        target_label: str = "",
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.photo_ids = [int(pid) for pid in dict.fromkeys(photo_ids) if pid is not None]
        self._target_label = target_label
        self._tag_defs: list[TagDefinition] = []
        self._checkboxes: dict[int, QCheckBox] = {}
        self._initial_states: dict[int, Qt.CheckState] = {}
        self._user_override: dict[int, Qt.CheckState] = {}
        self._defs_modified = False

        self.setWindowTitle("设置鸟类特征标签")
        self.resize(560, 500)
        self._build_ui()
        self._reload_tags_ui()

    @property
    def definitions_modified(self) -> bool:
        return self._defs_modified

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_window_theme_chrome(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # Header summary
        n = len(self.photo_ids)
        if self._target_label:
            title_txt = f"为「{self._target_label}」选择特征标签"
        elif n == 1:
            title_txt = "为当前照片选择特征标签"
        else:
            title_txt = f"批量为选中的 {n} 张照片设置特征标签"
        lbl_title = QLabel(title_txt)
        lbl_title.setObjectName("ViewHeaderTitle")
        root.addWidget(lbl_title)

        if n > 1:
            lbl_sub = QLabel("提示：多选时「半选」表示仅部分照片拥有该标签，保持半选不会误改已有记录。")
            lbl_sub.setWordWrap(True)
            lbl_sub.setObjectName("MutedHintLabel")
            root.addWidget(lbl_sub)

        # Search + manage button row
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.edit_filter = QLineEdit()
        self.edit_filter.setPlaceholderText("筛选标签名或分类...")
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.textChanged.connect(self._apply_filter_visibility)
        top_row.addWidget(self.edit_filter, 1)

        self.btn_manage = QPushButton("⚙ 自定义 / 管理标签...")
        self.btn_manage.setObjectName("SubtleActionBtn")
        self.btn_manage.clicked.connect(self._open_tag_manager)
        top_row.addWidget(self.btn_manage)
        root.addLayout(top_row)

        # Scrollable grouped checkboxes
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._groups_host = QWidget()
        self._groups_host.setObjectName("TransparentContainer")
        self._groups_layout = QVBoxLayout(self._groups_host)
        self._groups_layout.setContentsMargins(2, 2, 6, 4)
        self._groups_layout.setSpacing(10)
        scroll.setWidget(self._groups_host)
        root.addWidget(scroll, 1)

        # Footer buttons
        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_clear_all = QPushButton("全部取消勾选")
        btn_clear_all.setObjectName("SubtleActionBtn")
        btn_clear_all.clicked.connect(self._uncheck_all)
        foot.addWidget(btn_clear_all)

        foot.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("SubtleActionBtn")
        btn_cancel.clicked.connect(self.reject)
        foot.addWidget(btn_cancel)

        self.btn_apply = QPushButton("保存标签")
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self.accept)
        foot.addWidget(self.btn_apply)
        root.addLayout(foot)

    def _clear_layout(self, layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _reload_tags_ui(self) -> None:
        # Preserve any edits user already clicked in this session before reopening manager
        for tid, cb in self._checkboxes.items():
            if cb.checkState() != self._initial_states.get(tid):
                self._user_override[tid] = cb.checkState()

        self._clear_layout(self._groups_layout)
        self._checkboxes.clear()
        self._initial_states.clear()

        self._tag_defs = self.db.list_tag_definitions(include_usage=False)
        photo_tag_map = self.db.get_tag_ids_for_photos(self.photo_ids)
        total_photos = max(1, len(self.photo_ids))

        grouped: OrderedDict[str, list[TagDefinition]] = OrderedDict()
        for td in self._tag_defs:
            grouped.setdefault(td.category, []).append(td)

        if not grouped:
            empty = QLabel("当前还没有任何标签，请点击右上角「自定义 / 管理标签」添加。")
            empty.setObjectName("MutedHintLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._groups_layout.addWidget(empty)
            self._groups_layout.addStretch(1)
            return

        for cat, items in grouped.items():
            card = QFrame()
            card.setObjectName("InspectorCard")
            card.setProperty("tag_category", cat)
            cv = QVBoxLayout(card)
            cv.setContentsMargins(12, 9, 12, 10)
            cv.setSpacing(8)

            hdr = QLabel(cat)
            hdr.setObjectName("CardTitleLabel")
            cv.addWidget(hdr)

            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(8)

            cols = 4
            for idx, td in enumerate(items):
                has_cnt = sum(1 for pid in self.photo_ids if td.tag_id in photo_tag_map.get(pid, set()))
                if has_cnt == 0:
                    init_state = Qt.CheckState.Unchecked
                elif has_cnt == total_photos:
                    init_state = Qt.CheckState.Checked
                else:
                    init_state = Qt.CheckState.PartiallyChecked
                self._initial_states[td.tag_id] = init_state

                cb = QCheckBox(td.name)
                cb.setProperty("tag_name", td.name)
                cb.setProperty("tag_category", cat)
                if init_state == Qt.CheckState.PartiallyChecked:
                    cb.setTristate(True)
                    cb.setToolTip(f"当前 {has_cnt}/{total_photos} 张照片已打此标签（点击可统一勾选或取消）")
                final_state = self._user_override.get(td.tag_id, init_state)
                cb.setCheckState(final_state)
                self._checkboxes[td.tag_id] = cb
                grid.addWidget(cb, idx // cols, idx % cols)

            cv.addLayout(grid)
            self._groups_layout.addWidget(card)

        self._groups_layout.addStretch(1)
        self._apply_filter_visibility(self.edit_filter.text())

    def _apply_filter_visibility(self, text: str) -> None:
        kw = text.strip().lower()
        for i in range(self._groups_layout.count()):
            w = self._groups_layout.itemAt(i).widget()
            if w is None or not isinstance(w, QFrame):
                continue
            cat = str(w.property("tag_category") or "").lower()
            cat_match = bool(kw) and kw in cat
            any_visible = False
            for cb in w.findChildren(QCheckBox):
                tname = str(cb.property("tag_name") or "").lower()
                vis = (not kw) or cat_match or (kw in tname)
                cb.setVisible(vis)
                if vis:
                    any_visible = True
            w.setVisible(any_visible)

    def _uncheck_all(self) -> None:
        for cb in self._checkboxes.values():
            cb.setTristate(False)
            cb.setCheckState(Qt.CheckState.Unchecked)

    def _open_tag_manager(self) -> None:
        mgr = TagManagerDialog(self, self.db)
        mgr.exec()
        if mgr.modified:
            self._defs_modified = True
            # Drop stale user overrides for tags that might have been deleted
            valid_ids = {td.tag_id for td in self.db.list_tag_definitions(include_usage=False)}
            self._user_override = {k: v for k, v in self._user_override.items() if k in valid_ids}
            self._reload_tags_ui()
            self.definitions_changed.emit()

    def compute_tag_changes(self) -> tuple[list[int], list[int]]:
        """Return (add_tag_ids, remove_tag_ids) reflecting user changes while respecting tri-state."""
        add_ids: list[int] = []
        remove_ids: list[int] = []
        for tid, cb in self._checkboxes.items():
            init_st = self._initial_states.get(tid, Qt.CheckState.Unchecked)
            cur_st = cb.checkState()
            if cur_st == init_st:
                continue
            if cur_st == Qt.CheckState.Checked:
                add_ids.append(tid)
            elif cur_st == Qt.CheckState.Unchecked:
                remove_ids.append(tid)
        return add_ids, remove_ids
