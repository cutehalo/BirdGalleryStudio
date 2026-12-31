"""Dialog for scanning and cleaning stale catalog records whose source files no longer exist."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.catalog_maintenance import (
    CleanupResult,
    MissingPhotoRecord,
    MissingScanSummary,
    cleanup_missing_photo_records,
    scan_missing_catalog_photos,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.table_utils import configure_modern_table, make_table_item
from bird_gallery.gui.theme import get_active_theme


class _MissingScanWorker(QThread):
    progress = Signal(int, int)
    scan_done = Signal(object)  # MissingScanSummary
    scan_failed = Signal(str)

    def __init__(self, db_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._db_path = Path(db_path)
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            db = GalleryDatabase(self._db_path)
            summary = scan_missing_catalog_photos(
                db,
                progress_cb=lambda done, total: self.progress.emit(done, total),
                cancel_event=self._cancel_event,
            )
            self.scan_done.emit(summary)
        except Exception as exc:
            self.scan_failed.emit(str(exc))


class MissingPhotosCleanupDialog(QDialog):
    """Interactive audit & cleanup studio for catalog entries whose local files were removed."""

    records_cleaned = Signal(object)  # CleanupResult

    def __init__(
        self,
        db: GalleryDatabase,
        thumb_dir: Path,
        parent: QWidget | None = None,
        *,
        auto_start_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.thumb_dir = Path(thumb_dir)
        self._worker: _MissingScanWorker | None = None
        self._last_summary: MissingScanSummary | None = None
        self.last_cleanup_result: CleanupResult | None = None
        self._populating = False

        self.setWindowTitle("扫描并清理缺失原文件记录")
        self.resize(860, 560)
        self._build_ui()
        if auto_start_scan:
            self.start_scan()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel("扫描图库中本地原文件已不存在的失效记录")
        hdr.setStyleSheet("font-size: 15px; font-weight: 700;")
        root.addWidget(hdr)

        hint = QLabel(
            "仅清理数据库记录与对应缓存缩略图，不会触碰磁盘上的任何现存文件。"
            "若某目录位于未挂载的移动硬盘/网络盘，系统会默认取消勾选以防误删。"
        )
        hint.setObjectName("MutedHintLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        # Status + Progress
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.lbl_summary = QLabel("准备扫描图库…")
        self.lbl_summary.setWordWrap(True)
        status_row.addWidget(self.lbl_summary, 1)

        self.btn_rescan = QPushButton("重新扫描")
        self.btn_rescan.setObjectName("SubtleActionBtn")
        self.btn_rescan.clicked.connect(self.start_scan)
        status_row.addWidget(self.btn_rescan)
        root.addLayout(status_row)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        # Quick selection toolbar
        sel_row = QHBoxLayout()
        sel_row.setSpacing(6)
        self.btn_sel_mounted = QPushButton("勾选已挂载缺失")
        self.btn_sel_all = QPushButton("全选全部")
        self.btn_sel_none = QPushButton("取消全选")
        for btn in (self.btn_sel_mounted, self.btn_sel_all, self.btn_sel_none):
            btn.setObjectName("SubtleActionBtn")
            sel_row.addWidget(btn)
        sel_row.addStretch(1)
        self.lbl_checked = QLabel("已选 0 条")
        self.lbl_checked.setObjectName("MutedHintLabel")
        sel_row.addWidget(self.lbl_checked)
        root.addLayout(sel_row)

        self.btn_sel_mounted.clicked.connect(self._select_mounted_only)
        self.btn_sel_all.clicked.connect(lambda: self._set_all_checked(True))
        self.btn_sel_none.clicked.connect(lambda: self._set_all_checked(False))

        # Results table
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["文件名", "鸟种", "拍摄日期", "状态", "所在目录"])
        configure_modern_table(
            self.table,
            column_types=("text", "text", "date", "text", "text"),
            initial_widths=(190, 120, 100, 120, None),
            stretch_last=True,
            row_height=30,
        )
        self.table.itemChanged.connect(self._on_table_item_changed)
        root.addWidget(self.table, 1)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)

        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("SubtleActionBtn")
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)

        self.btn_cleanup = QPushButton("清理所选失效记录 (0)")
        self.btn_cleanup.setObjectName("DangerButton")
        self.btn_cleanup.setEnabled(False)
        self.btn_cleanup.clicked.connect(self._on_cleanup_clicked)
        footer.addWidget(self.btn_cleanup)
        root.addLayout(footer)

    def start_scan(self) -> None:
        self._stop_worker()
        self.table.setRowCount(0)
        self._last_summary = None
        self.btn_rescan.setEnabled(False)
        self.btn_cleanup.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.lbl_summary.setText("正在扫描图库中所有记录的原文件状态…")
        self._update_checked_summary()

        worker = _MissingScanWorker(self.db.db_path, parent=self)
        worker.progress.connect(self._on_scan_progress)
        worker.scan_done.connect(self._on_scan_done)
        worker.scan_failed.connect(self._on_scan_failed)
        self._worker = worker
        worker.start()

    def run_scan_sync(self) -> MissingScanSummary:
        """Synchronous scan helper for headless testing."""
        summary = scan_missing_catalog_photos(self.db)
        self._on_scan_done(summary)
        return summary

    def _stop_worker(self) -> None:
        if self._worker is not None:
            self._worker.blockSignals(True)
            self._worker.cancel()
            self._worker.wait(1500)
            self._worker = None

    def done(self, result: int) -> None:
        self._stop_worker()
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_worker()
        super().closeEvent(event)

    def _on_scan_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.lbl_summary.setText(f"正在核对本地原文件… {done} / {total}")

    def _on_scan_failed(self, err: str) -> None:
        self.progress.setVisible(False)
        self.btn_rescan.setEnabled(True)
        self.lbl_summary.setText(f"扫描失败：{err}")

    def _on_scan_done(self, summary: MissingScanSummary) -> None:
        self.progress.setVisible(False)
        self.btn_rescan.setEnabled(True)
        self._last_summary = summary

        records = summary.missing_records
        if not records:
            self.table.setRowCount(0)
            self.lbl_summary.setText(
                f"✓ 扫描完成：共核对 {summary.total_checked} 张图库照片，全部原文件完好无缺失（{summary.elapsed_ms:.0f} ms）"
            )
            self._update_checked_summary()
            return

        extra_unmounted = (
            f"，其中 {summary.unmounted_missing_count} 条所在磁盘未挂载（默认未勾选）"
            if summary.unmounted_missing_count > 0
            else ""
        )
        self.lbl_summary.setText(
            f"共核对 {summary.total_checked} 张照片，发现 {len(records)} 条原文件缺失记录"
            f"（已挂载磁盘 {summary.mounted_missing_count} 条{extra_unmounted}，耗时 {summary.elapsed_ms:.0f} ms）"
        )
        self._populate_table(records)

    def _populate_table(self, records: list[MissingPhotoRecord]) -> None:
        tok = get_active_theme()
        col_missing = QColor("#E05A47" if not tok.is_dark else "#F87171")
        col_unmounted = QColor("#B45309" if not tok.is_dark else "#FBBF24")

        self._populating = True
        try:
            self.table.setRowCount(len(records))
            for row_idx, rec in enumerate(records):
                it_name = make_table_item(rec.file_name, sort_type="text", user_data=rec, tooltip=rec.file_path)
                it_name.setFlags(it_name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it_name.setCheckState(
                    Qt.CheckState.Checked if rec.volume_mounted else Qt.CheckState.Unchecked
                )
                self.table.setItem(row_idx, 0, it_name)

                sp_txt = rec.species_cn.strip() or "未归类"
                self.table.setItem(row_idx, 1, make_table_item(sp_txt, sort_type="text"))

                dt_txt = rec.taken_date.strip() or "-"
                self.table.setItem(row_idx, 2, make_table_item(dt_txt, sort_type="date"))

                status_txt = "原文件已删除" if rec.volume_mounted else "⚠ 磁盘未挂载"
                status_col = col_missing if rec.volume_mounted else col_unmounted
                self.table.setItem(
                    row_idx,
                    3,
                    make_table_item(status_txt, sort_type="text", foreground=status_col),
                )

                self.table.setItem(
                    row_idx,
                    4,
                    make_table_item(rec.folder_path, sort_type="text", tooltip=rec.file_path),
                )
        finally:
            self._populating = False
        self._update_checked_summary()

    def _on_table_item_changed(self, item) -> None:
        if self._populating or item.column() != 0:
            return
        self._update_checked_summary()

    def checked_records(self) -> list[MissingPhotoRecord]:
        out: list[MissingPhotoRecord] = []
        for row in range(self.table.rowCount()):
            it = self.table.item(row, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                rec = it.data(Qt.ItemDataRole.UserRole)
                if isinstance(rec, MissingPhotoRecord):
                    out.append(rec)
        return out

    def _select_mounted_only(self) -> None:
        self._populating = True
        try:
            for row in range(self.table.rowCount()):
                it = self.table.item(row, 0)
                if it is None:
                    continue
                rec = it.data(Qt.ItemDataRole.UserRole)
                mounted = bool(rec.volume_mounted) if isinstance(rec, MissingPhotoRecord) else False
                it.setCheckState(Qt.CheckState.Checked if mounted else Qt.CheckState.Unchecked)
        finally:
            self._populating = False
        self._update_checked_summary()

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self._populating = True
        try:
            for row in range(self.table.rowCount()):
                it = self.table.item(row, 0)
                if it is not None:
                    it.setCheckState(state)
        finally:
            self._populating = False
        self._update_checked_summary()

    def _update_checked_summary(self) -> None:
        selected = self.checked_records()
        n = len(selected)
        unmounted_n = sum(1 for r in selected if not r.volume_mounted)
        extra = f"（含 {unmounted_n} 条未挂载磁盘）" if unmounted_n > 0 else ""
        self.lbl_checked.setText(f"已选 {n} 条{extra}")
        self.btn_cleanup.setText(f"清理所选失效记录 ({n})")
        self.btn_cleanup.setEnabled(n > 0)

    def cleanup_selected_records(self, *, confirm_unmounted: bool = False) -> CleanupResult:
        selected = self.checked_records()
        if not selected:
            return CleanupResult(0, 0, [], [])

        unmounted_cnt = sum(1 for r in selected if not r.volume_mounted)
        if confirm_unmounted and unmounted_cnt > 0:
            reply = QMessageBox.warning(
                self,
                "包含未挂载磁盘记录",
                f"所选记录中有 {unmounted_cnt} 条位于当前未挂载的磁盘/外置盘。\n"
                "如果只是暂时未插移动硬盘，清理后需要重新导入并重标鸟种。\n\n"
                "确定仍要清理这些图库记录吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return CleanupResult(0, 0, [], [])

        result = cleanup_missing_photo_records(self.db, selected, thumb_dir=self.thumb_dir)
        self.last_cleanup_result = result
        if result.removed_db_count > 0:
            removed_set = set(result.removed_photo_ids)
            remaining = [
                r
                for r in (self._last_summary.missing_records if self._last_summary else [])
                if r.photo_id not in removed_set
            ]
            if self._last_summary is not None:
                self._last_summary = MissingScanSummary(
                    total_checked=max(0, self._last_summary.total_checked - result.removed_db_count),
                    missing_records=remaining,
                    mounted_missing_count=sum(1 for r in remaining if r.volume_mounted),
                    unmounted_missing_count=sum(1 for r in remaining if not r.volume_mounted),
                    elapsed_ms=self._last_summary.elapsed_ms,
                )
            self._populate_table(remaining)
            thumb_note = f"，释放 {result.removed_thumb_count} 个残留缩略图" if result.removed_thumb_count else ""
            self.lbl_summary.setText(
                f"✓ 已清理 {result.removed_db_count} 条失效图库记录{thumb_note}（剩余 {len(remaining)} 条）"
            )
            self.records_cleaned.emit(result)
        return result

    def _on_cleanup_clicked(self) -> None:
        self.cleanup_selected_records(confirm_unmounted=True)
