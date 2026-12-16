"""Tests for Song-aesthetic naturalist watermark renderer, batch export, and WatermarkStudioDialog."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.watermark_dialog import WatermarkStudioDialog
from bird_gallery.models import ExifMetadata, FilterQuery, PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper
from bird_gallery.watermark import (
    TEMPLATE_ORDER,
    WATERMARK_TEMPLATES,
    WatermarkOptions,
    batch_export_watermarked_photos,
    export_watermarked_photo,
    format_photo_date_location_line,
    format_photo_exif_line,
    render_watermarked_qimage,
    resolve_photo_species_texts,
)


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_sample_photo_record(path: Path, *, species_cn: str = "普通翠鸟") -> PhotoRecord:
    return PhotoRecord(
        file_path=str(path),
        folder_path=str(path.parent),
        file_name=path.name,
        file_ext=path.suffix.lower(),
        file_size=path.stat().st_size,
        file_mtime=path.stat().st_mtime,
        is_raw=False,
        width=900,
        height=600,
        exif=ExifMetadata(
            taken_at="2026-10-05T07:32:10",
            camera_model="ILCE-7M4",
            lens_model="FE 200-600mm F5.6-6.3 G OSS",
            focal_length_mm=600.0,
            aperture=6.3,
            shutter_speed="1/2000",
            iso=800,
        ),
        taken_date="2026-10-05",
        location_name="深圳湾公园",
        has_bird=True,
        manual_common_name_cn=species_cn,
        species_list=[species_cn],
    )


def test_render_all_four_templates_and_non_destructive_export(tmp_path: Path) -> None:
    _ensure_qapp()
    src_path = tmp_path / "kingfisher.jpg"
    Image.new("RGB", (900, 600), (42, 118, 128)).save(src_path, quality=94)
    orig_bytes = src_path.read_bytes()

    tax = TaxonomyMapper()
    rec = _make_sample_photo_record(src_path, species_cn="普通翠鸟")

    cn, sci = resolve_photo_species_texts(rec, tax)
    assert cn == "普通翠鸟"
    assert sci == "Alcedo atthis"
    assert "ILCE-7M4" in format_photo_exif_line(rec)
    assert "f/6.3" in format_photo_exif_line(rec)
    assert "2026-10-05" in format_photo_date_location_line(rec)
    assert "深圳湾公园" in format_photo_date_location_line(rec)

    src_qimg = QImage(str(src_path))
    assert not src_qimg.isNull()

    for key in TEMPLATE_ORDER:
        opts = WatermarkOptions(
            template_key=key,
            seal_text="鸟羽集",
            photographer="林间客",
        )
        out = render_watermarked_qimage(src_qimg, rec, opts, taxonomy=tax)
        assert not out.isNull()
        tpl = WATERMARK_TEMPLATES[key]
        if tpl.full_bleed_sides:
            assert out.width() == src_qimg.width()
            assert out.height() > src_qimg.height()
        else:
            assert out.width() > src_qimg.width()
            assert out.height() > src_qimg.height()

        # Bottom-right corner matches template background palette
        corner = out.pixelColor(out.width() - 2, out.height() - 2)
        expected = QColor(tpl.bg_hex)
        assert abs(corner.red() - expected.red()) <= 3
        assert abs(corner.green() - expected.green()) <= 3
        assert abs(corner.blue() - expected.blue()) <= 3

    # Export JPG and PNG non-destructively
    out_jpg = export_watermarked_photo(rec, tmp_path / "exports" / "card.jpg", WatermarkOptions(template_key="xuanzhi"), taxonomy=tax)
    out_png = export_watermarked_photo(rec, tmp_path / "exports" / "card.png", WatermarkOptions(template_key="xuanmo", output_format="png"), taxonomy=tax)
    assert out_jpg.is_file() and not QImage(str(out_jpg)).isNull()
    loaded_png = QImage(str(out_png))
    assert out_png.is_file() and not loaded_png.isNull()
    assert loaded_png.width() > src_qimg.width() and loaded_png.height() > src_qimg.height()
    assert src_path.read_bytes() == orig_bytes


def test_batch_export_watermarked_photos_uses_each_photo_metadata(tmp_path: Path) -> None:
    _ensure_qapp()
    p1 = tmp_path / "shot1.jpg"
    p2 = tmp_path / "shot2.jpg"
    Image.new("RGB", (800, 540), (60, 120, 140)).save(p1, quality=92)
    Image.new("RGB", (800, 540), (140, 110, 75)).save(p2, quality=92)

    recs = [
        _make_sample_photo_record(p1, species_cn="普通翠鸟"),
        _make_sample_photo_record(p2, species_cn="黑脸琵鹭"),
    ]
    tax = TaxonomyMapper()
    progress_log: list[tuple[int, int]] = []
    exported, errors = batch_export_watermarked_photos(
        recs,
        tmp_path / "batch_out",
        WatermarkOptions(template_key="qingci", max_output_edge=1600),
        taxonomy=tax,
        on_progress=lambda cur, tot, _m: progress_log.append((cur, tot)),
    )
    assert not errors
    assert len(exported) == 2
    names = {p.name for p in exported}
    assert any("普通翠鸟" in n for n in names)
    assert any("黑脸琵鹭" in n for n in names)
    assert progress_log[-1] == (2, 2)


def test_gui_watermark_studio_dialog_preview_templates_and_prefs_persistence(tmp_path: Path) -> None:
    app = _ensure_qapp()
    photos_dir = tmp_path / "birds"
    photos_dir.mkdir()
    Image.new("RGB", (640, 420), (50, 130, 115)).save(photos_dir / "bird_1.jpg", quality=92)
    Image.new("RGB", (640, 420), (130, 95, 70)).save(photos_dir / "bird_2.jpg", quality=92)

    db_path = tmp_path / "wm_gui.db"
    thumb_dir = tmp_path / "thumbs"
    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)

    assert hasattr(win, "act_watermark_export")
    assert win.act_watermark_export in win.menu_create_export.actions()

    win.catalog.import_folder(photos_dir, default_location="福田红树林")
    photos = win.db.query_photos(FilterQuery())
    assert len(photos) == 2
    win.catalog.assign_species([photos[0].photo_id], "普通翠鸟")
    win.catalog.assign_species([photos[1].photo_id], "黑脸琵鹭")
    photos = win.db.query_photos(FilterQuery())

    dlg = WatermarkStudioDialog(win, photos, win.db, win.taxonomy)
    app.processEvents()
    assert dlg._last_rendered_qimg is not None and not dlg._last_rendered_qimg.isNull()
    assert dlg.btn_export_all.isHidden() is False
    assert dlg.edit_title.text() in ("普通翠鸟", "黑脸琵鹭")

    # Switch template & customize seal, then save preferences on close
    dlg._template_buttons["xuanmo"].click()
    dlg.edit_seal.setText("翠影")
    dlg.edit_photographer.setText("观鸟笔记")
    dlg._render_live_preview()
    app.processEvents()
    assert dlg.current_options().template_key == "xuanmo"
    dlg.close()

    # Reopen and confirm preferences persisted cleanly
    dlg2 = WatermarkStudioDialog(win, photos, win.db, win.taxonomy)
    app.processEvents()
    assert dlg2.current_options().template_key == "xuanmo"
    assert dlg2.edit_seal.text() == "翠影"
    assert dlg2.edit_photographer.text() == "观鸟笔记"
    dlg2.close()

    win.close()
    app.processEvents()
