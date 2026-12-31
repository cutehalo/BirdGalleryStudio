"""Qt dialogs & background workers for GitHub Release update checking and installation."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, QUrl, Qt, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.theme import apply_window_theme_chrome
from bird_gallery.updater import (
    APP_VERSION,
    GITHUB_RELEASES_URL,
    ReleaseInfo,
    UpdateCancelledError,
    UpdateCheckResult,
    can_self_replace_windows_exe,
    check_for_update,
    create_windows_updater_script,
    download_release_asset,
    format_bytes,
    launch_windows_updater_script,
    resolve_default_download_dir,
    stage_windows_exe_from_archive,
)


class UpdateCheckWorker(QThread):
    """Non-blocking background worker that queries GitHub Releases API."""

    check_finished = Signal(object)  # UpdateCheckResult

    def __init__(self, current_version: str = APP_VERSION, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.current_version = current_version
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        result = check_for_update(current_version=self.current_version)
        if not self._cancelled:
            self.check_finished.emit(result)


class UpdateDownloadWorker(QThread):
    """Background streaming downloader for the matched release archive."""

    progress_changed = Signal(object, object)  # downloaded_bytes, total_bytes
    download_finished = Signal(str)  # local file path
    download_cancelled = Signal()
    download_failed = Signal(str)

    def __init__(
        self,
        download_url: str,
        dest_path: Path,
        expected_size: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.download_url = download_url
        self.dest_path = dest_path
        self.expected_size = expected_size
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            saved = download_release_asset(
                self.download_url,
                self.dest_path,
                expected_size=self.expected_size,
                on_progress=lambda done, total: self.progress_changed.emit(done, total),
                should_cancel=lambda: self._cancelled,
            )
            self.download_finished.emit(str(saved))
        except UpdateCancelledError:
            self.download_cancelled.emit()
        except Exception as exc:
            self.download_failed.emit(str(exc))


class UpdateAvailableDialog(QDialog):
    """Prompt dialog when a newer GitHub Release is detected, letting the user choose how to proceed."""

    def __init__(
        self,
        parent: QWidget | None,
        release: ReleaseInfo,
        *,
        current_version: str = APP_VERSION,
        base_dir: Path | None = None,
        on_skip_version: Callable[[str], None] | None = None,
        on_restart_required: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.release = release
        self.current_version = current_version
        self.base_dir = base_dir
        self._on_skip_version = on_skip_version
        self._on_restart_required = on_restart_required
        self._download_worker: UpdateDownloadWorker | None = None
        self.user_choice: str = "later"  # "update" | "browser" | "skip" | "later"

        self.setWindowTitle(f"发现新版本 · 鸟羽集 {release.tag_name}")
        self.setMinimumWidth(540)
        self.setMinimumHeight(420)
        apply_window_theme_chrome(self)

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        # Header summary card
        summary_card = QFrame()
        summary_card.setObjectName("InspectorCard")
        card_v = QVBoxLayout(summary_card)
        card_v.setContentsMargins(14, 12, 14, 12)
        card_v.setSpacing(6)

        lbl_title = QLabel(f"发现新版本：{self.release.title or self.release.tag_name}")
        lbl_title.setObjectName("CardTitle")
        lbl_title.setWordWrap(True)
        card_v.addWidget(lbl_title)

        pub_part = f" · 发布于 {self.release.published_at}" if self.release.published_at else ""
        lbl_ver = QLabel(
            f"当前版本：v{self.current_version}   →   最新版本：{self.release.tag_name}{pub_part}"
        )
        lbl_ver.setObjectName("AccentSecondaryLabel")
        lbl_ver.setWordWrap(True)
        card_v.addWidget(lbl_ver)

        if self.release.asset_name:
            size_txt = format_bytes(self.release.asset_size)
            mode_hint = (
                "（下载后自动替换程序并重启，您的图库数据库与照片不会受影响）"
                if can_self_replace_windows_exe()
                else "（下载后自动打开安装包/目录，按提示替换即可）"
            )
            lbl_asset = QLabel(f"适配安装包：{self.release.asset_name}（{size_txt}）{mode_hint}")
        else:
            lbl_asset = QLabel("未匹配到当前系统的直接安装包，可点击下方按钮前往 GitHub 发布页手动下载。")
        lbl_asset.setObjectName("MutedHintLabel")
        lbl_asset.setWordWrap(True)
        card_v.addWidget(lbl_asset)

        root.addWidget(summary_card)

        # Release notes box
        lbl_notes_hdr = QLabel("更新说明")
        lbl_notes_hdr.setObjectName("CardTitle")
        root.addWidget(lbl_notes_hdr)

        self.notes_view = QPlainTextEdit()
        self.notes_view.setReadOnly(True)
        self.notes_view.setPlainText(
            self.release.body.strip() or "该版本未附带详细更新说明，可前往 GitHub 发布页查看完整变更记录。"
        )
        self.notes_view.setMinimumHeight(150)
        root.addWidget(self.notes_view, 1)

        # Progress area (hidden until download starts)
        self.progress_frame = QFrame()
        self.progress_frame.setObjectName("InspectorCard")
        self.progress_frame.setVisible(False)
        prog_v = QVBoxLayout(self.progress_frame)
        prog_v.setContentsMargins(12, 10, 12, 10)
        prog_v.setSpacing(6)

        self.lbl_progress = QLabel("正在连接 GitHub 下载更新包...")
        self.lbl_progress.setObjectName("SecondaryBodyLabel")
        prog_v.addWidget(self.lbl_progress)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        prog_v.addWidget(self.progress_bar)
        root.addWidget(self.progress_frame)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_skip = QPushButton("跳过此版本")
        self.btn_skip.setObjectName("SubtleActionBtn")
        self.btn_skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_skip.clicked.connect(self._on_skip_clicked)
        btn_row.addWidget(self.btn_skip)

        self.btn_open_browser = QPushButton("前往发布页")
        self.btn_open_browser.setObjectName("SubtleActionBtn")
        self.btn_open_browser.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_browser.clicked.connect(self._on_open_browser_clicked)
        btn_row.addWidget(self.btn_open_browser)

        btn_row.addStretch(1)

        self.btn_later = QPushButton("稍后提醒")
        self.btn_later.setObjectName("SubtleActionBtn")
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self._on_later_or_cancel_clicked)
        btn_row.addWidget(self.btn_later)

        self.btn_update = QPushButton("立即更新" if self.release.download_url else "前往下载")
        self.btn_update.setObjectName("PrimaryButton")
        self.btn_update.setMinimumWidth(108)
        self.btn_update.setMinimumHeight(32)
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(self._on_update_clicked)
        btn_row.addWidget(self.btn_update)

        root.addLayout(btn_row)

    def _on_skip_clicked(self) -> None:
        self.user_choice = "skip"
        if self._on_skip_version is not None:
            self._on_skip_version(self.release.tag_name)
        self.reject()

    def _on_open_browser_clicked(self) -> None:
        self.user_choice = "browser"
        QDesktopServices.openUrl(QUrl(self.release.html_url or GITHUB_RELEASES_URL))

    def _on_later_or_cancel_clicked(self) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            self._download_worker.cancel()
            self.lbl_progress.setText("正在取消下载...")
            self.btn_later.setEnabled(False)
            return
        self.user_choice = "later"
        self.reject()

    def _on_update_clicked(self) -> None:
        if not self.release.download_url:
            self._on_open_browser_clicked()
            self.accept()
            return
        if self._download_worker is not None and self._download_worker.isRunning():
            return

        self.user_choice = "update"
        download_dir = resolve_default_download_dir(self.base_dir)
        filename = self.release.asset_name or f"BirdGalleryStudio-{self.release.tag_name}.zip"
        dest_path = download_dir / filename

        self.progress_frame.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.lbl_progress.setText(f"正在下载 {filename}...")
        self.btn_update.setEnabled(False)
        self.btn_skip.setEnabled(False)
        self.btn_later.setText("取消下载")

        worker = UpdateDownloadWorker(
            self.release.download_url,
            dest_path,
            expected_size=self.release.asset_size,
            parent=self,
        )
        worker.progress_changed.connect(self._on_download_progress)
        worker.download_finished.connect(self._on_download_finished)
        worker.download_cancelled.connect(self._on_download_cancelled)
        worker.download_failed.connect(self._on_download_failed)
        self._download_worker = worker
        worker.start()

    def _on_download_progress(self, downloaded_obj: object, total_obj: object) -> None:
        downloaded = int(downloaded_obj or 0)
        total = int(total_obj or 0)
        if total > 0:
            pct = min(100, int(downloaded * 100 / total))
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.lbl_progress.setText(
                f"正在下载 {self.release.asset_name}：{format_bytes(downloaded)} / {format_bytes(total)}（{pct}%）"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.lbl_progress.setText(f"正在下载 {self.release.asset_name}：{format_bytes(downloaded)}")

    def _restore_idle_buttons(self) -> None:
        self.btn_update.setEnabled(True)
        self.btn_skip.setEnabled(True)
        self.btn_later.setEnabled(True)
        self.btn_later.setText("稍后提醒")

    def _on_download_cancelled(self) -> None:
        self.progress_frame.setVisible(False)
        self._restore_idle_buttons()

    def _on_download_failed(self, error_msg: str) -> None:
        self.progress_frame.setVisible(False)
        self._restore_idle_buttons()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("下载更新失败")
        box.setText(f"下载更新包失败：\n{error_msg}\n\n您可以稍后重试，或直接打开 GitHub 发布页通过浏览器下载。")
        btn_web = box.addButton("前往发布页", QMessageBox.ButtonRole.ActionRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == btn_web:
            self._on_open_browser_clicked()

    def _on_download_finished(self, saved_path_str: str) -> None:
        saved_path = Path(saved_path_str)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)

        if can_self_replace_windows_exe():
            try:
                self.lbl_progress.setText("下载完成，正在校验并准备替换更新...")
                QApplication.processEvents()
                current_exe = Path(sys.executable).resolve()
                staging_dir = saved_path.parent / f"_stage_{self.release.tag_name}"
                staged_exe = stage_windows_exe_from_archive(saved_path, staging_dir)
                script_path = create_windows_updater_script(
                    current_exe=current_exe,
                    new_exe=staged_exe,
                    pid=os.getpid(),
                    relaunch=True,
                )
            except Exception as exc:
                self._on_download_failed(f"准备安装更新失败：{exc}")
                return

            reply = QMessageBox.question(
                self,
                "更新已就绪",
                f"鸟羽集 {self.release.tag_name} 已下载并校验完成。\n\n"
                "是否立即重启软件并应用更新？\n"
                "（您的图库数据库 bird_gallery.db 与所有照片均会完整保留）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                launch_windows_updater_script(script_path)
                self.accept()
                if self._on_restart_required is not None:
                    self._on_restart_required()
                else:
                    QApplication.quit()
            else:
                self.lbl_progress.setText(f"更新包已保存至：{saved_path}")
                self._restore_idle_buttons()
            return

        # macOS / non-frozen source run: open downloaded installer or folder directly
        self.lbl_progress.setText(f"下载完成：{saved_path}")
        self._restore_idle_buttons()
        extra_tip = ""
        if sys.platform == "darwin":
            extra_tip = (
                "\n\nmacOS 安装提示：打开后将 BirdGalleryStudio.app 拖入「应用程序」覆盖原版即可；"
                "若首次打开提示安全限制，可在终端执行 xattr -cr /Applications/BirdGalleryStudio.app。"
            )
        QMessageBox.information(
            self,
            "更新包下载完成",
            f"新版本安装包已下载至：\n{saved_path}{extra_tip}",
        )
        if saved_path.suffix.lower() == ".dmg":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved_path)))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved_path.parent)))
        self.accept()

    def _stop_download_worker(self) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            self._download_worker.blockSignals(True)
            self._download_worker.cancel()
            self._download_worker.wait(3000)

    def done(self, result: int) -> None:
        self._stop_download_worker()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_download_worker()
        super().closeEvent(event)
