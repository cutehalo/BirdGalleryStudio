"""Regression tests for Round 2 Audit Fixes (P0, P1, and P2 across settings, location, updater, export, stickers, eBird, DB & UI)."""

from __future__ import annotations

import csv
import os
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from bird_gallery.birding_export import export_birding_records_ebird_csv, export_birding_records_xls
from bird_gallery.catalog import CatalogService
from bird_gallery.config import EngineConfig
from bird_gallery.db import GalleryDatabase
from bird_gallery.ebird import EBirdLocationService
from bird_gallery.external_editor import AUTO_SYNC_EDITED_SETTING_KEY, sync_edited_derivatives
from bird_gallery.gui.location_dialog import LocationManagerDialog
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.regional_map_view import RegionalBirdStatsView
from bird_gallery.gui.settings_dialog import SettingsDialog
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.ui_studio import UIStyleStudioWindow
from bird_gallery.models import BirdingChecklist, ChecklistItem, ExifMetadata, FilterQuery, PhotoRecord
from bird_gallery.taxonomy import TAXONOMY_STANDARD_AVILIST, TaxonomyMapper
from bird_gallery.undo import UndoManager
from bird_gallery.updater import create_windows_updater_script, stage_windows_exe_from_archive
from bird_gallery.watermark import WatermarkOptions, render_watermarked_qimage


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_settings_ext_auto_sync_toggle_no_nameerror(tmp_path: Path) -> None:
    _ensure_qapp()
    db = GalleryDatabase(tmp_path / "set_r2.db")
    dlg = SettingsDialog(
        None,
        db=db,
        ui_skin="studio",
        ui_mode="dark",
    )
    try:
        # P0 #1: toggling external editor auto-sync must NOT raise NameError and must persist to DB
        dlg._handle_ext_auto_sync_toggled(False)
        assert db.get_setting(AUTO_SYNC_EDITED_SETTING_KEY) == "0"
        dlg._handle_ext_auto_sync_toggled(True)
        assert db.get_setting(AUTO_SYNC_EDITED_SETTING_KEY) == "1"
    finally:
        dlg.accept()


def test_location_dialog_sorted_table_resolves_visual_row_and_handles_dup_rename(tmp_path: Path, monkeypatch) -> None:
    app = _ensure_qapp()
    db = GalleryDatabase(tmp_path / "loc_r2.db")
    db.upsert_favorite_location("A_奥森公园", province="北京", city="朝阳区", lat=40.01, lng=116.39)
    db.upsert_favorite_location("Z_圆明园", province="北京", city="海淀区", lat=40.00, lng=116.30)

    svc = EBirdLocationService(db)
    dlg = LocationManagerDialog(None, svc)
    try:
        # Sort descending so visual row 0 is "Z_圆明园" while self._known_spots[0] is "A_奥森公园"
        dlg.fav_table.sortItems(0, Qt.SortOrder.DescendingOrder)
        app.processEvents()
        dlg.fav_table.selectRow(0)
        app.processEvents()

        emitted: list[tuple] = []
        dlg.apply_location_requested.connect(lambda *a: emitted.append(a))
        dlg._apply_selected_favorite_to_photos()
        assert emitted and emitted[0][0] == "Z_圆明园"

        # P1 #11: Renaming existing favorite to duplicate name shows warning instead of sqlite3.IntegrityError
        dlg2 = LocationManagerDialog(None, svc)
        try:
            fav_z = db.get_favorite_location_by_name("Z_圆明园")
            assert fav_z is not None
            dlg2._editing_fav_id = fav_z.fav_id
            dlg2.edit_fav_name.setText("A_奥森公园")
            warned: list[str] = []
            monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m: warned.append(f"{t}:{m}"))
            dlg2._save_favorite()
            assert warned and "已存在" in warned[0]
        finally:
            dlg2.reject()
    finally:
        dlg.close()


def test_updater_zipslip_defense_and_bang_path_safety(tmp_path: Path) -> None:
    # P0 #4: ZipSlip absolute / drive-rooted archive entries must NEVER write outside staging_dir
    zpath = tmp_path / "update.zip"
    evil_target = tmp_path / "ESCAPED_EVIL.txt"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("BirdGalleryStudio/BirdGalleryStudio.exe", b"MZ" + b"\x00" * 64)
        zf.writestr("BirdGalleryStudio/_internal/ok.dll", b"OK")
        zf.writestr("BirdGalleryStudio/_internal//ESCAPED_EVIL.txt", b"EVIL1")
        zf.writestr(f"BirdGalleryStudio/_internal/{evil_target.as_posix()}", b"EVIL2")
        zf.writestr("BirdGalleryStudio/_internal/../../ESCAPED_EVIL.txt", b"EVIL3")

    stage_dir = tmp_path / "staging"
    staged_exe = stage_windows_exe_from_archive(zpath, stage_dir)
    assert staged_exe.exists()
    assert (stage_dir / "_internal.new" / "ok.dll").is_file()
    assert not evil_target.exists()

    # P2 #15: Windows updater script avoids EnableDelayedExpansion so paths with '!' stay intact
    bang_dir = tmp_path / "Birds!2026"
    bang_dir.mkdir()
    cur_exe = bang_dir / "BirdGalleryStudio.exe"
    cur_exe.write_bytes(b"MZ")
    cmd_p = create_windows_updater_script(cur_exe, staged_exe, pid=999, script_path=tmp_path / "u.cmd", relaunch=False)
    cmd_txt = cmd_p.read_text(encoding="utf-8")
    assert "EnableDelayedExpansion" not in cmd_txt
    assert str(cur_exe) in cmd_txt


def test_external_editor_creates_thumbnail_and_db_hardening(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "r2_ext.db")
    cfg = EngineConfig(db_path=tmp_path / "r2_ext.db", thumbnail_dir=tmp_path / "thumbs")
    cat = CatalogService(db=db, config=cfg)

    shoot = tmp_path / "shoot"
    shoot.mkdir()
    raw_p = shoot / "DSC0001.ARW"
    raw_p.write_bytes(b"RAW")
    src_id = db.upsert_photo(
        PhotoRecord(
            file_path=str(raw_p), folder_path=str(shoot), file_name="DSC0001.ARW",
            file_ext=".arw", file_size=3, file_mtime=1700000000.0, is_raw=True,
            taken_date="2026-05-01", manual_common_name_cn="白鹭", primary_common_name_cn="白鹭",
            has_bird=True,
        )
    )
    ed_p = shoot / "DSC0001_DxO.jpg"
    Image.new("RGB", (300, 200), (40, 120, 80)).save(ed_p, "JPEG")

    # P1 #6: sync_edited_derivatives creates thumbnail cleanly using catalog.config.thumbnail_dir
    src_rec = db.get_photo(src_id)
    assert src_rec is not None
    matches = sync_edited_derivatives(cat, [src_rec])
    assert len(matches) == 1
    ed_rec = db.get_photo_by_path(str(ed_p))
    assert ed_rec is not None and ed_rec.thumbnail_path is not None and Path(ed_rec.thumbnail_path).is_file()

    # P2 #11: count_photos_outside_folder escapes '_' wildcard
    repo_dir = tmp_path / "bird_repo"
    sibling_dir = tmp_path / "birdXrepo"
    repo_dir.mkdir()
    sibling_dir.mkdir()
    f_sib = sibling_dir / "SIB.JPG"
    f_sib.write_bytes(b"X")
    db.upsert_photo(
        PhotoRecord(
            file_path=str(f_sib), folder_path=str(sibling_dir), file_name="SIB.JPG",
            file_ext=".jpg", file_size=1, file_mtime=1.0, is_raw=False,
            has_bird=True, primary_common_name_cn="白鹭",
        )
    )
    cnt_out = db.count_photos_outside_folder(str(repo_dir), classified_only=True)
    # shoot/DSC0001.ARW + shoot/DSC0001_DxO.jpg + birdXrepo/SIB.JPG = 3 outside bird_repo!
    assert cnt_out == 3

    # P2 #12: init_schema does NOT downgrade higher user_version
    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99")
    db.init_schema()
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 99


def test_birding_export_scientific_hint_and_dedupe_and_stickers_and_ebird_admin(tmp_path: Path) -> None:
    # P1 #8: Export passes scientific_hint (田鹨 Anthus richardi -> 理氏鹨) and merges duplicate aliases
    tax = TaxonomyMapper(display_standard=TAXONOMY_STANDARD_AVILIST)
    csv_p = export_birding_records_ebird_csv(
        tmp_path / "out.csv",
        [("田鹨", 2, "Anthus richardi"), ("金鸻", 3, ""), ("金斑鸻", 4, "")],
        taxonomy=tax,
        date_str="2026-05-01",
        location_name="奥森",
    )
    rows = list(csv.reader(csv_p.open("r", encoding="utf-8")))
    assert len(rows) == 2
    assert rows[0][0] == "理氏鹨" and rows[0][1] == "Anthus" and rows[0][2] == "richardi" and rows[0][3] == "2"
    assert rows[1][1] == "Pluvialis" and rows[1][2] == "fulva" and rows[1][3] == "7"

    xls_p = export_birding_records_xls(
        tmp_path / "out.xls",
        [("金鸻", 3, ""), ("金斑鸻", 4, "")],
        taxonomy=tax,
    )
    assert xls_p.is_file()

    # P1 #9: StickerIconProvider loads live override .webp without swallowing NameError('Image')
    _ensure_qapp()
    custom_dir = tmp_path / "live_stickers"
    custom_dir.mkdir()
    Image.new("RGBA", (64, 64), (30, 140, 200, 255)).save(custom_dir / "白鹭.webp", "WEBP")
    prov = StickerIconProvider(extra_sticker_dir=custom_dir)
    # Force fallback path (no atlas hit for custom stem)
    Image.new("RGBA", (64, 64), (30, 140, 200, 255)).save(custom_dir / "测试自定义鸟种.webp", "WEBP")
    ic = prov.get_species_icon("测试自定义鸟种", "")
    assert ic is not None and not ic.isNull()

    # P1 #10: eBird apply_location_to_photos preserves province/city when spot name is empty
    db = GalleryDatabase(tmp_path / "eb_r2.db")
    pid = db.upsert_photo(
        PhotoRecord(
            file_path=str(tmp_path / "P.JPG"), folder_path=str(tmp_path), file_name="P.JPG",
            file_ext=".jpg", file_size=10, file_mtime=1.0, is_raw=False,
        )
    )
    esvc = EBirdLocationService(db)
    esvc.apply_location_to_photos([pid], "", province="广东", city="深圳市", override_gps=False)
    rec = db.get_photo(pid)
    assert rec is not None
    assert rec.location_province == "广东" and rec.location_city == "深圳市"

    # P2 #13: search_cached_hotspots(allow_network=False) returns immediately without blocking on uncached L-code
    assert esvc.search_cached_hotspots("L9999999", allow_network=False) == []


def test_watermark_no_filename_when_both_unchecked_and_regional_year_reset_and_undo_prune(tmp_path: Path) -> None:
    app = _ensure_qapp()
    # P2 #11: Watermark must not fall back to raw filename when user unchecked both show_species_cn & show_scientific_name
    src = QImage(320, 240, QImage.Format.Format_RGB32)
    src.fill(0xFF204060)
    rec = PhotoRecord(
        file_path=str(tmp_path / "DSC09999.JPG"), folder_path=str(tmp_path), file_name="DSC09999.JPG",
        file_ext=".jpg", file_size=10, file_mtime=1.0, is_raw=False,
    )
    out_none = render_watermarked_qimage(
        src, rec, WatermarkOptions(show_species_cn=False, show_scientific_name=False, show_exif=False, show_date_location=False, show_seal=False)
    )
    out_with_title = render_watermarked_qimage(
        src, rec, WatermarkOptions(show_species_cn=True, show_scientific_name=False, show_exif=False, show_date_location=False, show_seal=False)
    )
    assert out_none != out_with_title

    # P2 #10: RegionalFieldGuideView resets stale year filter when switching source mode
    db = GalleryDatabase(tmp_path / "reg_r2.db")
    db.upsert_checklist(
        "2024-04-10",
        [ChecklistItem(common_name_cn="白鹭", scientific_name="Egretta garzetta")],
        location_name="奥森", province="北京", city="朝阳区",
    )
    db.upsert_photo(
        PhotoRecord(
            file_path=str(tmp_path / "P25.JPG"), folder_path=str(tmp_path), file_name="P25.JPG",
            file_ext=".jpg", file_size=10, file_mtime=1.0, is_raw=False,
            taken_date="2025-05-01", location_province="北京", location_city="朝阳区",
            has_bird=True, primary_common_name_cn="苍鹭", manual_common_name_cn="苍鹭",
        )
    )
    cat = CatalogService(db=db)
    view = RegionalBirdStatsView(cat)
    try:
        view._year_filter = 2024
        view._source_mode = "photos"
        view.refresh()
        assert view._year_filter is None
        assert view._stats is not None and view._stats.national.species_count == 1
    finally:
        view.close()

    # P2 #13: UndoManager.prune_photo_ids drops deleted photos so undo doesn't falsely report success
    um = UndoManager(db)
    pid = db.query_photos(FilterQuery())[0].photo_id
    assert pid is not None
    with um.record([pid], "改备注"):
        db.batch_update_attributes([pid], notes="hi")
    assert um.count == 1
    db.delete_photos([pid])
    um.prune_photo_ids([pid])
    assert um.count == 0
    assert um.undo() is None


def test_mainwindow_inplace_refresh_syncs_unfiltered_records_and_burst_frames(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "mw_r2.db"
    db = GalleryDatabase(db_path)
    db.set_setting("welcome_guide_seen", "1")
    shoot = tmp_path / "s"
    shoot.mkdir()
    p1 = shoot / "B1.JPG"
    p2 = shoot / "B2.JPG"
    Image.new("RGB", (80, 60), (40, 80, 100)).save(p1, "JPEG")
    Image.new("RGB", (80, 60), (60, 100, 80)).save(p2, "JPEG")
    id1 = db.upsert_photo(
        PhotoRecord(
            file_path=str(p1), folder_path=str(shoot), file_name="B1.JPG",
            file_ext=".jpg", file_size=p1.stat().st_size, file_mtime=p1.stat().st_mtime,
            is_raw=False, taken_date="2026-05-01",
            exif=ExifMetadata(taken_at="2026-05-01T08:00:00", taken_at_ms=100, burst_group_id="sony:b1", burst_seq=1, release_mode="Continuous"),
            burst_exif_scanned=True,
        )
    )
    id2 = db.upsert_photo(
        PhotoRecord(
            file_path=str(p2), folder_path=str(shoot), file_name="B2.JPG",
            file_ext=".jpg", file_size=p2.stat().st_size, file_mtime=p2.stat().st_mtime,
            is_raw=False, taken_date="2026-05-01",
            exif=ExifMetadata(taken_at="2026-05-01T08:00:00", taken_at_ms=250, burst_group_id="sony:b1", burst_seq=2, release_mode="Continuous"),
            burst_exif_scanned=True,
        )
    )
    win = MainWindow(db_path=db_path, thumbnail_dir=tmp_path / "thumbs")
    try:
        win.set_stack_bursts_enabled(True)
        app.processEvents()
        # Assign species to both photos in DB and run in-place refresh
        win.catalog.assign_species([id1, id2], "白鹭")
        win._apply_in_place_photo_refresh([id1, id2])
        # Verify _last_unfiltered_records AND burst st.frames are both updated (so pressing S won't revert!)
        assert all(r.effective_common_name_cn == "白鹭" for r in win._last_unfiltered_records)
        st = win._current_stacks[0]
        assert all(fr.primary.effective_common_name_cn == "白鹭" for fr in st.frames)
    finally:
        win.close()
        app.processEvents()


def test_disk_preview_header_title_survives_guide_grid_roundtrip(tmp_path: Path) -> None:
    """Field Guide -> Species -> Disk Folder -> Field Guide -> Grid must keep disk path in header, not stale species."""
    from bird_gallery.gui.main_window import MainWindow

    app = _ensure_qapp()
    db_path = tmp_path / "disk_title.db"
    disk_dir = tmp_path / "my_shoot_disk"
    disk_dir.mkdir()
    img_path = disk_dir / "DSC0001.JPG"
    Image.new("RGB", (64, 48), (40, 80, 120)).save(img_path, "JPEG")

    win = MainWindow(db_path=db_path, thumbnail_dir=tmp_path / "thumbs")
    try:
        win.resize(1280, 760)
        win.show()
        app.processEvents()

        # 1. Jump from Field Guide into a species view
        win._switch_center_mode(2, animate_hero=False)
        win._jump_to_species_photos("普通翠鸟")
        assert "普通翠鸟" in win.lbl_view_header.text()

        # 2. Enter a disk directory preview
        win._on_disk_folder_preview(str(disk_dir))
        # Simulate scan completion synchronously
        win._on_disk_folder_scanned(win._view_request_id, str(disk_dir), [], 0)
        assert str(disk_dir) in win.lbl_view_header.text()
        assert "普通翠鸟" not in win._current_view_title

        # 3. Switch to Field Guide and back to Grid
        win._switch_center_mode(2, animate_hero=False)
        assert "鸟种图鉴" in win.lbl_view_header.text()
        win._switch_center_mode(0, animate_hero=False)
        assert str(disk_dir) in win.lbl_view_header.text()
        assert "普通翠鸟" not in win.lbl_view_header.text()
    finally:
        win.close()
        app.processEvents()


def test_rounded_table_corners_clip_header_selection_and_scrollbar(tmp_path: Path) -> None:
    """All 4 outer corners of rounded QTableWidget must match enclosing card/dialog bg with zero square leaks."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QDialog, QFrame, QTableWidget, QTableWidgetItem, QVBoxLayout

    from bird_gallery.gui.table_utils import configure_modern_table
    from bird_gallery.gui.theme import CLASSIC_STYLE_PROFILE, UIStyleProfile, apply_theme_to_app, get_active_theme

    app = _ensure_qapp()
    try:
        apply_theme_to_app(
            app,
            skin="nordic",
            mode="light",
            style_profile=UIStyleProfile(preset_id="softo", radius_card=16),
        )
        tok = get_active_theme()

        for kind, expected_hex in (("dialog", tok.chrome_bg), ("card", tok.card_bg)):
            dlg = QDialog()
            dlg.resize(480, 240)
            lay = QVBoxLayout(dlg)
            if kind == "card":
                host = QFrame()
                host.setObjectName("InspectorCard")
                hlay = QVBoxLayout(host)
                lay.addWidget(host)
            else:
                hlay = lay

            tbl = QTableWidget(12, 3)
            tbl.setHorizontalHeaderLabels(["日期", "地点", "鸟种"])
            configure_modern_table(tbl, column_types=("date", "text", "text"))
            for r in range(12):
                for c in range(3):
                    tbl.setItem(r, c, QTableWidgetItem(f"R{r}C{c}"))
            hlay.addWidget(tbl)
            dlg.show()
            tbl.scrollToBottom()
            tbl.selectRow(11)
            app.processEvents()

            img = tbl.grab().toImage()
            w, h = img.width(), img.height()
            exp = QColor(expected_hex)
            for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
                col = img.pixelColor(cx, cy)
                diff = abs(col.red() - exp.red()) + abs(col.green() - exp.green()) + abs(col.blue() - exp.blue())
                assert diff <= 3, f"{kind} corner ({cx},{cy}) leaked: got {col.name()} vs {exp.name()}"
            dlg.close()
            app.processEvents()
    finally:
        apply_theme_to_app(app, skin="studio", mode="dark", style_profile=CLASSIC_STYLE_PROFILE)


def test_inspector_overlay_scrollbar_and_global_combo_wheel_guard(tmp_path: Path) -> None:
    """Right inspector uses zero-width auto-hide overlay scrollbar, and ALL closed QComboBox ignore wheel."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QScrollArea, QVBoxLayout, QWidget

    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.gui.theme import apply_theme_to_app

    app = _ensure_qapp()
    apply_theme_to_app(app, skin="nordic", mode="light")

    # 1. Global QComboBox wheel guard (both non-editable & editable inside a scrollable area)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.resize(320, 160)
    content = QWidget()
    vlay = QVBoxLayout(content)
    cmb_plain = QComboBox()
    cmb_plain.addItems(["选项A", "选项B", "选项C"])
    cmb_edit = QComboBox()
    cmb_edit.setEditable(True)
    cmb_edit.addItems(["北京", "上海", "广东"])
    vlay.addWidget(cmb_plain)
    vlay.addWidget(cmb_edit)
    for i in range(18):
        vlay.addWidget(QLabel(f"占位行 {i}"))
    area.setWidget(content)
    area.show()
    app.processEvents()

    assert area.verticalScrollBar().maximum() > 0
    assert area.verticalScrollBar().value() == 0

    def _wheel(target: QWidget, dy: int = -120) -> None:
        pos = QPointF(target.width() * 0.5, target.height() * 0.5)
        gpos = QPointF(target.mapToGlobal(pos.toPoint()))
        ev = QWheelEvent(
            pos,
            gpos,
            QPoint(0, 0),
            QPoint(0, dy),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(target, ev)

    # Wheel over non-editable QComboBox: selection must NOT change, parent QScrollArea MUST scroll
    _wheel(cmb_plain, -120)
    app.processEvents()
    assert cmb_plain.currentIndex() == 0
    assert area.verticalScrollBar().value() > 0

    # Wheel over editable QComboBox (hitting inner lineEdit): selection must NOT change, parent scrolls further
    prev_scroll = area.verticalScrollBar().value()
    _wheel(cmb_edit.lineEdit(), -120)
    app.processEvents()
    assert cmb_edit.currentIndex() == 0
    assert area.verticalScrollBar().value() > prev_scroll
    area.close()

    # 2. InspectorPanel zero-width auto-hide floating overlay scrollbar + top-bar combo_sort guard
    win = MainWindow(db_path=tmp_path / "overlay_sb.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        win.resize(1280, 620)
        win.show()
        app.processEvents()

        # Zero layout space reserved for native vertical scrollbar
        assert win.inspector.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert win.inspector.viewport().width() == win.inspector.width()
        ov = win.inspector._overlay_scrollbar
        assert ov.isVisible() is False

        # Scrolling reveals the floating overlay scrollbar
        sb = win.inspector.verticalScrollBar()
        assert sb.maximum() > 0
        sb.setValue(min(80, sb.maximum()))
        app.processEvents()
        assert ov.isVisible() is True
        ov._tick_fade()
        ov.repaint()

        # Standalone top-bar combo_sort must also ignore mouse wheel
        orig_idx = win.combo_sort.currentIndex()
        _wheel(win.combo_sort, -120)
        app.processEvents()
        assert win.combo_sort.currentIndex() == orig_idx
    finally:
        win.close()
        app.processEvents()
