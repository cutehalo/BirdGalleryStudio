"""Tests for the isolated UI beautification build (vector icons, borderless grid, zen mode, plaque, guide)."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from bird_gallery.db import GalleryDatabase
from bird_gallery.models import ExifMetadata, PhotoRecord

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_ui_beautification_controls_icons_zen_plaque_and_guide(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from bird_gallery.gui.icons import get_svg_icon
    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.gui.theme import render_species_guide_pixmap

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "ui_beautify.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    # Vector icons render cleanly without null pixmaps
    for icon_name in ("import_folder", "toolbox", "grid", "loupe", "book", "theme", "sidebar_toggle", "crop_fill"):
        ic = get_svg_icon(icon_name, size=16)
        assert not ic.isNull()

    img_p = img_dir / "DSC09999.JPG"
    Image.new("RGB", (120, 80), color=(40, 120, 160)).save(img_p, format="JPEG", quality=85)
    db = GalleryDatabase(db_path)
    db.upsert_photo(
        PhotoRecord(
            file_path=str(img_p),
            folder_path=str(img_dir),
            file_name=img_p.name,
            file_ext=".jpg",
            file_size=img_p.stat().st_size,
            file_mtime=img_p.stat().st_mtime,
            is_raw=False,
            width=120,
            height=80,
            taken_date="2026-11-20",
            has_bird=True,
            manual_common_name_cn="普通翠鸟",
            burst_exif_scanned=True,
            exif=ExifMetadata(
                camera_make="SONY",
                camera_model="ILCE-6700",
                lens_model="FE 200-600mm F5.6-6.3 G OSS",
                focal_length_mm=600.0,
                aperture=6.3,
                shutter_speed="1/2000",
                iso=1600,
                taken_at="2026-11-20T08:15:30",
            ),
        )
    )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        # Borderless gallery & hide-filename toggles removed: always show full-frame & visible filenames
        assert not hasattr(win, "btn_crop_mode")
        assert not hasattr(win, "btn_caption_mode")
        assert not hasattr(win, "set_grid_crop_fill")
        assert not hasattr(win, "set_grid_show_filenames")
        assert win.grid_list.item(0).text() == "DSC09999.JPG"

        # Optical EXIF plaque displays individual monospaced metric pills
        assert win.inspector.lbl_exif_focal.text() == "600mm"
        assert win.inspector.lbl_exif_ap.text() == "f/6.3"
        assert win.inspector.lbl_exif_shutter.text() == "1/2000s"
        assert win.inspector.lbl_exif_iso.text() == "ISO 1600"

        # Zen mode collapses & restores both sidebars
        win.toggle_zen_mode()
        assert win._zen_mode_active is True
        assert win.navigator.isHidden() is True
        assert win.inspector.isHidden() is True
        win.toggle_zen_mode()
        assert win._zen_mode_active is False
        assert win.navigator.isHidden() is False
        assert win.inspector.isHidden() is False

        # Museum Specimen Field Guide card renders at 2x HiDPI with exact logical size
        lit_pix = render_species_guide_pixmap(
            img_p,
            width=210,
            height=166,
            is_lit=True,
            photo_count=5,
            species_cn="普通翠鸟",
            scientific_name="Alcedo atthis",
            family_cn="翠鸟科",
        )
        logical_sz = lit_pix.deviceIndependentSize()
        assert round(logical_sz.width()) == 210 and round(logical_sz.height()) == 166
        assert lit_pix.devicePixelRatio() >= 1.0
        win._switch_center_mode(2)
        assert "目" in win.field_guide_view.lbl_kpi_orders.text()
    finally:
        win.close()
        app.processEvents()
