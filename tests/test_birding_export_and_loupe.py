"""Tests for streamlined Loupe top/bottom UI and cascading Birding Record Excel (.xls) export."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QSplitter

from bird_gallery.birding_export import build_birding_export_filename, export_birding_records_xls
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.birding_export_dialog import BirdingRecordExportDialog
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.virtual_grid import FilmstripItemDelegate
from bird_gallery.models import ExifMetadata, PhotoRecord


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_sample_jpg(path: Path, color: tuple[int, int, int] = (80, 130, 160)) -> Path:
    Image.new("RGB", (320, 240), color).save(path, format="JPEG")
    return path


def test_loupe_top_bar_stripped_and_bottom_filmstrip_full_filenames(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "bird_gallery.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    long_name = "IMG_20261210_081523_CommonKingfisher_LongFilename.JPG"
    img_path = _make_sample_jpg(tmp_path / long_name)

    db = GalleryDatabase(db_path)
    db.upsert_photo(
        PhotoRecord(
            file_path=str(img_path),
            file_name=long_name,
            file_ext=".jpg",
            is_raw=False,
            file_size=img_path.stat().st_size,
            file_mtime=img_path.stat().st_mtime,
            taken_date="2026-12-10",
            location_name="福州森林公园",
            manual_common_name_cn="普通翠鸟",
            rating=5,
            exif=ExifMetadata(
                camera_model="Sony A1",
                focal_length_mm=600.0,
                aperture=4.0,
                shutter_speed="1/2000",
                iso=800,
            ),
        )
    )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        win.resize(1280, 800)
        win.show()
        win._switch_center_mode(1)  # Loupe
        for _ in range(5):
            app.processEvents()

        # 1. Top bar hides EXIF, date, location, stars & removes full RAW decode and tiny prev/next buttons
        loupe = win.loupe_widget
        assert not hasattr(loupe, "btn_full_raw")
        assert not hasattr(loupe, "_request_full_raw_decode")
        assert not hasattr(loupe, "btn_prev")
        assert not hasattr(loupe, "btn_next")
        assert loupe.canvas.prev_nav_zone._BADGE_W == 10.0
        assert loupe.canvas.prev_nav_zone._BADGE_H == 20.0
        assert loupe.canvas.prev_nav_zone.isVisible()
        assert loupe.canvas.next_nav_zone.isVisible()
        # Side nav zones auto-hide in AI crop mode so edge cropping never triggers prev/next
        loupe.set_ai_crop_mode(True)
        assert not loupe.canvas.prev_nav_zone.isVisible()
        assert not loupe.canvas.next_nav_zone.isVisible()
        loupe.set_ai_crop_mode(False)
        assert loupe.canvas.prev_nav_zone.isVisible()

        top_txt = loupe.lbl_info.text()
        assert top_txt == long_name
        for forbidden in ("Sony A1", "600mm", "ISO", "2026-12-10", "福州森林公园", "★", "普通翠鸟"):
            assert forbidden not in top_txt

        # 2. Bottom area has no QSplitter gap, idle statusBar is hidden, and filmstrip preserves full filename
        loupe_page = win.center_stack.widget(1)
        assert not isinstance(loupe_page, QSplitter)
        assert not win.statusBar().isVisible()
        assert isinstance(win.filmstrip.itemDelegate(), FilmstripItemDelegate)
        assert win.filmstrip.item(0) is not None
        assert win.filmstrip.item(0).text() == long_name
    finally:
        win.close()


def test_birding_record_db_aggregation_and_xls_export(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "bird_gallery.db")

    entries = [
        ("p1.jpg", "2026-12-10", "福州森林公园", "福建", "福州", "普通翠鸟", False),
        ("p2.jpg", "2026-12-10", "福州森林公园", "福建", "福州", "白胸翡翠", False),
        ("p3.jpg", "2026-12-10", "福州森林公园", "福建", "福州", "普通翠鸟", False),
        ("p4.jpg", "2026-12-10", "闽江河口湿地", "福建", "福州", "黑脸琵鹭", False),
        ("p5.jpg", "2026-12-08", "北京圆明园", "北京", "北京", "麻雀", False),
        # Unclassified photo -> must NOT appear in archived export
        ("p6.jpg", "2026-12-07", "未分类点", "北京", "北京", "", False),
        # Rejected classified photo -> must NOT appear
        ("p7.jpg", "2026-12-06", "废弃点", "北京", "北京", "喜鹊", True),
    ]
    for fname, dt, loc, prov, city, sp, rej in entries:
        p = _make_sample_jpg(tmp_path / fname)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(p),
                file_name=fname,
                file_ext=".jpg",
                is_raw=False,
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                taken_date=dt,
                location_name=loc,
                location_province=prov,
                location_city=city,
                manual_common_name_cn=sp or None,
                is_rejected=rej,
            )
        )

    dates = db.get_archived_birding_dates()
    assert [d["date"] for d in dates] == ["2026-12-10", "2026-12-08"]
    assert dates[0]["location_count"] == 2
    assert dates[0]["species_count"] == 3

    locs_1210 = db.get_archived_locations_for_date("2026-12-10")
    assert [l["display_name"] for l in locs_1210] == ["福州森林公园", "闽江河口湿地"]
    assert locs_1210[0]["species_count"] == 2
    assert locs_1210[0]["photo_count"] == 3

    sp_list = db.get_archived_species_for_date_location("2026-12-10", "福州森林公园")
    assert [s["species_cn"] for s in sp_list] == ["普通翠鸟", "白胸翡翠"]
    assert sp_list[0]["photo_count"] == 2

    # Filename formatting & sanitization
    assert build_birding_export_filename("2026-12-10", "福州森林公园") == "2026-12-10-福州森林公园.xls"
    assert build_birding_export_filename("2026-12-10", "福州/森林:公园") == "2026-12-10-福州_森林_公园.xls"

    # Standard BIFF8 .xls export
    out_xls = export_birding_records_xls(
        tmp_path / build_birding_export_filename("2026-12-10", "福州森林公园"),
        [("普通翠鸟", 1), ("白胸翡翠", 1)],
    )
    assert out_xls.exists()
    raw = out_xls.read_bytes()
    # Genuine OLE2 Compound Document (.xls) signature
    assert raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    # Verify Sheet1 & UTF-16LE Chinese header/content exist in BIFF8 stream
    assert b"Sheet1" in raw
    assert "中文名".encode("utf-16-le") in raw
    assert "数量".encode("utf-16-le") in raw
    assert "普通翠鸟".encode("utf-16-le") in raw
    assert "白胸翡翠".encode("utf-16-le") in raw


def test_birding_export_dialog_cascading_selection_and_default_qty_one(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db = GalleryDatabase(tmp_path / "bird_gallery.db")
    for fname, dt, loc, sp in (
        ("a.jpg", "2026-12-10", "福州森林公园", "普通翠鸟"),
        ("b.jpg", "2026-12-10", "福州森林公园", "白胸翡翠"),
        ("c.jpg", "2026-12-10", "闽江河口湿地", "黑脸琵鹭"),
        ("d.jpg", "2026-12-08", "北京圆明园", "麻雀"),
    ):
        p = _make_sample_jpg(tmp_path / fname)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(p),
                file_name=fname,
                file_ext=".jpg",
                is_raw=False,
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                taken_date=dt,
                location_name=loc,
                manual_common_name_cn=sp,
            )
        )

    dlg = BirdingRecordExportDialog(None, db)
    try:
        app.processEvents()
        # Latest date & top location auto-selected
        assert dlg.list_dates.count() == 2
        assert dlg.list_locations.count() == 2
        assert dlg.suggested_filename() == "2026-12-10-福州森林公园.xls"
        assert dlg.selected_records() == [("普通翠鸟", 1), ("白胸翡翠", 1)]

        # Uncheck first species -> only second remains
        dlg.tbl_species.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        assert dlg.selected_records() == [("白胸翡翠", 1)]

        # Switch to second location on same day -> updates species & filename
        dlg.list_locations.setCurrentRow(1)
        app.processEvents()
        assert dlg.suggested_filename() == "2026-12-10-闽江河口湿地.xls"
        assert dlg.selected_records() == [("黑脸琵鹭", 1)]

        # Switch to second date -> updates locations, species & filename
        dlg.list_dates.setCurrentRow(1)
        app.processEvents()
        assert dlg.list_locations.count() == 1
        assert dlg.suggested_filename() == "2026-12-08-北京圆明园.xls"
        assert dlg.selected_records() == [("麻雀", 1)]
    finally:
        dlg.close()


def test_light_theme_input_contrast_and_disk_tree_on_demand_arrows(tmp_path: Path) -> None:
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QLabel, QTreeWidgetItem

    from bird_gallery.gui.navigator_panel import _ICON_KIND_ROLE, _LOADED_ROLE, _norm_disk_path
    from bird_gallery.gui.theme import QINGCI_THEME, XUANZHI_THEME

    # 1. Both light themes must have clear visual contrast between input_bg and card_bg/chrome_bg
    for tok in (QINGCI_THEME, XUANZHI_THEME):
        c_inp = QColor(tok.input_bg)
        c_card = QColor(tok.card_bg)
        c_border = QColor(tok.border_control)
        luma_inp = 0.299 * c_inp.red() + 0.587 * c_inp.green() + 0.114 * c_inp.blue()
        luma_card = 0.299 * c_card.red() + 0.587 * c_card.green() + 0.114 * c_card.blue()
        luma_border = 0.299 * c_border.red() + 0.587 * c_border.green() + 0.114 * c_border.blue()
        assert luma_card - luma_inp >= 12.0
        assert luma_inp - luma_border >= 45.0

    # 2. Disk browser tab: no top hint sentence, no arrows before opening, arrow ONLY when opened dir has subdirs
    app = _ensure_qapp()
    root_dir = tmp_path / "disk_root"
    parent_with_sub = root_dir / "with_sub"
    (parent_with_sub / "child_a").mkdir(parents=True)
    leaf_dir = root_dir / "leaf_only"
    leaf_dir.mkdir(parents=True)

    win = MainWindow(db_path=tmp_path / "bird_gallery.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        disk_tab = win.navigator.tabs.widget(1)
        for lbl in disk_tab.findChildren(QLabel):
            assert "点击任意磁盘目录秒开预览" not in lbl.text()

        tree = win.navigator.fs_tree
        node = QTreeWidgetItem(tree, ["disk_root"])
        node.setData(0, Qt.ItemDataRole.UserRole, str(root_dir))
        node.setData(0, _LOADED_ROLE, False)
        node.setData(0, _ICON_KIND_ROLE, "folder")

        # Unopened node has 0 children -> no arrow drawn
        assert node.childCount() == 0
        assert node.data(0, _LOADED_ROLE) is False

        # Opening root discovers 2 subdirs -> arrow appears & auto-expands; active folder highlighted
        tree._on_item_clicked(node, 0)
        assert node.data(0, _LOADED_ROLE) is True
        assert node.childCount() == 2
        assert node.isExpanded() is True
        assert tree._active_path_norm == _norm_disk_path(str(root_dir))

        # Child folders start unopened (0 children -> no arrow by default!)
        child_leaf = node.child(0)  # leaf_only
        child_with_sub = node.child(1)  # with_sub
        assert child_leaf.childCount() == 0
        assert child_with_sub.childCount() == 0

        # Opening leaf folder -> scanned, still 0 children -> still NO arrow!
        tree._on_item_clicked(child_leaf, 0)
        assert child_leaf.data(0, _LOADED_ROLE) is True
        assert child_leaf.childCount() == 0
        assert tree._active_path_norm == _norm_disk_path(str(leaf_dir))

        # Opening folder with subdir -> loads child_a -> arrow appears & expands!
        tree._on_item_clicked(child_with_sub, 0)
        assert child_with_sub.data(0, _LOADED_ROLE) is True
        assert child_with_sub.childCount() == 1
        assert child_with_sub.isExpanded() is True
        assert tree._active_path_norm == _norm_disk_path(str(parent_with_sub))
    finally:
        win.close()


def test_dual_platform_export_zheng4_and_ebird_avilist_translation(tmp_path: Path) -> None:
    import csv

    from bird_gallery.birding_export import (
        PLATFORM_BIRDREPORT,
        PLATFORM_EBIRD,
        export_birding_records_ebird_csv,
        resolve_species_for_platform,
    )
    from bird_gallery.taxonomy import TaxonomyMapper

    tax = TaxonomyMapper()

    # 1. Verify Zheng 4th vs AviList name translation on real divergent species
    r_yb = resolve_species_for_platform("黄苇鳽", tax)
    assert r_yb.birdreport_cn == "黄斑苇鳽"
    assert r_yb.avilist_cn == "黄苇鳽"
    assert r_yb.avilist_en == "Yellow Bittern"
    assert (r_yb.avilist_genus, r_yb.avilist_species) == ("Botaurus", "sinensis")

    r_wt = resolve_species_for_platform("须浮鸥", tax)
    assert r_wt.birdreport_cn == "灰翅浮鸥"
    assert r_wt.avilist_cn == "灰翅浮鸥"
    assert r_wt.avilist_en == "Whiskered Tern"
    assert (r_wt.avilist_genus, r_wt.avilist_species) == ("Chlidonias", "hybrida")

    r_vg = resolve_species_for_platform("西伯利亚银鸥", tax)
    assert r_vg.birdreport_cn == "西伯利亚银鸥"
    assert r_vg.avilist_cn == "织女银鸥"
    assert r_vg.avilist_en == "Vega Gull"

    r_ph = resolve_species_for_platform("雉鸡", tax)
    assert r_ph.birdreport_cn == "环颈雉"
    assert r_ph.avilist_en == "Ring-necked Pheasant"

    # China taxonomic split checks (must map to the China AviList species, NOT extra-limital splits)
    r_sm = resolve_species_for_platform("赤红山椒鸟", tax)
    assert r_sm.birdreport_cn == "赤红山椒鸟"
    assert r_sm.avilist_cn == "赤红山椒鸟"
    assert r_sm.avilist_en == "Scarlet Minivet"
    assert (r_sm.avilist_genus, r_sm.avilist_species) == ("Pericrocotus", "speciosus")
    assert not r_sm.differs_between_platforms

    r_ps = resolve_species_for_platform("紫水鸡", tax)
    assert r_ps.birdreport_cn == "紫水鸡"
    assert r_ps.avilist_cn == "紫水鸡"
    assert r_ps.avilist_en == "Gray-headed Swamphen"
    assert (r_ps.avilist_genus, r_ps.avilist_species) == ("Porphyrio", "poliocephalus")

    r_wtn = resolve_species_for_platform("白燕鸥", tax)
    assert r_wtn.birdreport_cn == "白燕鸥"
    assert r_wtn.avilist_cn == "白燕鸥"
    assert r_wtn.avilist_en == "Blue-billed White-Tern"
    assert (r_wtn.avilist_genus, r_wtn.avilist_species) == ("Gygis", "candida")

    # 2. Verify BirdReport .xls uses Zheng 4th translated names
    xls_out = export_birding_records_xls(
        tmp_path / build_birding_export_filename("2026-12-10", "福州森林公园", platform=PLATFORM_BIRDREPORT),
        [("黄苇鳽", 1), ("雉鸡", 2)],
        taxonomy=tax,
    )
    raw_xls = xls_out.read_bytes()
    assert "黄斑苇鳽".encode("utf-16-le") in raw_xls
    assert "环颈雉".encode("utf-16-le") in raw_xls

    # 3. Verify eBird Record Format Extended .csv (strict 19 headerless columns, AviList Chinese col 1, MM/DD/YYYY)
    csv_out = export_birding_records_ebird_csv(
        tmp_path / build_birding_export_filename("2026-12-10", "福州森林公园", platform=PLATFORM_EBIRD),
        [("黄斑苇鳽", 1), ("须浮鸥", 3), ("赤红山椒鸟", 2)],
        taxonomy=tax,
        date_str="2026-12-10",
        location_name="福州森林公园",
        province="福建",
        lat=26.1532,
        lng=119.2891,
        start_time="07:45",
        protocol="Incidental",
    )
    assert csv_out.name == "2026-12-10-福州森林公园-eBird.csv"
    with open(csv_out, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert len(rows) == 3
    assert len(rows[0]) == 19
    assert rows[0][0] == "黄苇鳽"
    assert rows[0][1] == "Botaurus"
    assert rows[0][2] == "sinensis"
    assert rows[0][3] == "1"
    assert rows[0][5] == "福州森林公园"
    assert rows[0][8] == "12/10/2026"
    assert rows[0][9] == "07:45"
    assert rows[0][10] == "35"
    assert rows[0][11] == "CN"
    assert rows[0][12] == "Incidental"
    assert rows[1][0] == "灰翅浮鸥"
    assert rows[1][3] == "3"
    assert rows[2][0] == "赤红山椒鸟"
    assert rows[2][1] == "Pericrocotus"
    assert rows[2][2] == "speciosus"
    assert rows[2][3] == "2"

    # 4. Verify dialog template toggle updates names, filename, and preserves checked/qty state
    app = _ensure_qapp()
    db = GalleryDatabase(tmp_path / "dual_export.db")
    for fname, sp in (("a.jpg", "黄苇鳽"), ("b.jpg", "须浮鸥")):
        p = _make_sample_jpg(tmp_path / fname)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(p),
                file_name=fname,
                file_ext=".jpg",
                is_raw=False,
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                taken_date="2026-12-10",
                location_name="福州森林公园",
                location_province="福建",
                manual_common_name_cn=sp,
            )
        )

    dlg = BirdingRecordExportDialog(None, db, taxonomy=tax)
    try:
        dlg.show()
        dlg.set_platform(PLATFORM_BIRDREPORT)
        app.processEvents()
        assert dlg.suggested_filename() == "2026-12-10-福州森林公园.xls"
        shown_br = {dlg.tbl_species.item(r, 1).text() for r in range(dlg.tbl_species.rowCount())}
        assert any("黄斑苇鳽" in s for s in shown_br)
        assert any("灰翅浮鸥" in s for s in shown_br)

        # Verify Quantity column delegate creates an unclipped full-height numeric editor
        from PySide6.QtWidgets import QLineEdit, QStyleOptionViewItem

        qty_delegate = dlg.tbl_species.itemDelegateForColumn(2)
        idx_qty = dlg.tbl_species.model().index(0, 2)
        opt = QStyleOptionViewItem()
        opt.rect = dlg.tbl_species.visualRect(idx_qty)
        editor = qty_delegate.createEditor(dlg.tbl_species.viewport(), opt, idx_qty)
        try:
            assert isinstance(editor, QLineEdit)
            qty_delegate.setEditorData(editor, idx_qty)
            qty_delegate.updateEditorGeometry(editor, opt, idx_qty)
            assert editor.height() >= 26
            assert editor.text() == "1"
        finally:
            editor.deleteLater()

        # Edit quantity & uncheck none -> switch to eBird -> preserved + renamed to AviList!
        dlg.tbl_species.item(0, 2).setText("4")
        dlg.set_platform(PLATFORM_EBIRD)
        app.processEvents()
        assert dlg.suggested_filename() == "2026-12-10-福州森林公园-eBird.csv"
        assert dlg.ebird_opts_card.isVisible()
        shown_eb = {dlg.tbl_species.item(r, 1).text() for r in range(dlg.tbl_species.rowCount())}
        assert any("灰翅浮鸥" in s for s in shown_eb)
        assert any("黄苇鳽" in s for s in shown_eb)
        assert dlg.tbl_species.item(0, 2).text() == "4"
    finally:
        dlg.close()
