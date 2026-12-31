"""Headless smoke & non-blocking stress tests for the PySide6 desktop MainWindow."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.models import FilterQuery


def test_sticker_icon_provider_and_tree_fallback(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    provider = StickerIconProvider()

    # Species present in bundled China bird stickers -> returns non-null QIcon
    kingfisher_icon = provider.get_species_icon("普通翠鸟", "Alcedo atthis")
    assert kingfisher_icon is not None and not kingfisher_icon.isNull()

    # Synonym mapped via aliases ('红原鸡' / '原鸡' -> Gallus_gallus.webp)
    junglefowl_icon = provider.get_species_icon("红原鸡", "Gallus gallus")
    assert junglefowl_icon is not None and not junglefowl_icon.isNull()

    # Subspecies-matched China bird ('东亚石䳭' -> Saxicola_stejnegeri.webp)
    stonechat_icon = provider.get_species_icon("东亚石䳭", "Saxicola stejnegeri")
    assert stonechat_icon is not None and not stonechat_icon.isNull()

    # Zheng 4th vs AviList divergent Chinese names & genera must all resolve to icons
    for cn_name, sci_name in (
        ("金眶鸻", "Thinornis dubius"),
        ("金眶鸻", "Charadrius dubius"),
        ("日本歌鸲", "Larvivora akahige"),
        ("牛背鹭", "Ardea coromanda"),
        ("牛背鹭", "Bubulcus coromandus"),
        ("绿鹭", "Butorides striata"),
        ("北美绿鹭", "Butorides striata"),
        ("苍背山雀", "Parus cinereus"),
        ("大山雀", "Parus cinereus"),
    ):
        ic = provider.get_species_icon(cn_name, sci_name)
        assert ic is not None and not ic.isNull(), f"Missing icon for {cn_name} ({sci_name})"

    # Verify single sprite atlas is active and covers >= 98.5% of the 1,508 China species in BOTH AviList and Zheng 4th modes
    from bird_gallery.taxonomy import (
        TAXONOMY_STANDARD_AVILIST,
        TAXONOMY_STANDARD_ZHENG4,
        TaxonomyMapper,
    )

    assert provider.atlas_path is not None and provider.atlas_path.is_file()
    assert provider.atlas_path.name == "stickers_atlas_anime.webp"
    for std in (TAXONOMY_STANDARD_AVILIST, TAXONOMY_STANDARD_ZHENG4):
        tax = TaxonomyMapper(display_standard=std)
        cn_entries = tax.all_entries(china_only=True)
        assert len(cn_entries) == 1508
        resolved = sum(
            1 for e in cn_entries if provider.get_species_icon(e.common_name_cn, e.scientific_name) is not None
        )
        assert resolved >= 1490, f"Low China bird sticker coverage under {std}: {resolved}/{len(cn_entries)}"

    # Spot-check cropped pixmap actually contains non-transparent bird pixels
    pm = kingfisher_icon.pixmap(56, 56)
    assert pm.width() == 56 and pm.height() == 56
    qimg = pm.toImage()
    assert any(qimg.pixelColor(x, y).alpha() > 0 for x in range(0, 56, 4) for y in range(0, 56, 4))

    # Non-China species without sticker -> returns None so tree falls back to '🐦'
    ostrich_icon = provider.get_species_icon("非洲鸵鸟", "Struthio camelus")
    assert ostrich_icon is None
    _ = app


def test_first_launch_welcome_guide_dialog_and_persistence(tmp_path: Path) -> None:
    from bird_gallery.gui.welcome_dialog import WELCOME_COMPLETED_KEY, WelcomeGuideDialog

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "welcome_test.db"
    thumb_dir = tmp_path / "thumbs"

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    # Fresh DB -> should_show_welcome() is True
    assert win.should_show_welcome() is True

    calls: list[str] = []
    dlg = WelcomeGuideDialog(
        win,
        win.db,
        on_open_locations=lambda: (
            calls.append("locations"),
            win.db.upsert_favorite_location("深圳湾公园", province="广东", city="深圳市"),
        ),
        on_open_checklists=lambda: calls.append("checklists"),
        on_import_photos=lambda: calls.append("photos"),
    )
    assert not hasattr(dlg, "btn_welcome_skin")
    assert not hasattr(dlg, "btn_welcome_mode")
    assert "0 / 3" in dlg.lbl_progress.text()

    # Clicking step buttons invokes callbacks and refreshes completion status live
    dlg.btn_step_locations.click()
    dlg.btn_step_checklists.click()
    dlg.btn_step_photos.click()
    app.processEvents()
    assert calls == ["locations", "checklists", "photos"]
    assert "已设置 1 个常用鸟点" in dlg.lbl_loc_status.text()
    assert "1 / 3" in dlg.lbl_progress.text()

    # Accepting with 'don't show again' checked persists welcome_completed = "1"
    assert dlg.chk_dont_show_again.isChecked()
    dlg.accept()
    app.processEvents()
    assert win.db.get_setting(WELCOME_COMPLETED_KEY, "") == "1"
    assert win.should_show_welcome() is False

    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()




def test_gui_main_window_workflow(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])

    photos_dir = tmp_path / "sample_birds"
    photos_dir.mkdir()
    for idx in range(2):
        arr = np.full((200, 260, 3), (60 + idx * 40, 130, 190), dtype=np.uint8)
        Image.fromarray(arr, mode="RGB").save(photos_dir / f"IMG_{idx + 1}.jpg")

    db_path = tmp_path / "gui_test.db"
    thumb_dir = tmp_path / "thumbs"

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    assert win.windowTitle() == "鸟羽集"
    # Verify sidebar tabs are equal-width & renamed ('图库导航', '浏览磁盘')
    assert [win.navigator.tabs.tabText(i) for i in range(win.navigator.tabs.count())] == [
        "图库导航",
        "浏览磁盘",
    ]
    assert not win.navigator.tabs.usesScrollButtons()
    assert win.navigator.tabs.tabBar().expanding()
    # Verify rating filter, high-star sort, and separate archive button were removed
    assert not hasattr(win, "combo_min_rating")
    assert not hasattr(win, "btn_archive_import")
    sort_labels = [win.combo_sort.itemText(i) for i in range(win.combo_sort.count())]
    assert sort_labels == ["最新拍摄", "最早拍摄", "文件名", "鸟种分类 (目·科)"]
    # Verify removed sidebar sections ('留片精选', '三星及以上', '已导入目录') are absent
    tree_texts: list[str] = []
    for i in range(win.navigator.tree.topLevelItemCount()):
        top = win.navigator.tree.topLevelItem(i)
        tree_texts.append(top.text(0))
        for j in range(top.childCount()):
            tree_texts.append(top.child(j).text(0))
    assert not any("留片精选" in t or "三星及以上" in t or "已导入目录" in t for t in tree_texts)
    win.catalog.import_folder(photos_dir, default_location="深圳湾公园")
    win.refresh_all()

    assert win.grid_list.count() == 2

    # Assign species via Inspector on selected photo
    win.inspector.edit_species.setText("黑脸琵鹭")
    win.inspector._apply_species()
    app.processEvents()

    # Switch to Field Guide mode and verify 1 species is lit
    win._switch_center_mode(2)
    app.processEvents()
    overview = win.catalog.get_field_guide(status_filter="lit")
    assert overview.lit_count == 1
    assert overview.cards[0].common_name_cn == "黑脸琵鹭"

    # Jump from Field Guide to species photos
    win._jump_to_species_photos("黑脸琵鹭")
    app.processEvents()
    assert win.center_stack.currentIndex() == 0
    assert win.grid_list.count() == 1

    # Switch to Loupe preview mode
    win._switch_center_mode(1)
    app.processEvents()
    assert win.center_stack.currentIndex() == 1

    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()




def test_inspector_works_on_unimported_disk_photos(tmp_path: Path) -> None:
    """Verify every Right Sidebar feature works directly when browsing un-imported disk folders."""
    app = QApplication.instance() or QApplication([])

    raw_folder = tmp_path / "unimported_sd_card"
    raw_folder.mkdir()
    arr = np.full((300, 400, 3), (30, 140, 210), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(raw_folder / "KINGFISHER_01.jpg")

    win = MainWindow(db_path=tmp_path / "disk_auto.db", thumbnail_dir=tmp_path / "thumbs")
    win._on_disk_folder_preview(str(raw_folder))

    deadline = time.perf_counter() + 5.0
    while time.perf_counter() < deadline:
        app.processEvents()
        if win.grid_list.count() == 1:
            break
        time.sleep(0.02)

    assert win.grid_list.count() == 1
    # Even before DB import, all Inspector controls MUST be enabled!
    assert win.inspector.edit_species.isEnabled()
    assert win.inspector.btn_plus_species.isEnabled()
    assert win.inspector.edit_location.isEnabled()
    assert win.inspector.edit_date.isEnabled()
    assert len(win.inspector.edit_date.actions()) >= 1
    assert not hasattr(win.inspector, "btn_pick_date")
    assert win.inspector.btn_reveal.isEnabled()
    # Rating/culling card, shortcuts, notes card, and eBird/GPS row removed; EXIF card promoted above species card
    assert not hasattr(win.inspector, "btn_pick")
    assert not hasattr(win.inspector, "_star_buttons")
    assert not hasattr(win.inspector, "_apply_rating")
    assert not hasattr(win.inspector, "_apply_pick_flag")
    assert not hasattr(win, "_shortcut_rate")
    assert not hasattr(win, "_shortcut_flag")
    assert not hasattr(win.inspector, "edit_notes")
    assert not hasattr(win.inspector, "lbl_gps")
    assert not hasattr(win.inspector, "btn_open_ebird_spot")
    scroll_layout = win.inspector.card_exif.parentWidget().layout()
    assert scroll_layout.indexOf(win.inspector.card_exif) < scroll_layout.indexOf(win.inspector.card_species)

    # Apply species, location, date, and custom album!
    win.inspector.edit_species.setText("普通翠鸟")
    win.inspector._apply_species()
    win.inspector.edit_location.setText("北京·玉渊潭公园东门湿地观测台")
    win.inspector._apply_location()
    assert win.inspector.edit_location.cursorPosition() == 0
    win.inspector.edit_date.setText("2026-10-08")
    win.inspector._apply_date()
    win.inspector.edit_new_album.setText("飞版精选")
    win.inspector._create_and_assign_album()
    app.processEvents()

    # Verify auto-indexed record in SQLite has all attributes & album membership
    rows = win.db.query_photos(FilterQuery())
    assert len(rows) == 1
    rec = win.db.get_photo(rows[0].photo_id or -1)
    assert rec is not None
    assert rec.effective_common_name_cn == "普通翠鸟"
    assert rec.location_name == "北京·玉渊潭公园东门湿地观测台"
    assert rec.taken_date == "2026-10-08"
    assert len(rec.album_ids) == 1

    # Verify Field Guide is lit
    guide = win.catalog.get_field_guide(status_filter="lit")
    assert guide.lit_count == 1
    assert guide.cards[0].common_name_cn == "普通翠鸟"

    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)


def test_rapid_disk_folder_switching_never_blocks_or_crashes(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])

    folders: list[Path] = []
    for f_idx in range(3):
        sub = tmp_path / f"folder_{f_idx}"
        sub.mkdir()
        for img_idx in range(12):
            arr = np.full((1200, 1600, 3), ((f_idx * 50 + img_idx * 10) % 255, 110, 160), dtype=np.uint8)
            Image.fromarray(arr, mode="RGB").save(sub / f"RAW_SHOT_{img_idx:03d}.jpg", quality=85)
        folders.append(sub)

    win = MainWindow(db_path=tmp_path / "stress.db", thumbnail_dir=tmp_path / "thumbs")

    t0 = time.perf_counter()
    for folder in folders:
        win._on_disk_folder_preview(str(folder))
    elapsed_ui_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ui_ms < 400.0, f"UI thread blocked for {elapsed_ui_ms:.1f}ms!"

    deadline = time.perf_counter() + 8.0
    while time.perf_counter() < deadline:
        app.processEvents()
        if win.grid_list.count() == 12 and len(win._qimage_cache) >= 12:
            break
        time.sleep(0.03)

    assert win.grid_list.count() == 12
    assert len(win._qimage_cache) >= 12

    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)


def test_location_manager_dialog_and_inspector_ebird_favorites(tmp_path: Path) -> None:
    """Verify LocationManagerDialog CRUD, eBird hotspot linking, Inspector chips, and Navigator ⭐ display."""
    from bird_gallery.ebird import EBirdLocationService
    from bird_gallery.gui.location_dialog import LocationManagerDialog

    app = QApplication.instance() or QApplication([])

    photos_dir = tmp_path / "spot_birds"
    photos_dir.mkdir()
    arr = np.full((180, 240, 3), (80, 150, 200), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(photos_dir / "SPOONBILL_01.jpg")

    win = MainWindow(db_path=tmp_path / "ebird_gui.db", thumbnail_dir=tmp_path / "thumbs")
    assert win.windowTitle() == "鸟羽集"

    # Seed a cached eBird hotspot and create a linked Favorite Location via LocationManagerDialog
    hotspot = EBirdLocationService._parse_hotspot_dict(
        {
            "locId": "L2586431",
            "locName": "Shenzhen Bay Park (深圳湾公园)",
            "countryCode": "CN",
            "subnational1Code": "CN-44",
            "lat": 22.5212,
            "lng": 113.9921,
            "numSpeciesAllTime": 270,
        }
    )
    assert hotspot is not None
    win.db.upsert_ebird_hotspots([hotspot])

    win.catalog.import_folder(photos_dir)
    win.refresh_all()
    assert win.grid_list.count() == 1

    dlg = LocationManagerDialog(
        win,
        win.ebird_service,
        active_photo_gps=None,
        has_selected_photos=True,
    )
    dlg.apply_location_requested.connect(win.inspector.apply_external_location)

    # Search cached hotspot in right pane via Pinyin initials 'szw'
    dlg.edit_hotspot_search.setText("szw")
    dlg._run_hotspot_search()
    assert dlg.hotspot_table.rowCount() == 1

    # Select row 0 and save it directly as a Favorite Birding Spot
    dlg.hotspot_table.selectRow(0)
    dlg._add_selected_hotspot_as_favorite()
    favs = win.ebird_service.list_favorites()
    assert not hasattr(dlg, "edit_fav_ebird_name")
    assert len(favs) == 1
    assert favs[0].ebird_loc_id == "L2586431"
    assert favs[0].name == "Shenzhen Bay Park (深圳湾公园)"

    # Apply selected favorite from dialog to active photo in MainWindow
    dlg.fav_table.selectRow(0)
    dlg._apply_selected_favorite_to_photos()
    app.processEvents()

    photos = win.db.query_photos(FilterQuery())
    assert len(photos) == 1
    assert photos[0].location_name == favs[0].name
    assert photos[0].location_province == "广东"
    assert photos[0].location_city == "深圳市"
    assert photos[0].ebird_loc_id == "L2586431"
    assert photos[0].exif.gps_lat == 22.5212
    assert win.inspector._current_ebird_loc_id == "L2586431"

    # Test MapPickerDialog coordinate projection & point fine-tuning (override_gps=True)
    from bird_gallery.gui.map_picker import MapPickerDialog

    map_dlg = MapPickerDialog(
        win,
        win.ebird_service,
        initial_lat=22.5212,
        initial_lng=113.9921,
        initial_province="广东",
        initial_city="深圳市",
        initial_spot_name="深圳湾公园北湾鹭港",
        initial_ebird_id="L2586431",
        photo_count=1,
    )
    map_dlg.resize(800, 600)
    # Test screen <-> WGS-84 round-trip on both GCJ-02 layer (0) and WGS-84 layer (2)
    for layer_idx in (0, 2):
        map_dlg.map_widget.set_layer_index(layer_idx)
        pt = map_dlg.map_widget.wgs_to_screen(22.5235, 113.9960)
        lat_rt, lng_rt = map_dlg.map_widget.screen_to_wgs(pt.x(), pt.y())
        assert abs(lat_rt - 22.5235) < 1e-4
        assert abs(lng_rt - 113.9960) < 1e-4

    # Simulate user adjusting pin on map to fine-tuned coordinates in Nanshan/Shenzhen Bay
    map_dlg.map_widget.set_pin(22.519876, 113.988765, pan_to=True, emit_signal=True)
    map_dlg.chk_save_fav.setChecked(True)
    map_dlg._confirm_selection()
    picked = map_dlg.picked_result()
    assert picked is not None
    assert picked.province == "广东"
    assert picked.city == "深圳市"

    win.inspector.apply_external_location(
        picked.spot_name,
        picked.ebird_loc_id or "",
        picked.lat,
        picked.lng,
        picked.province,
        picked.city,
        override_gps=True,
    )
    app.processEvents()

    updated_photo = win.db.query_photos(FilterQuery(location_province="广东", location_city="深圳市"))[0]
    assert abs((updated_photo.exif.gps_lat or 0.0) - 22.519876) < 1e-6
    assert abs((updated_photo.exif.gps_lon or 0.0) - 113.988765) < 1e-6

    dlg.close()
    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()




def test_statusbar_hidden_tables_no_row_numbers_and_multi_delete_to_trash(tmp_path: Path) -> None:
    """Verify empty hidden statusbar, hidden rejected trash nav, simplified tables without row numbers, and multi-select delete to OS Recycle Bin."""
    from unittest.mock import patch

    from PySide6.QtWidgets import QMessageBox

    from bird_gallery.gui.checklist_dialog import ChecklistManagerDialog
    from bird_gallery.gui.location_dialog import LocationManagerDialog

    app = QApplication.instance() or QApplication([])

    photos_dir = tmp_path / "trash_test"
    photos_dir.mkdir()
    img_paths: list[Path] = []
    for idx in range(3):
        p = photos_dir / f"DEL_{idx:02d}.jpg"
        arr = np.full((120, 160, 3), (60 + idx * 40, 120, 180), dtype=np.uint8)
        Image.fromarray(arr, mode="RGB").save(p)
        img_paths.append(p)

    win = MainWindow(db_path=tmp_path / "del_gui.db", thumbnail_dir=tmp_path / "thumbs")
    win.catalog.import_folder(photos_dir)
    win.refresh_all()
    app.processEvents()

    # 1. Status bar text is cleared & hidden
    assert win.lbl_status.text() == ""
    assert not win.lbl_status.isVisible()

    # 2. 淘汰回收站 is hidden in left sidebar navigation
    nav_texts: list[str] = []
    for i in range(win.navigator.tree.topLevelItemCount()):
        top = win.navigator.tree.topLevelItem(i)
        if top is not None:
            for j in range(top.childCount()):
                nav_texts.append(top.child(j).text(0))
    assert not any("淘汰回收站" in t for t in nav_texts)

    # 3. LocationManagerDialog tables: no vertical header row numbers, fav_table has 3 columns only
    loc_dlg = LocationManagerDialog(win, win.ebird_service)
    assert not loc_dlg.fav_table.verticalHeader().isVisible()
    assert not loc_dlg.hotspot_table.verticalHeader().isVisible()
    assert loc_dlg.fav_table.columnCount() == 3
    assert [loc_dlg.fav_table.horizontalHeaderItem(c).text() for c in range(3)] == [
        "观鸟点名称",
        "省 · 地市",
        "来源 / 照片数",
    ]
    loc_dlg.reject()
    loc_dlg.deleteLater()

    # 4. ChecklistManagerDialog tables: no vertical header row numbers
    cl_dlg = ChecklistManagerDialog(win, win.checklist_service)
    assert not cl_dlg.cl_table.verticalHeader().isVisible()
    assert not cl_dlg.items_table.verticalHeader().isVisible()
    cl_dlg.reject()
    cl_dlg.deleteLater()

    # 5. Multi-select delete in Grid view (confirm -> moves to trash & deletes from DB)
    assert win.grid_list.count() == 3
    trashed_calls: list[str] = []

    def _fake_move_to_trash(path_str: str) -> bool:
        trashed_calls.append(path_str)
        Path(path_str).unlink(missing_ok=True)
        return True

    # Cancel first -> nothing deleted
    with (
        patch("bird_gallery.gui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No),
        patch("bird_gallery.gui.main_window.QFile.moveToTrash", side_effect=_fake_move_to_trash),
    ):
        cnt = win._delete_photos_to_trash(win._current_photos[:2])
        assert cnt == 0
        assert len(trashed_calls) == 0
        assert win.grid_list.count() == 3

    # Confirm multi-select delete of 2 photos
    with (
        patch("bird_gallery.gui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes),
        patch("bird_gallery.gui.main_window.QFile.moveToTrash", side_effect=_fake_move_to_trash),
    ):
        cnt = win._delete_photos_to_trash(win._current_photos[:2])
        assert cnt == 2
        assert len(trashed_calls) == 2
        assert win.grid_list.count() == 1
        assert win.db.get_stats()["total_photos"] == 1

    # 6. Delete remaining photo from Loupe filmstrip via _shortcut_delete_photos
    win._switch_center_mode(1)
    win.filmstrip.setCurrentRow(0)
    win.filmstrip.item(0).setSelected(True)
    with (
        patch("bird_gallery.gui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes),
        patch("bird_gallery.gui.main_window.QFile.moveToTrash", side_effect=_fake_move_to_trash),
    ):
        win._shortcut_delete_photos()
        assert len(trashed_calls) == 3
        assert win.db.get_stats()["total_photos"] == 0

    win.close()
    deadline_close = time.perf_counter() + 3.0
    while win._worker_tracker._active and time.perf_counter() < deadline_close:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def test_collapsible_toolbox_menu_and_custom_field_guide_cover(tmp_path: Path) -> None:
    from bird_gallery.gui.field_guide_view import SpeciesCoverPickerDialog

    app = QApplication.instance() or QApplication([])
    photos_dir = tmp_path / "cover_photos"
    photos_dir.mkdir()
    img_a = photos_dir / "kf_a.jpg"
    img_b = photos_dir / "kf_b.jpg"
    Image.new("RGB", (320, 240), (35, 130, 140)).save(img_a, quality=92)
    Image.new("RGB", (320, 240), (190, 95, 45)).save(img_b, quality=92)

    db_path = tmp_path / "cover_test.db"
    thumb_dir = tmp_path / "thumbs"
    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)

    # 1. Verify top bar uses collapsible '工具箱 ▾' menu instead of crowded loose buttons
    assert hasattr(win, "btn_toolbox")
    assert win.btn_toolbox.menu() is win.toolbox_menu
    assert not hasattr(win, "btn_locations")
    assert not hasattr(win, "btn_checklists")
    assert not hasattr(win, "btn_export")
    assert not hasattr(win, "btn_welcome_guide")
    assert win.act_locations in win.toolbox_menu.actions()
    assert win.act_checklists in win.toolbox_menu.actions()
    assert win.act_export in win.menu_create_export.actions()
    assert win.act_welcome_guide in win.toolbox_menu.actions()

    # 2. Import 2 kingfisher photos (kf_a has lower photo_id -> default cover)
    win.catalog.import_folder(photos_dir)
    all_photos = {Path(p.file_path).name: p for p in win.db.query_photos(FilterQuery())}
    pid_a = all_photos["kf_a.jpg"].photo_id
    pid_b = all_photos["kf_b.jpg"].photo_id
    assert pid_a is not None and pid_b is not None

    win.catalog.assign_species([pid_a, pid_b], "普通翠鸟")
    win.refresh_all()

    guide_default = win.catalog.get_field_guide(status_filter="lit")
    assert guide_default.lit_count == 1
    default_name = Path(guide_default.cards[0].cover_file_path or "").name
    alt_pid = pid_b if default_name == "kf_a.jpg" else pid_a
    alt_name = "kf_b.jpg" if default_name == "kf_a.jpg" else "kf_a.jpg"

    # 3. Set alternate photo as custom Field Guide cover via MainWindow helper (grid/filmstrip menu entry)
    alt_photo = win.db.get_photo(alt_pid)
    assert alt_photo is not None
    assert win.set_photo_as_field_guide_cover(alt_photo, "普通翠鸟") is True
    assert win.db.get_species_cover_photo_id("普通翠鸟") == alt_pid

    guide_custom = win.catalog.get_field_guide(status_filter="lit")
    assert Path(guide_custom.cards[0].cover_file_path or "").name == alt_name

    # 4. Field Guide visual SpeciesCoverPickerDialog lists both photos and supports reset to default
    picker = SpeciesCoverPickerDialog(win, win.catalog, "普通翠鸟")
    assert picker.photo_list.count() == 2
    assert picker.btn_reset.isEnabled() is True
    labels = [picker.photo_list.item(i).text() for i in range(picker.photo_list.count())]
    assert any("当前封面" in t for t in labels)

    picker.btn_reset.click()
    app.processEvents()
    assert picker.cleared_custom is True
    assert win.db.get_species_cover_photo_id("普通翠鸟") is None

    guide_reset = win.catalog.get_field_guide(status_filter="lit")
    assert Path(guide_reset.cards[0].cover_file_path or "").name == default_name

    # 5. Deleting a pinned cover photo cascades cleanly and falls back to remaining photo
    win.db.set_species_cover("普通翠鸟", alt_pid)
    win.db.delete_photos([alt_pid])
    assert win.db.get_species_cover_photo_id("普通翠鸟") is None
    guide_after_del = win.catalog.get_field_guide(status_filter="lit")
    assert Path(guide_after_del.cards[0].cover_file_path or "").name == default_name

    win.close()
    app.processEvents()



