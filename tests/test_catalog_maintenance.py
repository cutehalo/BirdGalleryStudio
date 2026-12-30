"""Tests for missing source file audit/cleanup tool and automatic cleanup on manual open."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery import catalog_maintenance as cm
from bird_gallery.catalog_maintenance import (
    cleanup_missing_photo_records,
    scan_missing_catalog_photos,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.command_palette import build_command_palette_entries
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.missing_photos_dialog import MissingPhotosCleanupDialog
from bird_gallery.models import ExifMetadata, PhotoRecord


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_jpg(path: Path, color: tuple[int, int, int] = (40, 90, 60)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (96, 72), color).save(path, "JPEG", quality=90)
    return path


def _seed_photo(
    db: GalleryDatabase,
    img_path: Path,
    *,
    thumb_path: Path | None = None,
    species_cn: str = "白鹭",
    taken_at: str = "2026-12-29T08:15:00",
) -> int:
    exists = img_path.is_file()
    st = img_path.stat() if exists else None
    rec = PhotoRecord(
        file_path=str(img_path),
        folder_path=str(img_path.parent),
        file_name=img_path.name,
        file_ext=img_path.suffix.lower() or ".jpg",
        file_size=st.st_size if st else 1024,
        file_mtime=st.st_mtime if st else 1700000000.0,
        is_raw=False,
        width=96,
        height=72,
        taken_date="2026-12-29",
        primary_common_name_cn=species_cn,
        thumbnail_path=str(thumb_path) if thumb_path else None,
        exif=ExifMetadata(taken_at=taken_at),
    )
    return db.upsert_photo(rec)


def test_scan_and_cleanup_missing_records_and_safe_thumb_unlink(tmp_path: Path, monkeypatch) -> None:
    db = GalleryDatabase(tmp_path / "audit.db")
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()

    p_ok = _make_jpg(tmp_path / "photos" / "OK.JPG")
    p_del = _make_jpg(tmp_path / "photos" / "DEL.JPG")
    t_del = _make_jpg(thumb_dir / "del_thumb.jpg")
    outside_file = _make_jpg(tmp_path / "outside_important.jpg")

    ok_id = _seed_photo(db, p_ok, species_cn="普通翠鸟")
    del_id = _seed_photo(db, p_del, thumb_path=t_del, species_cn="白鹭")
    unmounted_path = Path(r"Z:\OfflineDrive\BirdPhotos\GHOST.JPG") if os.name == "nt" else Path("/Volumes/OfflineSSD/GHOST.JPG")
    unmounted_id = _seed_photo(db, unmounted_path, thumb_path=outside_file, species_cn="红隼")

    # Link species, album, and tag to del_id to verify full cascading cleanup
    alb = db.create_album("测试清理相册")
    db.add_photos_to_album(alb.album_id, [del_id])
    tags = db.list_tag_definitions()
    if tags:
        db.apply_tag_changes_to_photos([del_id], add_tag_ids=[tags[0].tag_id])

    # Delete p_del locally on disk
    p_del.unlink()

    orig_mounted = cm.is_volume_mounted
    monkeypatch.setattr(
        cm,
        "is_volume_mounted",
        lambda fp: False if "Offline" in str(fp) else orig_mounted(fp),
    )

    summary = scan_missing_catalog_photos(db)
    assert summary.total_checked == 3
    assert summary.mounted_missing_count == 1
    assert summary.unmounted_missing_count == 1
    assert len(summary.missing_records) == 2

    by_id = {r.photo_id: r for r in summary.missing_records}
    assert by_id[del_id].volume_mounted is True
    assert by_id[unmounted_id].volume_mounted is False

    # Clean both records -> cached thumb inside thumb_dir is deleted, outside file is NEVER touched
    res = cleanup_missing_photo_records(db, summary.missing_records, thumb_dir=thumb_dir)
    assert res.removed_db_count == 2
    assert res.removed_thumb_count == 1
    assert not t_del.exists()
    assert outside_file.exists()

    assert ok_id in db.get_photos_by_ids([ok_id, del_id, unmounted_id])
    assert del_id not in db.get_photos_by_ids([del_id])
    assert unmounted_id not in db.get_photos_by_ids([unmounted_id])
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM photo_tags WHERE photo_id = ?", (del_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM album_photos WHERE photo_id = ?", (del_id,)).fetchone()[0] == 0


def test_missing_photos_cleanup_dialog_defaults_and_cleanup(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    db = GalleryDatabase(tmp_path / "dlg.db")
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()

    p_del = _make_jpg(tmp_path / "photos" / "GONE.JPG")
    t_del = _make_jpg(thumb_dir / "gone_thumb.jpg")
    del_id = _seed_photo(db, p_del, thumb_path=t_del, species_cn="大山雀")
    p_del.unlink()

    offline_path = Path(r"Y:\OfflineUSB\GONE2.JPG") if os.name == "nt" else Path("/Volumes/OfflineUSB/GONE2.JPG")
    offline_id = _seed_photo(db, offline_path, species_cn="红嘴蓝鹊")

    orig_mounted = cm.is_volume_mounted
    monkeypatch.setattr(
        cm,
        "is_volume_mounted",
        lambda fp: False if "OfflineUSB" in str(fp) else orig_mounted(fp),
    )

    dlg = MissingPhotosCleanupDialog(db, thumb_dir, auto_start_scan=False)
    cleaned_events = []
    dlg.records_cleaned.connect(cleaned_events.append)

    summary = dlg.run_scan_sync()
    assert len(summary.missing_records) == 2
    assert dlg.table.rowCount() == 2

    # Mounted missing checked by default; unmounted missing unchecked by default
    checked = dlg.checked_records()
    assert [r.photo_id for r in checked] == [del_id]

    res = dlg.cleanup_selected_records(confirm_unmounted=False)
    assert res.removed_db_count == 1
    assert res.removed_thumb_count == 1
    assert len(cleaned_events) == 1
    assert del_id not in db.get_photos_by_ids([del_id])
    assert offline_id in db.get_photos_by_ids([offline_id])
    assert dlg.table.rowCount() == 1
    dlg.close()


def test_main_window_auto_cleans_missing_photo_on_manual_open(tmp_path: Path, monkeypatch) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "auto_clean.db"
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()

    p1 = _make_jpg(tmp_path / "photos" / "A_FIRST.JPG", (30, 80, 50))
    p2 = _make_jpg(tmp_path / "photos" / "B_SECOND.JPG", (60, 100, 140))
    t1 = _make_jpg(thumb_dir / "t1.jpg")
    t2 = _make_jpg(thumb_dir / "t2.jpg")

    db = GalleryDatabase(db_path)
    p1_id = _seed_photo(db, p1, thumb_path=t1, species_cn="绿头鸭", taken_at="2026-12-29T08:15:00")
    p2_id = _seed_photo(db, p2, thumb_path=t2, species_cn="苍鹭", taken_at="2026-12-29T08:35:00")
    db.set_setting("welcome_guide_seen", "1")

    win = MainWindow(db_path, thumb_dir)
    try:
        win.show()
        app.processEvents()

        # Toolbox menu & command palette expose missing-record cleanup tool
        assert hasattr(win, "act_cleanup_missing")
        palette_entries, _ = build_command_palette_entries(win)
        assert "act:cleanup_missing_photos" in {e.entry_id for e in palette_entries}

        # Manually delete p1 from disk outside the app, then manually open p1 in Loupe
        assert win.grid_list.count() == 2
        p1_row = next(i for i, r in enumerate(win._current_photos) if r.photo_id == p1_id)
        p1.unlink()

        win.grid_list.select_rows_batch([p1_row], clear_first=True)
        win._on_grid_selection_changed()
        win._switch_center_mode(1, animate_hero=False)
        app.processEvents()

        # p1 is automatically cleaned from DB and thumbnail cache; p2 survives and becomes active
        assert p1_id not in win.db.get_photos_by_ids([p1_id])
        assert p2_id in win.db.get_photos_by_ids([p2_id])
        assert not t1.exists()
        assert len(win._current_photos) == 1
        assert win._current_photos[0].photo_id == p2_id

        # Now delete the last remaining photo p2 and manually trigger external editor -> auto-cleans and returns cleanly
        p2.unlink()
        assert win.open_in_external_editor([win._current_photos[0]]) is False
        app.processEvents()
        assert p2_id not in win.db.get_photos_by_ids([p2_id])
        assert len(win._current_photos) == 0
        assert win.center_stack.currentIndex() == 0

        # Unmounted drive photo must NOT be auto-deleted on manual open
        offline_path = Path(r"X:\UnpluggedDisk\KEEP_ME.JPG") if os.name == "nt" else Path("/Volumes/UnpluggedDisk/KEEP_ME.JPG")
        off_id = _seed_photo(win.db, offline_path, species_cn="朱鹮")
        orig_mounted = cm.is_volume_mounted
        monkeypatch.setattr(
            cm,
            "is_volume_mounted",
            lambda fp: False if "UnpluggedDisk" in str(fp) else orig_mounted(fp),
        )
        win.refresh_all()
        app.processEvents()
        assert len(win._current_photos) == 1
        win.grid_list.select_rows_batch([0], clear_first=True)
        win._on_grid_selection_changed()
        win._switch_center_mode(1, animate_hero=False)
        app.processEvents()
        assert off_id in win.db.get_photos_by_ids([off_id])
    finally:
        win.loupe_widget.release_file_handles()
        win.close()
        app.processEvents()
