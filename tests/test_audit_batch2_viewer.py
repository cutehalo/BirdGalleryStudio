"""Regression tests for Audit Batch 2: Virtual grid, ThumbnailStreamWorker race, CompareDialog, Loupe & MainWindow."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QModelIndex, QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QListView, QPlainTextEdit

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.compare_dialog import ComparePhotosDialog
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.virtual_grid import PhotoGalleryModel, VirtualPhotoListView
from bird_gallery.gui.workers import ThumbnailStreamWorker
from bird_gallery.models import ExifMetadata, PhotoRecord
from bird_gallery.stacking import PhotoStack


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_jpg(path: Path, color: tuple[int, int, int] = (50, 90, 120)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 90), color).save(path, "JPEG", quality=88)
    return path


def _seed(db: GalleryDatabase, img: Path, *, species_cn: str = "", taken_at: str = "2026-05-01T10:00:00") -> PhotoRecord:
    rec = PhotoRecord(
        file_path=str(img),
        folder_path=str(img.parent),
        file_name=img.name,
        file_ext=".jpg",
        file_size=img.stat().st_size if img.is_file() else 1024,
        file_mtime=img.stat().st_mtime if img.is_file() else 1700000000.0,
        is_raw=False,
        width=120,
        height=90,
        taken_date=taken_at[:10],
        primary_common_name_cn=species_cn,
        manual_common_name_cn=species_cn or None,
        has_bird=bool(species_cn),
        exif=ExifMetadata(taken_at=taken_at),
    )
    rec.photo_id = db.upsert_photo(rec)
    return rec


def test_virtual_grid_visible_row_range_never_falls_back_to_zero_on_gap(tmp_path: Path, monkeypatch) -> None:
    app = _ensure_qapp()
    photos = [
        PhotoRecord(
            file_path=str(tmp_path / f"P_{i:04d}.JPG"),
            folder_path=str(tmp_path),
            file_name=f"P_{i:04d}.JPG",
            file_ext=".jpg",
            file_size=100,
            file_mtime=1700000000.0,
            is_raw=False,
        )
        for i in range(600)
    ]
    from PySide6.QtGui import QIcon
    model = PhotoGalleryModel(icon_provider=lambda _i, _p: QIcon(), tooltip_provider=lambda _i, _p: "")
    model.set_photos(photos)
    view = VirtualPhotoListView(model)
    view.setViewMode(QListView.ViewMode.IconMode)
    view.setGridSize(QSize(160, 180))
    view.resize(680, 560)
    view.show()
    app.processEvents()

    sb = view.verticalScrollBar()
    sb.setValue(sb.maximum() // 2)
    app.processEvents()

    # Force indexAt to return invalid (simulating landing on cell padding/gap)
    monkeypatch.setattr(view, "indexAt", lambda _pt: QModelIndex())
    first_row, last_row = view.visible_row_range()
    assert first_row > 100
    assert last_row >= first_row
    view.close()


def test_thumbnail_stream_worker_rejects_enqueue_after_shutdown(tmp_path: Path) -> None:
    _ensure_qapp()
    img = _make_jpg(tmp_path / "T1.JPG")
    w = ThumbnailStreamWorker(
        1,
        [(0, str(img), None)],
        box_size=128,
        disk_cache_dir=tmp_path / "cache",
        idle_exit_sec=0.06,
        viewport_only=True,
    )
    w.start()
    assert w.wait(4000) is True
    # Once run() exited, enqueue_tasks and set_priority_range must return False (no silent drop!)
    assert w.enqueue_tasks([(1, str(img), None)]) is False
    assert w.set_priority_range(0, 10) is False


def test_compare_dialog_releases_handles_and_ram_cache_on_accept_reject(tmp_path: Path) -> None:
    app = _ensure_qapp()
    p1 = _make_jpg(tmp_path / "C1.JPG", (30, 80, 120))
    p2 = _make_jpg(tmp_path / "C2.JPG", (120, 80, 30))
    db = GalleryDatabase(tmp_path / "cmp.db")
    r1 = _seed(db, p1)
    r2 = _seed(db, p2)
    stacks = [PhotoStack(primary=r1, members=[r1]), PhotoStack(primary=r2, members=[r2])]

    dlg = ComparePhotosDialog(None, stacks, initial_left_idx=0, initial_right_idx=1)
    dlg._ram_cache[str(p1)] = QImage(32, 32, QImage.Format.Format_RGB888)
    dlg.accept()
    app.processEvents()
    assert len(dlg._ram_cache) == 0


def test_mainwindow_batch2_loupe_shortcuts_missing_and_inplace_refresh(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "mw_b2.db"
    thumb_dir = tmp_path / "thumbs"
    db = GalleryDatabase(db_path)
    db.set_setting("welcome_guide_seen", "1")

    p1 = _make_jpg(tmp_path / "photos" / "A1.JPG", (12, 12, 12))
    p2 = _make_jpg(tmp_path / "photos" / "A2.JPG", (200, 200, 200))
    r1 = _seed(db, p1, species_cn="白鹭", taken_at="2026-05-01T10:00:01")
    r2 = _seed(db, p2, species_cn="苍鹭", taken_at="2026-05-01T10:00:05")

    win = MainWindow(db_path, thumb_dir)
    try:
        win.resize(1200, 760)
        win.show()
        app.processEvents()

        # 1. P1 #21: Arrow keys in Grid view move grid selection without triggering hidden Loupe decode
        assert win.center_stack.currentIndex() == 0
        win.grid_list.select_rows_batch([0], clear_first=True)
        win._on_grid_selection_changed()
        loupe_calls: list[str] = []
        orig_disp = win._display_photo_in_loupe
        win._display_photo_in_loupe = lambda p, **kw: (loupe_calls.append(p.file_path), True)[1]  # type: ignore[method-assign]
        win._step_photo(1)
        app.processEvents()
        assert loupe_calls == []
        sel_rows = [it.row for it in win.grid_list.selectedItems()]
        assert sel_rows == [1]
        win._display_photo_in_loupe = orig_disp  # type: ignore[method-assign]

        # 2. P1 #21: _focus_in_text_editor protects QPlainTextEdit & G/E/B shortcuts
        pte = QPlainTextEdit(win)
        pte.show()
        pte.setFocus()
        app.processEvents()
        assert win._focus_in_text_editor() is True
        win._shortcut_switch_center_mode(2)
        assert win.center_stack.currentIndex() == 0
        pte.hide()
        pte.deleteLater()

        # 3. P1 #19: _can_refresh_library_in_place checks real sort keys ("taken_at_desc", "species_taxonomy")
        win.set_sort_mode("taken_at_desc")
        assert win._can_refresh_library_in_place([r1.photo_id], "attr") is False
        win.set_sort_mode("species_taxonomy")
        assert win._can_refresh_library_in_place([r1.photo_id], "species") is False

        # 4. P1 #23: Switching to missing file clears stale canvas image
        win._switch_center_mode(1, animate_hero=False)
        app.processEvents()
        win.loupe_widget.canvas.set_full_image(QImage(64, 64, QImage.Format.Format_RGB888))
        win.loupe_widget.display_file_path(tmp_path / "NO_SUCH_FILE.JPG")
        assert win.loupe_widget.canvas._full_qimage is None

        # 5. P1 #24: Opening sole remaining missing photo switches back to Grid AND sets inspector_loupe_mode=False
        win._switch_center_mode(0, animate_hero=False)
        db.delete_photos([r2.photo_id])
        win.refresh_all()
        app.processEvents()
        p1.unlink()
        win.grid_list.select_rows_batch([0], clear_first=True)
        win._on_grid_selection_changed()
        win._switch_center_mode(1, animate_hero=False)
        app.processEvents()
        assert win.center_stack.currentIndex() == 0
        assert win.inspector._in_loupe_mode is False
    finally:
        win.close()
        app.processEvents()
