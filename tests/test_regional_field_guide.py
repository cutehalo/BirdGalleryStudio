"""Tests for BirdReport-style China -> Province -> City Field Guide view & Export Dialog refinements."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.birding_export_dialog import BirdingRecordExportDialog, _CascadingSelectDelegate
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.models import ChecklistItem, PhotoRecord
from bird_gallery.regional_stats import (
    build_regional_bird_stats,
    load_china_admin_geo,
    match_city_to_geo_name,
)
from bird_gallery.taxonomy import TaxonomyMapper


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_jpg(path: Path) -> Path:
    Image.new("RGB", (240, 160), (70, 120, 140)).save(path, format="JPEG")
    return path


def test_offline_china_admin_geo_bundle_and_city_matching() -> None:
    geo = load_china_admin_geo()
    china = geo.get("china") or []
    provs = geo.get("provinces") or {}
    assert len(china) == 34
    assert len(provs) == 34
    assert len(provs["福建"]) == 9
    assert len(provs["云南"]) == 16
    assert len(provs["北京"]) == 16

    yn_names = [f["name"] for f in provs["云南"]]
    assert match_city_to_geo_name("德宏州", yn_names) == "德宏傣族景颇族自治州"
    assert match_city_to_geo_name("保山", yn_names) == "保山市"

    fj_names = [f["name"] for f in provs["福建"]]
    assert match_city_to_geo_name("福州", fj_names) == "福州市"


def test_regional_stats_aggregation_year_filter_and_drilldown_ui(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "bird_gallery.db"
    db = GalleryDatabase(db_path)

    rows = [
        ("a.jpg", "2026-12-10", "福州森林公园", "福建", "福州市", "普通翠鸟"),
        ("b.jpg", "2026-12-10", "闽江湿地", "福建", "福州市", "黑脸琵鹭"),
        ("c.jpg", "2026-11-01", "厦门筼筜湖", "福建", "厦门市", "栗喉蜂虎"),
        ("d.jpg", "2025-09-05", "盈江湿地", "云南", "德宏州", "双角犀鸟"),
    ]
    for fname, dt, loc, prov, city, sp in rows:
        p = _make_jpg(tmp_path / fname)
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
                manual_common_name_cn=sp,
            )
        )

    tax = TaxonomyMapper()
    all_stats = build_regional_bird_stats(db, tax)
    assert all_stats.available_years == [2026, 2025]
    assert all_stats.lit_province_count == 2
    assert all_stats.lit_city_count == 3
    assert all_stats.provinces["福建"].species_count == 3
    assert all_stats.cities_by_province["福建"]["福州市"].species_count == 2
    assert "德宏傣族景颇族自治州" in all_stats.cities_by_province["云南"]

    y2026 = build_regional_bird_stats(db, tax, year=2026)
    assert y2026.lit_province_count == 1
    assert "福建" in y2026.provinces and "云南" not in y2026.provinces

    # Test FieldGuideView 3-level drilldown UI + BirdingRecordExportDialog refinements
    win = MainWindow(db_path=db_path, thumbnail_dir=tmp_path / "thumbs")
    try:
        win.resize(1360, 820)
        win.show()
        win._switch_center_mode(2)
        fg = win.field_guide_view
        fg.btn_scope_region.setChecked(True)
        fg._on_scope_changed(2)
        app.processEvents()

        rv = fg.regional_view
        assert fg.content_stack.currentIndex() == 1
        assert rv.map_widget._level == "china"
        assert rv.tbl_regions.rowCount() == 2
        assert rv._species_model.rowCount() == 4

        # Drill into 福建
        rv.drill_to_province("福建")
        app.processEvents()
        assert rv.map_widget._level == "province"
        assert rv.btn_crumb_prov.isVisible()
        assert rv.tbl_regions.rowCount() == 2  # 福州市, 厦门市
        assert rv._species_model.rowCount() == 3

        # Select city 福州市
        rv.select_city("福州市")
        app.processEvents()
        assert rv.lbl_crumb_city.isVisible()
        assert rv.lbl_crumb_city.text() == "福州市"
        assert rv._species_model.rowCount() == 2

        # Return to China national level
        rv.go_to_china()
        app.processEvents()
        assert rv.map_widget._level == "china"
        assert not rv.btn_crumb_prov.isVisible()
        assert rv._species_model.rowCount() == 4

        # Verify BirdingRecordExportDialog v2 refinements
        dlg = BirdingRecordExportDialog(win, db)
        try:
            assert not hasattr(dlg, "edit_species_filter")
            assert isinstance(dlg.list_dates.itemDelegate(), _CascadingSelectDelegate)
            assert isinstance(dlg.list_locations.itemDelegate(), _CascadingSelectDelegate)
            assert dlg.list_locations.currentRow() == 0
            assert dlg.list_dates.currentRow() == 0
        finally:
            dlg.close()
    finally:
        win.close()


def test_regional_stats_handles_missing_location_and_merges_checklists(tmp_path: Path) -> None:
    """Regression test: photos without province/city must not crash infer_province_city,
    and imported birding checklists must merge cleanly with archived photos."""
    db_path = tmp_path / "bird_gallery.db"
    db = GalleryDatabase(db_path)

    # Photo with completely empty location fields (previously triggered TypeError)
    p1 = _make_jpg(tmp_path / "no_loc.jpg")
    db.upsert_photo(
        PhotoRecord(
            file_path=str(p1),
            file_name="no_loc.jpg",
            file_ext=".jpg",
            is_raw=False,
            file_size=p1.stat().st_size,
            file_mtime=p1.stat().st_mtime,
            taken_date="2025-11-12",
            location_name="",
            location_province="",
            location_city="",
            manual_common_name_cn="东方白鹳",
        )
    )
    # Photo with text location_name only (inferred via infer_province_city)
    p2 = _make_jpg(tmp_path / "fujian_hint.jpg")
    db.upsert_photo(
        PhotoRecord(
            file_path=str(p2),
            file_name="fujian_hint.jpg",
            file_ext=".jpg",
            is_raw=False,
            file_size=p2.stat().st_size,
            file_mtime=p2.stat().st_mtime,
            taken_date="2026-03-01",
            location_name="福建·厦门·虎头山公园",
            location_province="",
            location_city="",
            manual_common_name_cn="普通翠鸟",
        )
    )
    # Imported BirdReport checklist in a second province (河南·新乡市)
    db.upsert_checklist(
        "2025-10-02",
        [
            ChecklistItem(common_name_cn="东方白鹳", count_num=3, count_str="3"),
            ChecklistItem(common_name_cn="黑脸琵鹭", count_num=1, count_str="1"),
        ],
        location_name="黄河故道湿地",
        province="河南",
        city="新乡市",
        source="birdreport",
        external_id="BR20251002",
    )

    tax = TaxonomyMapper()
    merged = build_regional_bird_stats(db, tax, source_mode="all")
    assert merged.lit_province_count == 2
    assert "福建" in merged.provinces
    assert "河南" in merged.provinces
    assert merged.provinces["福建"].species_count == 1
    assert merged.provinces["福建"].photo_count == 1
    assert merged.provinces["河南"].species_count == 2
    assert merged.provinces["河南"].checklist_count == 1
    assert "新乡市" in merged.cities_by_province["河南"]
    # Checklist-only species in 河南 should still borrow the user's global photo cover for 东方白鹳
    henan_cards = {c.common_name_cn: c for c in merged.provinces["河南"].species_cards}
    assert henan_cards["东方白鹳"].cover_photo_id is not None

    # Source filtering: photos-only vs checklists-only
    photos_only = build_regional_bird_stats(db, tax, source_mode="photos")
    assert photos_only.lit_province_count == 1
    assert "福建" in photos_only.provinces and "河南" not in photos_only.provinces

    cl_only = build_regional_bird_stats(db, tax, source_mode="checklists")
    assert cl_only.lit_province_count == 1
    assert "河南" in cl_only.provinces and "福建" not in cl_only.provinces
