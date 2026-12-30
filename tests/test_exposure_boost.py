"""Tests for non-destructive Quick Exposure & Shadow Boost engine, Loupe overlay, and BirdTrace AI sync."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from bird_gallery.birdtrace_ai import BirdTraceClassifier, BirdTraceInferenceResult
from bird_gallery.exposure_boost import (
    IDENTITY_EXPOSURE,
    ExposureBoostParams,
    apply_exposure_boost_pil,
    apply_exposure_boost_qimage,
    build_exposure_lut,
    estimate_dark_subject_boost_from_pil,
    estimate_dark_subject_boost_from_qimage,
)
from bird_gallery.gui.preview_canvas import LoupePreviewWidget


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_exposure_params_and_lut_monotonic() -> None:
    assert IDENTITY_EXPOSURE.is_identity
    assert IDENTITY_EXPOSURE.short_label() == "原图"

    clamped = ExposureBoostParams(exposure_ev=9.9, shadows=150).clamped()
    assert clamped.exposure_ev == 4.0
    assert clamped.shadows == 100
    assert clamped.short_label() == "+4.0EV · 暗部+100"

    id_lut = build_exposure_lut(IDENTITY_EXPOSURE)
    assert id_lut.shape == (256,)
    assert np.array_equal(id_lut, np.arange(256, dtype=np.uint8))

    boost_lut = build_exposure_lut(ExposureBoostParams(exposure_ev=2.0, shadows=75))
    assert boost_lut.dtype == np.uint8
    assert np.all(np.diff(boost_lut.astype(np.int32)) >= 0)
    assert int(boost_lut[20]) > 100
    assert int(boost_lut[255]) <= 255

    dark_lut = build_exposure_lut(ExposureBoostParams(exposure_ev=-1.5, shadows=0))
    assert np.all(np.diff(dark_lut.astype(np.int32)) >= 0)
    assert int(dark_lut[180]) < 130


def test_apply_exposure_boost_pil_rgb_and_rgba() -> None:
    dark_rgb = Image.new("RGB", (32, 24), (18, 22, 20))
    assert apply_exposure_boost_pil(dark_rgb, IDENTITY_EXPOSURE) is dark_rgb

    lifted = apply_exposure_boost_pil(dark_rgb, ExposureBoostParams(exposure_ev=2.0, shadows=60))
    px = lifted.getpixel((10, 10))
    assert px[0] > 90 and px[1] > 95 and px[2] > 90
    # Original PIL image must remain untouched
    assert dark_rgb.getpixel((10, 10)) == (18, 22, 20)

    dark_rgba = Image.new("RGBA", (16, 16), (20, 20, 20, 137))
    lifted_rgba = apply_exposure_boost_pil(dark_rgba, ExposureBoostParams(exposure_ev=2.0, shadows=50))
    r, g, b, a = lifted_rgba.getpixel((4, 4))
    assert r > 85 and g > 85 and b > 85
    assert a == 137


def test_apply_exposure_boost_qimage_stride_and_formats() -> None:
    _ensure_qapp()
    params = ExposureBoostParams(exposure_ev=2.0, shadows=65)

    # Odd width (13x9) forces non-4-byte-aligned stride padding on Format_RGB888
    img_rgb = QImage(13, 9, QImage.Format.Format_RGB888)
    img_rgb.fill(QColor(18, 24, 30))
    assert apply_exposure_boost_qimage(img_rgb, IDENTITY_EXPOSURE) is img_rgb

    boosted_rgb = apply_exposure_boost_qimage(img_rgb, params)
    assert boosted_rgb.pixelColor(6, 4).red() > 90
    assert boosted_rgb.pixelColor(6, 4).blue() > 110
    # Original QImage untouched
    assert img_rgb.pixelColor(6, 4).red() == 18

    for fmt in (QImage.Format.Format_ARGB32, QImage.Format.Format_RGBA8888):
        img_a = QImage(15, 7, fmt)
        img_a.fill(QColor(22, 20, 16, 145))
        boosted_a = apply_exposure_boost_qimage(img_a, params)
        c = boosted_a.pixelColor(5, 3)
        assert c.red() > 95 and c.green() > 90 and c.blue() > 80
        assert c.alpha() == 145


def test_estimate_dark_subject_boost_cases() -> None:
    _ensure_qapp()

    # 1. Backlit silhouette: bright sky outer ring + very dark center bird
    arr = np.full((120, 120, 3), 235, dtype=np.uint8)
    arr[30:90, 30:90] = 16
    backlit_pil = Image.fromarray(arr, mode="RGB")
    est_backlit = estimate_dark_subject_boost_from_pil(backlit_pil)
    assert est_backlit.shadows >= 55
    assert est_backlit.exposure_ev >= 0.6

    # 2. Uniformly dark canopy photo
    dark_pil = Image.new("RGB", (100, 100), (14, 18, 15))
    est_dark = estimate_dark_subject_boost_from_pil(dark_pil)
    assert est_dark.exposure_ev >= 1.5
    assert est_dark.shadows >= 30

    # 3. Bright frame with a small dark bird inside explicit crop_box_norm
    qimg = QImage(120, 120, QImage.Format.Format_RGB888)
    qimg.fill(QColor(210, 215, 220))
    for y in range(10, 40):
        for x in range(10, 40):
            qimg.setPixelColor(x, y, QColor(12, 14, 16))
    est_crop = estimate_dark_subject_boost_from_qimage(qimg, crop_box_norm=(0.09, 0.09, 0.32, 0.32))
    assert est_crop.exposure_ev >= 1.5
    assert est_crop.shadows >= 30


def test_birdtrace_predict_path_applies_exposure_boost(tmp_path: Path) -> None:
    photo = tmp_path / "dark_bird.jpg"
    Image.new("RGB", (64, 64), (16, 20, 18)).save(photo, quality=95)
    orig_bytes = photo.read_bytes()

    captured_means: list[float] = []

    class _StubClassifier(BirdTraceClassifier):
        def __init__(self) -> None:
            pass

        def predict_pil(self, pil_img: Image.Image, **_kwargs) -> BirdTraceInferenceResult:
            captured_means.append(float(np.asarray(pil_img, dtype=np.float32).mean()))
            return BirdTraceInferenceResult(predictions=[], elapsed_ms=1.0, used_crop=False)

    clf = _StubClassifier()
    clf.predict_path(photo, exposure_boost=None)
    clf.predict_path(photo, exposure_boost=ExposureBoostParams(exposure_ev=2.2, shadows=70))

    assert len(captured_means) == 2
    assert captured_means[1] > captured_means[0] + 60.0
    # Source file on disk strictly untouched
    assert photo.read_bytes() == orig_bytes


def test_loupe_exposure_overlay_workflow(tmp_path: Path) -> None:
    app = _ensure_qapp()
    loupe = LoupePreviewWidget()
    loupe.resize(900, 620)
    loupe.show()
    app.processEvents()

    # Load a dark full-resolution QImage directly
    dark_img = QImage(320, 240, QImage.Format.Format_RGB888)
    dark_img.fill(QColor(18, 20, 22))
    loupe._current_path = str(tmp_path / "p1.jpg")
    loupe._apply_loaded_image(dark_img)
    app.processEvents()

    def _rendered_center_luma() -> int:
        pix = loupe.canvas._pixmap_item.pixmap()
        assert not pix.isNull()
        qi = pix.toImage()
        c = qi.pixelColor(qi.width() // 2, qi.height() // 2)
        return (c.red() + c.green() + c.blue()) // 3

    base_luma = _rendered_center_luma()
    assert base_luma <= 25

    emitted_boosts: list[tuple[ExposureBoostParams, bool]] = []
    ai_clicks: list[bool] = []
    loupe.exposure_boost_changed.connect(lambda p, s: emitted_boosts.append((p, s)))
    loupe.exposure_ai_identify_requested.connect(lambda: ai_clicks.append(True))

    # Open floating panel & apply boost
    assert loupe.toggle_exposure_tool(True) is True
    assert loupe.exposure_overlay.isVisible()

    loupe.set_exposure_boost(ExposureBoostParams(exposure_ev=2.0, shadows=70), open_panel=True)
    app.processEvents()

    boosted_luma = _rendered_center_luma()
    assert boosted_luma > base_luma + 80
    # Original cached QImage must never be mutated
    assert loupe.canvas._full_qimage.pixelColor(10, 10).red() == 18
    assert "+2.0EV" in loupe.btn_exposure_boost.text()
    assert emitted_boosts[-1][0] == ExposureBoostParams(2.0, 70)
    assert emitted_boosts[-1][1] is True

    # Hold-to-compare temporarily bypasses boost, release restores it
    loupe.exposure_overlay.btn_compare.pressed.emit()
    app.processEvents()
    assert _rendered_center_luma() <= 25

    loupe.exposure_overlay.btn_compare.released.emit()
    app.processEvents()
    assert _rendered_center_luma() == boosted_luma

    # AI button visibility & trigger
    loupe.set_ai_identify_available(True)
    assert loupe.exposure_overlay.btn_ai_identify.isVisible()
    loupe.exposure_overlay.btn_ai_identify.click()
    assert ai_clicks == [True]

    # Auto-reset when switching to a new photo if keep_across_photos is OFF
    p2 = tmp_path / "p2.jpg"
    Image.new("RGB", (64, 64), (25, 25, 25)).save(p2)
    loupe.exposure_overlay.set_keep_across_photos(False)
    loupe.display_file_path(p2)
    app.processEvents()
    assert loupe.current_exposure_boost()[0].is_identity

    # Preserve boost across photo switch when keep_across_photos is ON
    loupe.set_exposure_boost(ExposureBoostParams(exposure_ev=1.5, shadows=50))
    loupe.exposure_overlay.set_keep_across_photos(True)
    p3 = tmp_path / "p3.jpg"
    Image.new("RGB", (64, 64), (25, 25, 25)).save(p3)
    loupe.display_file_path(p3)
    app.processEvents()
    assert loupe.current_exposure_boost()[0] == ExposureBoostParams(1.5, 50)

    loupe.release_file_handles()
    loupe.close()


def test_main_window_exposure_tool_palette_ai_sync_and_themes(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from bird_gallery.db import GalleryDatabase
    from bird_gallery.gui.command_palette import build_command_palette_entries
    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.models import ExifMetadata, PhotoRecord

    db_path = tmp_path / "exp_tool.db"
    thumb_dir = tmp_path / "thumbs"
    img_path = tmp_path / "photos" / "DARK_WARBLER.JPG"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (180, 120), (16, 18, 16)).save(img_path, "JPEG", quality=92)

    db = GalleryDatabase(db_path)
    st = img_path.stat()
    db.upsert_photo(
        PhotoRecord(
            file_path=str(img_path),
            folder_path=str(img_path.parent),
            file_name=img_path.name,
            file_ext=".jpg",
            file_size=st.st_size,
            file_mtime=st.st_mtime,
            is_raw=False,
            width=180,
            height=120,
            taken_date="2026-12-29",
            exif=ExifMetadata(taken_at="2026-12-29T07:10:00"),
        )
    )
    db.set_setting("welcome_guide_seen", "1")

    win = MainWindow(db_path, thumb_dir)
    win.show()
    app.processEvents()

    # Select first photo in grid
    assert win.grid_list.count() >= 1
    win.grid_list.item(0).setSelected(True)
    win._on_grid_selection_changed()
    app.processEvents()

    # Toggling exposure tool from Grid switches smoothly to Loupe and opens the overlay
    assert win.center_stack.currentIndex() == 0
    win.toggle_exposure_tool()
    app.processEvents()
    assert win.center_stack.currentIndex() == 1
    assert win.loupe_widget.exposure_overlay.isVisible()

    # Auto-boost lifts dark subject and syncs directly to Inspector AI bird ID state
    win.trigger_auto_exposure_boost()
    app.processEvents()
    cur_params, sync_ai = win.loupe_widget.current_exposure_boost()
    assert not cur_params.is_identity
    assert sync_ai is True
    assert win.inspector._ai_exposure_boost == cur_params
    assert win.inspector._ai_exposure_sync is True

    # Command palette lists exposure actions including dynamic reset entry
    palette_entries, _ = build_command_palette_entries(win)
    ids = {e.entry_id for e in palette_entries}
    assert "act:loupe_exposure_tool" in ids
    assert "act:loupe_exposure_auto" in ids
    assert "act:loupe_exposure_reset" in ids

    # Verify all 4 themes render the floating overlay without errors
    for skin, mode in (("studio", "dark"), ("nordic", "dark"), ("studio", "light"), ("nordic", "light")):
        win.set_ui_theme(skin=skin, mode=mode)
        app.processEvents()

    # Reset restores identity and clears reset command from palette
    win.reset_exposure_boost()
    app.processEvents()
    assert win.loupe_widget.current_exposure_boost()[0].is_identity
    assert win.inspector._ai_exposure_boost is not None and win.inspector._ai_exposure_boost.is_identity
    palette_after, _ = build_command_palette_entries(win)
    ids_after = {e.entry_id for e in palette_after}
    assert "act:loupe_exposure_reset" not in ids_after

    win.loupe_widget.release_file_handles()
    win.close()
    app.processEvents()
