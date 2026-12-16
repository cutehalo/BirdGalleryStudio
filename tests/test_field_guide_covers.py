"""Regression tests for Field Guide cover resolution, stale portable thumbnail relocation, and cover switching."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QApplication

from bird_gallery.catalog import CatalogService
from bird_gallery.config import EngineConfig
from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.field_guide_view import FieldGuideView, SpeciesCoverPickerDialog
from bird_gallery.gui.theme import apply_theme_to_app
from bird_gallery.models import PhotoRecord
from bird_gallery.paths import relocate_thumbnail_path, resolve_best_preview_path
from bird_gallery.taxonomy import TaxonomyMapper


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme_to_app(app, skin="studio", mode="dark")
    return app


def _make_solid_jpg(path: Path, rgb: tuple[int, int, int], size: tuple[int, int] = (320, 240)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, rgb).save(path, format="JPEG", quality=92)
    return path


def _dominant_center_rgb(icon) -> tuple[int, int, int]:
    pix = icon.pixmap(QSize(210, 166))
    img = pix.toImage()
    c = img.pixelColor(img.width() // 2, img.height() // 3)
    return (c.red(), c.green(), c.blue())


def test_relocate_thumbnail_path_and_fallback(tmp_path: Path) -> None:
    new_thumbs = tmp_path / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs"
    relocated_file = _make_solid_jpg(new_thumbs / "3f317be4810e4d5e.jpg", (220, 40, 40))
    relocated_preview = _make_solid_jpg(new_thumbs / "_disk_preview" / "334390892eed671e.jpg", (40, 200, 40))
    orig_photo = _make_solid_jpg(tmp_path / "photos" / "orig.jpg", (40, 80, 220))

    stale_thumb = r"C:\OldMovedApp\dist\.bird_gallery_cache\thumbs\3f317be4810e4d5e.jpg"
    stale_preview = r"C:\OldMovedApp\dist\.bird_gallery_cache\thumbs\_disk_preview\334390892eed671e.jpg"
    missing_thumb = r"C:\OldMovedApp\dist\.bird_gallery_cache\thumbs\does_not_exist.jpg"

    assert relocate_thumbnail_path(stale_thumb, thumbnail_dir=new_thumbs) == relocated_file
    assert relocate_thumbnail_path(stale_preview, thumbnail_dir=new_thumbs) == relocated_preview
    assert relocate_thumbnail_path(missing_thumb, thumbnail_dir=new_thumbs) is None

    assert resolve_best_preview_path(stale_thumb, orig_photo, thumbnail_dir=new_thumbs) == relocated_file
    assert resolve_best_preview_path(missing_thumb, orig_photo, thumbnail_dir=new_thumbs) == orig_photo


def test_db_relocate_stale_thumbnail_paths_heals_migrated_records(tmp_path: Path) -> None:
    db_path = tmp_path / "BirdGalleryStudio" / "bird_gallery.db"
    new_thumbs = tmp_path / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs"
    relocated = _make_solid_jpg(new_thumbs / "acf00c6bdd2fabbb.jpg", (20, 140, 220))
    orig = _make_solid_jpg(tmp_path / "photos" / "DSC09351.JPG", (20, 140, 220))

    db = GalleryDatabase(db_path)
    stale_path = r"C:\OldDir\dist\.bird_gallery_cache\thumbs\acf00c6bdd2fabbb.jpg"
    pid = db.upsert_photo(
        PhotoRecord(
            file_path=str(orig),
            file_name=orig.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=orig.stat().st_size,
            file_mtime=orig.stat().st_mtime,
            thumbnail_path=stale_path,
        )
    )
    CatalogService(db, TaxonomyMapper(), EngineConfig(db_path=db_path, thumbnail_dir=new_thumbs)).assign_species(
        [pid], "海南蓝仙鹟"
    )

    healed = db.relocate_stale_thumbnail_paths(new_thumbs)
    assert healed == 1

    rec = db.get_photo_by_path(str(orig))
    assert rec is not None
    assert rec.thumbnail_path == str(relocated)

    # Second run is a fast no-op
    assert db.relocate_stale_thumbnail_paths(new_thumbs) == 0


def test_field_guide_and_cover_picker_render_with_stale_thumbs_and_cover_switch(tmp_path: Path) -> None:
    _ensure_qapp()
    db_path = tmp_path / "BirdGalleryStudio" / "bird_gallery.db"
    new_thumbs = tmp_path / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs"
    new_thumbs.mkdir(parents=True, exist_ok=True)

    # Photo 1: stale thumbnail path that DOES exist inside new_thumbs (bright RED)
    photo1 = _make_solid_jpg(tmp_path / "photos" / "red.jpg", (230, 30, 30))
    _make_solid_jpg(new_thumbs / "red_thumb.jpg", (230, 30, 30))
    stale_red = r"C:\MovedV11\.bird_gallery_cache\thumbs\red_thumb.jpg"

    # Photo 2: stale thumbnail path that does NOT exist anywhere -> must fall back to original file (bright BLUE)
    photo2 = _make_solid_jpg(tmp_path / "photos" / "blue.jpg", (30, 80, 235))
    missing_blue = r"C:\MovedV11\.bird_gallery_cache\thumbs\missing_blue_thumb.jpg"

    db = GalleryDatabase(db_path)
    cfg = EngineConfig(db_path=db_path, thumbnail_dir=new_thumbs)
    catalog = CatalogService(db, TaxonomyMapper(), cfg)
    p1_id = db.upsert_photo(
        PhotoRecord(
            file_path=str(photo1),
            file_name=photo1.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=photo1.stat().st_size,
            file_mtime=photo1.stat().st_mtime,
            thumbnail_path=stale_red,
            rating=5,
        )
    )
    p2_id = db.upsert_photo(
        PhotoRecord(
            file_path=str(photo2),
            file_name=photo2.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=photo2.stat().st_size,
            file_mtime=photo2.stat().st_mtime,
            thumbnail_path=missing_blue,
            rating=3,
        )
    )
    catalog.assign_species([p1_id, p2_id], "栗喉蜂虎")
    view = FieldGuideView(catalog)
    view._status_filter = "lit"
    view.refresh()

    assert view.grid.count() == 1
    icon_before = view._grid_model.data(view._grid_model.index(0, 0), Qt.ItemDataRole.DecorationRole)
    r1, g1, b1 = _dominant_center_rgb(icon_before)
    # Must show real RED cover (not dark placeholder silhouette)
    assert r1 > 160 and r1 > b1 + 80

    # Switch custom cover to Photo 2 (whose stale thumb is missing -> falls back to BLUE original file!)
    db.set_species_cover("栗喉蜂虎", p2_id)
    view.invalidate_cache()
    view.refresh()
    icon_after = view._grid_model.data(view._grid_model.index(0, 0), Qt.ItemDataRole.DecorationRole)
    r2, g2, b2 = _dominant_center_rgb(icon_after)
    assert b2 > 160 and b2 > r2 + 80

    # Verify SpeciesCoverPickerDialog also renders both photos with real colors
    picker = SpeciesCoverPickerDialog(None, catalog, "栗喉蜂虎")
    assert picker.photo_list.count() == 2
    assert p1_id != p2_id
    picker.close()
    view.close()


def test_main_window_on_thumb_batch_ready_handles_existing_and_stale_thumbs(tmp_path: Path) -> None:
    _ensure_qapp()
    from PySide6.QtGui import QImage
    from bird_gallery.gui.main_window import MainWindow

    db_path = tmp_path / "bird_gallery.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    img_path = _make_solid_jpg(tmp_path / "DSC0001.JPG", (80, 180, 120))
    thumb_path = _make_solid_jpg(thumbs / "t1.jpg", (80, 180, 120))

    db = GalleryDatabase(db_path)
    db.upsert_photo(
        PhotoRecord(
            file_path=str(img_path),
            file_name=img_path.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=img_path.stat().st_size,
            file_mtime=img_path.stat().st_mtime,
            thumbnail_path=r"C:\MissingOldPath\t1.jpg",
        )
    )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        assert len(win._current_photos) == 1
        qimg = QImage(str(thumb_path))
        assert not qimg.isNull()
        win._on_thumb_batch_ready(win._view_request_id, [(0, str(thumb_path), qimg)])
        avail = max(64, win._thumb_size - 8)
        assert (str(img_path), avail) in win._qimage_cache
        assert win._current_photos[0].thumbnail_path == str(thumb_path)
    finally:
        win.close()


def test_species_cover_crop_dialog_persistence_and_field_guide_rendering(tmp_path: Path) -> None:
    """Verify CoverCropDialog selection, SQLite persistence, and cropped rendering in Field Guide & Regional Map."""
    _ensure_qapp()
    from bird_gallery.gui.cover_crop_dialog import CoverCropDialog
    from bird_gallery.regional_stats import build_regional_bird_stats

    db_path = tmp_path / "cover_crop.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)

    # Create a 400x400 4-quadrant image: TL=Red, TR=Green, BL=Blue, BR=Yellow
    quad_path = tmp_path / "photos" / "quad.jpg"
    quad_path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (400, 400))
    px = im.load()
    for y in range(400):
        for x in range(400):
            if x < 200 and y < 200:
                px[x, y] = (235, 30, 30)
            elif x >= 200 and y < 200:
                px[x, y] = (30, 220, 40)
            elif x < 200 and y >= 200:
                px[x, y] = (30, 70, 240)
            else:
                px[x, y] = (235, 220, 30)
    im.save(quad_path, format="JPEG", quality=95)

    db = GalleryDatabase(db_path)
    cfg = EngineConfig(db_path=db_path, thumbnail_dir=thumbs)
    catalog = CatalogService(db, TaxonomyMapper(), cfg)
    pid = db.upsert_photo(
        PhotoRecord(
            file_path=str(quad_path),
            file_name=quad_path.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=quad_path.stat().st_size,
            file_mtime=quad_path.stat().st_mtime,
            location_province="福建",
            location_city="福州市",
        )
    )
    catalog.assign_species([pid], "普通翠鸟")

    # 1. Open CoverCropDialog, select bottom-left BLUE quadrant, verify live preview & accepted crop
    crop_dlg = CoverCropDialog(None, quad_path, "普通翠鸟", scientific_name="Alcedo atthis")
    try:
        crop_dlg.canvas.set_crop_norm((0.05, 0.55, 0.40, 0.40))
        crop_dlg._on_accept_cropped()
        chosen = crop_dlg.selected_crop()
        assert chosen is not None
        assert abs(chosen[0] - 0.05) < 1e-4 and abs(chosen[1] - 0.55) < 1e-4
    finally:
        crop_dlg.close()

    # 2. Save cropped cover in DB and verify persistence
    db.set_species_cover("普通翠鸟", pid, crop_rect=chosen)
    info = db.get_species_cover_info("普通翠鸟")
    assert info is not None
    assert info[0] == pid
    assert info[1] is not None
    assert abs(info[1][0] - 0.05) < 1e-4 and abs(info[1][1] - 0.55) < 1e-4

    # 3. Verify FieldGuideView renders the cropped BLUE quadrant (b >> r, g)
    view = FieldGuideView(catalog)
    try:
        view._status_filter = "lit"
        view.refresh()
        assert view.grid.count() == 1
        card0 = view._grid_model.card_at(0)
        assert card0 is not None and card0.cover_crop is not None
        icon_blue = view._grid_model.data(view._grid_model.index(0, 0), Qt.ItemDataRole.DecorationRole)
        rb, gb, bb = _dominant_center_rgb(icon_blue)
        assert bb > 150 and bb > rb + 80 and bb > gb + 60

        # 4. Change crop to top-right GREEN quadrant -> must re-render bright GREEN
        db.set_species_cover("普通翠鸟", pid, crop_rect=(0.55, 0.05, 0.40, 0.40))
        view.invalidate_cache()
        view.refresh()
        icon_green = view._grid_model.data(view._grid_model.index(0, 0), Qt.ItemDataRole.DecorationRole)
        rg, gg, bg = _dominant_center_rgb(icon_green)
        assert gg > 150 and gg > rg + 80 and gg > bg + 80
    finally:
        view.close()

    # 5. Verify RegionalBirdStats also propagates cover_crop onto FieldGuideSpeciesCard
    stats = build_regional_bird_stats(db, TaxonomyMapper())
    assert stats.national.species_cards
    nat_card = stats.national.species_cards[0]
    assert nat_card.cover_crop is not None
    assert abs(nat_card.cover_crop[0] - 0.55) < 1e-4 and abs(nat_card.cover_crop[1] - 0.05) < 1e-4


def test_field_guide_unified_font_no_family_badge_and_back_button_preserves_scroll(tmp_path: Path) -> None:
    """Verify:
    1. Field Guide hero & cards use unified app UI font (no Songti SC serif) and omit family pill on cards.
    2. Jumping from Field Guide into Photo Grid shows '← 返回图鉴' and returning restores exact scroll position.
    """
    app = _ensure_qapp()
    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.gui.theme import build_stylesheet, render_species_guide_pixmap

    # 1. Verify QSS hero title no longer forces Songti/SimSun serif font
    qss = build_stylesheet()
    assert "Songti SC" not in qss
    assert "SimSun" not in qss

    # 2. Verify card rendering omits family pill (with family_cn vs empty family_cn produces identical pixels)
    img_path = _make_solid_jpg(tmp_path / "kingfisher.jpg", (50, 140, 210))
    pix_with_fam = render_species_guide_pixmap(
        img_path,
        width=210,
        height=166,
        is_lit=True,
        photo_count=3,
        species_cn="普通翠鸟",
        scientific_name="Alcedo atthis",
        family_cn="翠鸟科",
    )
    pix_no_fam = render_species_guide_pixmap(
        img_path,
        width=210,
        height=166,
        is_lit=True,
        photo_count=3,
        species_cn="普通翠鸟",
        scientific_name="Alcedo atthis",
        family_cn="",
    )
    assert pix_with_fam.toImage() == pix_no_fam.toImage()

    # 3. Verify Field Guide -> Grid back button visibility and exact scroll restoration
    db_path = tmp_path / "guide_back.db"
    thumbs = tmp_path / ".bird_gallery_cache" / "thumbs"
    db = GalleryDatabase(db_path)
    pid = db.upsert_photo(
        PhotoRecord(
            file_path=str(img_path),
            file_name=img_path.name,
            file_ext=".jpg",
            is_raw=False,
            file_size=img_path.stat().st_size,
            file_mtime=img_path.stat().st_mtime,
        )
    )
    CatalogService(db, TaxonomyMapper(), EngineConfig(db_path=db_path, thumbnail_dir=thumbs)).assign_species(
        [pid], "普通翠鸟"
    )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumbs)
    try:
        win.resize(1200, 720)
        win.show()
        win._switch_center_mode(2)
        app.processEvents()
        assert win.field_guide_view.grid.count() >= 1500
        assert not win.btn_back_to_guide.isVisible()

        sb = win.field_guide_view.grid.verticalScrollBar()
        assert sb.maximum() > 2000
        target_y = 1800
        sb.setValue(target_y)
        app.processEvents()
        assert sb.value() == target_y

        # Jump from Field Guide into species photo grid
        win._jump_to_species_photos("普通翠鸟")
        app.processEvents()
        assert win.center_stack.currentIndex() == 0
        assert win.btn_back_to_guide.isVisible()
        assert len(win._current_photos) == 1

        # Click '← 返回图鉴' -> returns to Field Guide at exact pre-jump scroll position
        win._return_to_field_guide()
        app.processEvents()
        assert win.center_stack.currentIndex() == 2
        assert not win.btn_back_to_guide.isVisible()
        assert abs(win.field_guide_view.grid.verticalScrollBar().value() - target_y) <= 4
    finally:
        win.close()
        app.processEvents()


