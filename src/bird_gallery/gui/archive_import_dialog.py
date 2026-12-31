"""Dialog for importing already-organized bird photo folders with fast folder-based species & spot matching."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.archive_importer import (
    ArchiveImportSummary,
    ArchivePreviewItem,
    OrganizedArchiveImporter,
)
from bird_gallery.catalog import CatalogService
from bird_gallery.config import EngineConfig
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.navigator_panel import FastFolderPickerDialog
from bird_gallery.gui.table_utils import configure_modern_table, make_table_item
from bird_gallery.gui.theme import enable_windows_dark_titlebar, get_active_theme
from bird_gallery.gui.workers import WorkerTracker


class _ArchiveScanWorker(QThread):
    progress_changed = Signal(int, int, str)
    scan_finished = Signal(object)  # list[ArchivePreviewItem]
    scan_failed = Signal(str)

    def __init__(
        self,
        db_path: Path,
        thumbnail_dir: Path,
        root_folder: Path,
        *,
        match_species: bool,
        match_location: bool,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.thumbnail_dir = thumbnail_dir
        self.root_folder = root_folder
        self.match_species = match_species
        self.match_location = match_location
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        self.requestInterruption()

    def run(self) -> None:
        try:
            db = GalleryDatabase(self.db_path)
            cfg = EngineConfig(db_path=self.db_path, thumbnail_dir=self.thumbnail_dir)
            cat = CatalogService(db, config=cfg)
            importer = OrganizedArchiveImporter(cat)
            items = importer.scan_archive_folder(
                self.root_folder,
                match_species=self.match_species,
                match_location=self.match_location,
                on_progress=lambda cur, tot, fp: None if self._cancelled else self.progress_changed.emit(cur, tot, fp.name),
            )
            if not self._cancelled:
                self.scan_finished.emit(items)
        except Exception as exc:
            if not self._cancelled:
                self.scan_failed.emit(str(exc))


class _ArchiveCommitWorker(QThread):
    progress_changed = Signal(int, int, str)
    commit_finished = Signal(object)  # ArchiveImportSummary
    commit_failed = Signal(str)

    def __init__(
        self,
        db_path: Path,
        thumbnail_dir: Path,
        root_folder: Path,
        items: list[ArchivePreviewItem],
        *,
        apply_species: bool,
        apply_location: bool,
        default_album_id: int | None,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.thumbnail_dir = thumbnail_dir
        self.root_folder = root_folder
        self.items = items
        self.apply_species = apply_species
        self.apply_location = apply_location
        self.default_album_id = default_album_id
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        self.requestInterruption()

    def run(self) -> None:
        try:
            db = GalleryDatabase(self.db_path)
            cfg = EngineConfig(db_path=self.db_path, thumbnail_dir=self.thumbnail_dir)
            cat = CatalogService(db, config=cfg)
            importer = OrganizedArchiveImporter(cat)
            summary = importer.commit_archive_import(
                self.root_folder,
                self.items,
                apply_species=self.apply_species,
                apply_location=self.apply_location,
                default_album_id=self.default_album_id,
                on_progress=lambda cur, tot, fp: None if self._cancelled else self.progress_changed.emit(cur, tot, fp.name),
                should_cancel=lambda: self._cancelled or self.isInterruptionRequested(),
            )
            if not self._cancelled:
                self.commit_finished.emit(summary)
        except Exception as exc:
            if not self._cancelled:
                self.commit_failed.emit(str(exc))


class ArchiveImportDialog(QDialog):
    """Interactive dialog for importing already-organized bird photo folders into the library."""

    def __init__(
        self,
        parent: QWidget | None,
        catalog: CatalogService,
        *,
        initial_folder: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self._tracker = WorkerTracker(self)
        self._root_folder: Path | None = initial_folder
        self._items: list[ArchivePreviewItem] = []
        self._summary: ArchiveImportSummary | None = None

        self.setWindowTitle("📦 已整理照片智能入库归档")
        self.resize(980, 640)
        enable_windows_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # ---- 1. Folder & Album Picker Row ----
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(QLabel("目标目录:"))

        self.edit_folder = QLineEdit(str(initial_folder) if initial_folder else "")
        self.edit_folder.setReadOnly(True)
        self.edit_folder.setPlaceholderText("请选择已按鸟种 / 地点整理好的照片根目录...")
        top_row.addWidget(self.edit_folder, 1)

        self.btn_pick_folder = QPushButton("📂 选择文件夹...")
        self.btn_pick_folder.setObjectName("SubtleActionBtn")
        self.btn_pick_folder.clicked.connect(self._pick_folder)
        top_row.addWidget(self.btn_pick_folder)

        top_row.addWidget(QLabel("加入相册:"))
        self.combo_album = QComboBox()
        self.combo_album.addItem("（不自动加入相册）", None)
        for alb in self.catalog.list_albums():
            self.combo_album.addItem(alb.name, alb.album_id)
        top_row.addWidget(self.combo_album)
        root.addLayout(top_row)

        # ---- 2. Smart Matching Options ----
        opt_box = QGroupBox("智能补全与归档规则")
        opt_row = QHBoxLayout(opt_box)
        opt_row.setSpacing(18)

        self.chk_species = QCheckBox("优先按当前/父级文件夹名自动补全鸟种信息")
        self.chk_species.setChecked(True)
        self.chk_species.toggled.connect(self._refresh_views)
        opt_row.addWidget(self.chk_species)

        self.chk_location = QCheckBox("按文件夹名自动匹配已登记观鸟点")
        self.chk_location.setChecked(True)
        self.chk_location.toggled.connect(self._refresh_views)
        opt_row.addWidget(self.chk_location)
        opt_row.addStretch(1)
        root.addWidget(opt_box)

        # ---- 3. Summary Banner ----
        self.lbl_summary = QLabel("请选择一个已整理的照片文件夹，系统将快速扫描并预览识别结果（原图保持在原磁盘位置不动）。")
        self.lbl_summary.setObjectName("AccentPrimaryLabel")
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)

        # ---- 4. Photo Preview Table ----
        preview_box = QGroupBox("🖼 照片识别预览")
        prev_v = QVBoxLayout(preview_box)
        self.preview_table = QTableWidget(0, 4)
        self.preview_table.setHorizontalHeaderLabels(
            ["文件名", "所在文件夹", "自动识别鸟种", "匹配已登记观鸟点"]
        )
        self._preview_sort = configure_modern_table(
            self.preview_table,
            column_types=("text", "text", "text", "text"),
            initial_widths=(190, 230, 210, 160),
            stretch_last=True,
        )
        prev_v.addWidget(self.preview_table)
        root.addWidget(preview_box, 1)

        # ---- 5. Progress Bar & Bottom Action Buttons ----
        bot_row = QHBoxLayout()
        bot_row.setSpacing(10)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setMinimumWidth(260)
        bot_row.addWidget(self.progress_bar, 1)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("MutedHintLabel")
        bot_row.addWidget(self.lbl_progress)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        bot_row.addWidget(self.btn_cancel)

        self.btn_commit = QPushButton("✓ 开始入库归档")
        self.btn_commit.setObjectName("PrimaryButton")
        self.btn_commit.setMinimumHeight(34)
        self.btn_commit.setMinimumWidth(148)
        self.btn_commit.setEnabled(False)
        self.btn_commit.clicked.connect(self._start_commit)
        bot_row.addWidget(self.btn_commit)

        root.addLayout(bot_row)

        if initial_folder is not None and initial_folder.is_dir():
            self.load_folder(initial_folder)

    def import_summary(self) -> ArchiveImportSummary | None:
        return self._summary

    def _pick_folder(self) -> None:
        picker = FastFolderPickerDialog(self, "选择已整理完成的照片文件夹")
        if picker.exec() == QDialog.DialogCode.Accepted:
            folder_str = picker.selected_folder()
            if folder_str:
                self.load_folder(Path(folder_str))

    def load_folder(self, folder: Path, *, synchronous: bool = False) -> None:
        """Scan `folder` and populate preview table (synchronous=True for headless tests)."""
        self._root_folder = folder.resolve()
        self.edit_folder.setText(str(self._root_folder))
        self.btn_commit.setEnabled(False)
        self.btn_pick_folder.setEnabled(False)

        if synchronous:
            importer = OrganizedArchiveImporter(self.catalog)
            items = importer.scan_archive_folder(
                self._root_folder,
                match_species=True,
                match_location=True,
            )
            self._on_scan_finished(items)
            return

        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.lbl_progress.setText("正在扫描文件夹并识别鸟种与观鸟点...")
        worker = _ArchiveScanWorker(
            self.catalog.db.db_path,
            self.catalog.config.thumbnail_dir,
            self._root_folder,
            match_species=True,
            match_location=True,
        )
        worker.progress_changed.connect(self._on_worker_progress)
        worker.scan_finished.connect(self._on_scan_finished)
        worker.scan_failed.connect(self._on_scan_failed)
        self._tracker.start(worker)

    def _on_worker_progress(self, cur: int, tot: int, fname: str) -> None:
        self.progress_bar.setRange(0, max(1, tot))
        self.progress_bar.setValue(cur)
        self.lbl_progress.setText(f"[{cur}/{tot}] {fname}")

    def _on_scan_finished(self, items_obj: object) -> None:
        self.progress_bar.setVisible(False)
        self.lbl_progress.clear()
        self.btn_pick_folder.setEnabled(True)
        self._items = list(items_obj)  # type: ignore[arg-type]
        self._refresh_views()
        self.btn_commit.setEnabled(len(self._items) > 0)

    def _on_scan_failed(self, err: str) -> None:
        self.progress_bar.setVisible(False)
        self.lbl_progress.clear()
        self.btn_pick_folder.setEnabled(True)
        QMessageBox.warning(self, "扫描失败", err)

    def _refresh_views(self) -> None:
        use_sp = self.chk_species.isChecked()
        use_loc = self.chk_location.isChecked()

        sp_cnt = sum(1 for it in self._items if use_sp and it.matched_species)
        loc_cnt = sum(1 for it in self._items if use_loc and it.matched_favorite is not None)

        if not self._items:
            self.lbl_summary.setText("当前目录未发现可导入的照片文件。")
        else:
            extra = f"（下方预览前 500 张）" if len(self._items) > 500 else ""
            self.lbl_summary.setText(
                f"共扫描 {len(self._items)} 张照片 · 识别鸟种 {sp_cnt} 张 · 匹配已登记观鸟点 {loc_cnt} 张{extra}"
            )

        preview_slice = self._items[:500]
        self.preview_table.setRowCount(len(preview_slice))
        tok = get_active_theme()

        for r, it in enumerate(preview_slice):
            self.preview_table.setItem(r, 0, make_table_item(it.file_path.name, sort_type="text"))
            self.preview_table.setItem(r, 1, make_table_item(it.rel_folder, sort_type="text"))

            if use_sp and it.matched_species:
                sp_txt = " · ".join(t.common_name_cn for t in it.matched_species)
                sp_item = make_table_item(f"✓ {sp_txt}", sort_type="text", foreground=QColor(tok.primary))
            else:
                sp_item = make_table_item("—", sort_type="text", foreground=QColor(tok.text_muted))
            self.preview_table.setItem(r, 2, sp_item)

            if use_loc and it.matched_favorite is not None:
                loc_item = make_table_item(
                    f"⭐ {it.matched_favorite.name}", sort_type="text", foreground=QColor(tok.primary)
                )
            else:
                loc_item = make_table_item("—", sort_type="text", foreground=QColor(tok.text_muted))
            self.preview_table.setItem(r, 3, loc_item)
        self._preview_sort.reapply_if_sorted()

    def _start_commit(self) -> None:
        if self._root_folder is None or not self._items:
            return
        self.btn_commit.setEnabled(False)
        self.btn_pick_folder.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, len(self._items))
        self.progress_bar.setValue(0)
        self.lbl_progress.setText("正在入库并写入鸟种与观鸟点信息...")

        worker = _ArchiveCommitWorker(
            self.catalog.db.db_path,
            self.catalog.config.thumbnail_dir,
            self._root_folder,
            list(self._items),
            apply_species=self.chk_species.isChecked(),
            apply_location=self.chk_location.isChecked(),
            default_album_id=self.combo_album.currentData(),
        )
        worker.progress_changed.connect(self._on_worker_progress)
        worker.commit_finished.connect(self._on_commit_finished)
        worker.commit_failed.connect(self._on_commit_failed)
        self._tracker.start(worker)

    def _on_commit_finished(self, summary_obj: object) -> None:
        self.progress_bar.setVisible(False)
        self.lbl_progress.clear()
        self._summary = summary_obj  # type: ignore[assignment]
        self.accept()

    def _on_commit_failed(self, err: str) -> None:
        self.progress_bar.setVisible(False)
        self.lbl_progress.clear()
        self.btn_commit.setEnabled(True)
        self.btn_pick_folder.setEnabled(True)
        QMessageBox.critical(self, "入库归档失败", err)

    def done(self, result: int) -> None:
        self._tracker.shutdown(1200)
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._tracker.shutdown(1200)
        super().closeEvent(event)
