"""Tests for birding footprint analytics, annual lifer computation, 1080x1920 poster rendering, and GUI dialog."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from bird_gallery.footprint_report import (
    POSTER_THEME_ORDER,
    build_birding_report,
    export_annual_report_poster,
    render_annual_report_poster,
)
from bird_gallery.gui.footprint_report_dialog import FootprintReportDialog
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.models import ChecklistItem, FilterQuery


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _seed_multi_year_gallery(win: MainWindow, photos_dir: Path) -> None:
    photos_dir.mkdir(exist_ok=True)
    specs = [
        ("kf_2025.jpg", "2025-04-12", "2025-04-12T06:15:00", "广东", "深圳市", "深圳湾公园", "普通翠鸟", "ILCE-7M4", 600.0),
        ("sp_2026.jpg", "2026-03-18", "2026-03-18T05:50:00", "广东", "深圳市", "深圳湾公园", "黑脸琵鹭", "ILCE-7M4", 600.0),
        ("kf_2026.jpg", "2026-05-02", "2026-05-02T17:45:00", "云南", "德宏州", "盈江石梯村", "普通翠鸟", "ILCE-7M4", 600.0),
        ("tr_2026.jpg", "2026-05-02", "2026-05-02T09:10:00", "云南", "德宏州", "盈江石梯村", "红腹角雉", "ILCE-7M4", 400.0),
    ]
    for fname, *_rest in specs:
        Image.new("RGB", (640, 420), (48, 125, 118)).save(photos_dir / fname, quality=92)

    win.catalog.import_folder(photos_dir)
    by_name = {Path(p.file_path).name: p for p in win.db.query_photos(FilterQuery())}

    with win.db.connect() as conn:
        for fname, d, ts, prov, city, spot, _sp, cam, fmm in specs:
            pid = by_name[fname].photo_id
            conn.execute(
                """
                UPDATE photos
                SET taken_date = ?, taken_at = ?, location_province = ?, location_city = ?,
                    location_name = ?, camera_model = ?, focal_length_mm = ?
                WHERE id = ?
                """,
                (d, ts, prov, city, spot, cam, fmm, pid),
            )

    for fname, *_mid, sp, _cam, _fmm in specs:
        win.catalog.assign_species([by_name[fname].photo_id], sp)

    # Also add a 2026 checklist in Beijing with a checklist-only species
    win.db.upsert_checklist(
        obs_date="2026-10-08",
        items=[
            ChecklistItem(common_name_cn="黑脸琵鹭", scientific_name="Platalea minor", count_num=2),
            ChecklistItem(common_name_cn="红喉歌鸲", scientific_name="Calliope calliope", count_num=1),
        ],
        location_name="奥林匹克森林公园",
        province="北京",
        city="朝阳区",
    )


def test_build_birding_report_footprints_lifers_and_exif(tmp_path: Path) -> None:
    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "fp.db", thumbnail_dir=tmp_path / "thumbs")
    _seed_multi_year_gallery(win, tmp_path / "photos")

    # All-time report
    rep_all = build_birding_report(win.db, year=None)
    assert rep_all.available_years == ["2026", "2025"]
    assert rep_all.total_species == 4  # 普通翠鸟, 黑脸琵鹭, 红腹角雉, 红喉歌鸲
    assert rep_all.photographed_species == 3
    assert rep_all.new_lifers == 4
    assert rep_all.provinces_count == 3  # 广东, 云南, 北京
    assert rep_all.spots_count == 3
    assert rep_all.favorite_camera == "ILCE-7M4"
    assert rep_all.favorite_focal_mm == "600mm"
    assert rep_all.earliest_time == "05:50"
    assert rep_all.latest_time == "17:45"
    assert "2026-05-02" in rep_all.busiest_day_summary

    # 2026 Annual report: 普通翠鸟 was first seen in 2025 -> NOT a 2026 lifer!
    # 2026 lifers = 黑脸琵鹭, 红腹角雉, 红喉歌鸲 (3 new lifers out of 4 species seen in 2026)
    rep_2026 = build_birding_report(win.db, year="2026")
    assert rep_2026.total_species == 4
    assert rep_2026.new_lifers == 3
    assert rep_2026.total_photos == 3
    assert rep_2026.total_checklists == 1
    assert rep_2026.provinces_count == 3
    assert rep_2026.monthly[4].species_count == 2  # May (month=5 -> index 4) has 普通翠鸟 + 红腹角雉

    # Render all 4 poster themes and export PNG + JPG
    for tk in POSTER_THEME_ORDER:
        poster = render_annual_report_poster(
            rep_2026,
            theme_key=tk,
            author_name="山野观鸟客",
            seal_text="鸟羽集",
        )
        assert not poster.isNull()
        assert poster.width() == 1080 and poster.height() == 1920

    out_png = export_annual_report_poster(rep_2026, tmp_path / "out" / "report_2026.png", theme_key="xuanzhi")
    out_jpg = export_annual_report_poster(rep_2026, tmp_path / "out" / "report_2026.jpg", theme_key="songyan")
    assert out_png.is_file() and QImage(str(out_png)).size().width() == 1080
    assert out_jpg.is_file() and QImage(str(out_jpg)).size().height() == 1920

    win.close()
    app.processEvents()


def test_gui_footprint_report_dialog_and_menu_integration(tmp_path: Path) -> None:
    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "fp_gui.db", thumbnail_dir=tmp_path / "thumbs")
    _seed_multi_year_gallery(win, tmp_path / "photos")

    # Menu wiring inside '工具箱 ▾ -> 🎨 导出与创作'
    assert hasattr(win, "act_footprint_report")
    assert win.act_footprint_report in win.menu_create_export.actions()

    dlg = FootprintReportDialog(win, win.db)
    app.processEvents()

    assert dlg.prov_list.count() == 3
    assert dlg.species_list.count() >= 1
    assert dlg.combo_year.count() == 3  # 全部生涯 + 2026 + 2025

    # Verify tile_loaded callback caches tiles into TileCacheManager so map tiles actually render
    fake_tile = QImage(256, 256, QImage.Format.Format_ARGB32_Premultiplied)
    fake_tile.fill(0xFF448866)
    dlg.map_widget._on_tile_loaded("gaode_vec", 4, 12, 6, fake_tile)
    assert dlg.map_widget._tile_mgr.get_cached_only("gaode_vec", 4, 12, 6) is not None

    # Verify high-zoom (z=14) GCJ-02 dragging moves in the exact expected direction without drift/reversal
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    dlg.map_widget.focus_on(22.523, 113.996, zoom=14)
    lat0, lng0 = dlg.map_widget._center_lat, dlg.map_widget._center_lng
    ev_press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(200, 200),
        QPointF(200, 200),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dlg.map_widget.mousePressEvent(ev_press)
    # Drag right (+40px) and down (+40px) -> map moves right/down, so center moves West (smaller lng) and North (larger lat)
    for step in (10, 20, 30, 40):
        ev_move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(200 + step, 200 + step),
            QPointF(200 + step, 200 + step),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dlg.map_widget.mouseMoveEvent(ev_move)
    ev_rel = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(240, 240),
        QPointF(240, 240),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dlg.map_widget.mouseReleaseEvent(ev_rel)
    assert dlg.map_widget._center_lng < lng0
    assert dlg.map_widget._center_lat > lat0
    assert abs(dlg.map_widget._center_lng - lng0) < 0.01
    assert abs(dlg.map_widget._center_lat - lat0) < 0.01

    # Switch to 2026 year & Poster tab
    idx_2026 = dlg.combo_year.findData("2026")
    assert idx_2026 >= 0
    dlg.combo_year.setCurrentIndex(idx_2026)
    dlg.tabs.setCurrentIndex(1)
    dlg._poster_theme_btns["qingci"].click()
    dlg.edit_author.setText("观鸟行者")
    dlg.edit_seal.setText("翠影")
    dlg._render_poster_preview()
    app.processEvents()

    assert dlg._last_poster_qimg is not None
    assert dlg._last_poster_qimg.width() == 1080
    assert "年度加新 3 种" in dlg.lbl_kpi_summary.text()
    dlg.close()

    # Reopen and confirm poster preferences persisted cleanly
    dlg2 = FootprintReportDialog(win, win.db)
    app.processEvents()
    assert dlg2._selected_poster_theme_key() == "qingci"
    assert dlg2.edit_author.text() == "观鸟行者"
    assert dlg2.edit_seal.text() == "翠影"
    dlg2.close()

    win.close()
    app.processEvents()
