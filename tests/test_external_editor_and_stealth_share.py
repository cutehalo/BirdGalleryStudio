"""Regression tests for Feature #1 (External Editor Round-Trip & Auto-Inherit)
and Feature #6 (Bird-Safe Stealth Share, Manual Crop, GPS Strip & Xiaohongshu/WeChat Preview).
"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.external_editor import (
    ExternalEditorConfig,
    is_edited_derivative_candidate,
    load_external_editors,
    save_external_editors,
)
from bird_gallery.gui.stealth_share_dialog import StealthShareDialog
from bird_gallery.gui.theme import apply_theme_to_app, render_photo_card_from_qimage
from bird_gallery.models import PhotoRecord
from bird_gallery.stealth_share import StealthShareOptions, export_stealth_share_photo


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme_to_app(app, skin="studio", mode="dark")
    return app


def test_external_editor_derivative_sync_and_full_metadata_inheritance(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from bird_gallery.gui.main_window import MainWindow

    db_path = tmp_path / "ext_edit.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "shoot"
    img_dir.mkdir()

    raw_src = img_dir / "DSC08702.ARW"
    Image.new("RGB", (600, 400), (48, 112, 92)).save(raw_src, format="JPEG", quality=90)

    # Stem matching sanity checks
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC08702_DxO.jpg") is True
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC08702-Enhanced-NR.jpg") is True
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC08702.jpg") is True
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC08702_精修.png") is True
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC087029_DxO.jpg") is False
    assert is_edited_derivative_candidate(raw_src, img_dir / "DSC08702.ARW") is False

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        # Configure a custom external editor and verify SettingsDialog exposes it cleanly
        fake_exe = tmp_path / "DxO_PureRAW.exe"
        fake_exe.write_bytes(b"MZ")
        save_external_editors(
            win.db,
            [ExternalEditorConfig(editor_id="dxo", name="DxO PureRAW", executable_path=str(fake_exe), is_default=True)],
        )
        loaded = load_external_editors(win.db)
        assert len(loaded) == 1 and loaded[0].name == "DxO PureRAW"

        dlg_set = win.create_settings_dialog()
        assert "DxO PureRAW" in dlg_set.combo_external_editors.currentText()
        assert dlg_set.btn_ext_auto_sync.isChecked() is True
        dlg_set.close()

        # Index source RAW with 2 co-occurring species, location, date, rating, pick, tag, and custom album
        src_id = win.db.upsert_photo(
            PhotoRecord(
                file_path=str(raw_src),
                folder_path=str(img_dir),
                file_name=raw_src.name,
                file_ext=".arw",
                file_size=raw_src.stat().st_size,
                file_mtime=raw_src.stat().st_mtime,
                is_raw=True,
                width=600,
                height=400,
                taken_date="2026-12-26",
                location_province="广东",
                location_city="深圳市",
                location_name="深圳湾公园",
                rating=5,
                pick_flag=1,
                notes="清晨逆光",
                burst_exif_scanned=True,
            )
        )
        win.catalog.assign_species([src_id], "普通翠鸟")
        win.catalog.add_species([src_id], ["白鹭"])
        tags = win.db.list_tag_definitions(include_usage=False)
        assert tags
        win.db.apply_tag_changes_to_photos([src_id], add_tag_ids=[tags[0].tag_id])
        alb = win.db.create_album("年度十佳")
        win.db.add_photos_to_album(alb.album_id, [src_id])

        # Simulate external editor exporting a stripped edited JPG in the same folder
        edited_jpg = img_dir / "DSC08702_DxO.jpg"
        Image.new("RGB", (600, 400), (62, 136, 118)).save(edited_jpg, format="JPEG", quality=92)

        src_rec = win.db.get_photo(src_id, include_detections=False)
        assert src_rec is not None
        synced = win.sync_edited_derivatives_now(sources=[src_rec], silent_if_none=False)
        assert synced == 1

        ed_rec = win.db.get_photo_by_path(str(edited_jpg))
        assert ed_rec is not None and ed_rec.photo_id is not None
        assert ed_rec.photo_id in win._edited_to_source_ids
        assert win._edited_to_source_ids[ed_rec.photo_id] == src_id

        # Verify full metadata inheritance!
        assert set(ed_rec.all_species_cn) == {"普通翠鸟", "白鹭"}
        assert ed_rec.taken_date == "2026-12-26"
        assert ed_rec.location_name == "深圳湾公园"
        assert ed_rec.location_province == "广东"
        assert ed_rec.location_city == "深圳市"
        assert ed_rec.rating == 5
        assert ed_rec.pick_flag == 1
        assert tags[0].tag_id in win.db.get_tag_ids_for_photos([ed_rec.photo_id]).get(ed_rec.photo_id, set())
        assert any(a.album_id == alb.album_id for a in win.db.list_albums() if a.photo_count >= 2)

        # Verify card renderer cleanly renders the '精修' badge without errors
        from PySide6.QtGui import QImage

        qim = QImage(160, 120, QImage.Format.Format_RGB32)
        qim.fill(0xFF334455)
        card_pm = render_photo_card_from_qimage(qim, box_size=180, is_edited=True)
        assert not card_pm.isNull()
    finally:
        win.close()
        app.processEvents()


def test_stealth_share_gps_strip_manual_crop_and_social_preview_dialog(tmp_path: Path) -> None:
    app = _ensure_qapp()
    img_dir = tmp_path / "sensitive"
    img_dir.mkdir()

    # Build a JPEG containing sensitive GPSInfo (0x8825), BodySerialNumber (0xA431), MakerNote (0x927C),
    # AND safe optical EXIF (Make=SONY, Model=ILCE-6700)
    src_paths: list[Path] = []
    photos: list[PhotoRecord] = []
    for idx in range(4):
        p = img_dir / f"DSC0900{idx+1}.JPG"
        im = Image.new("RGB", (1800, 1200), (35 + idx * 30, 110 + idx * 15, 95))
        exif = Image.Exif()
        exif[271] = "SONY"
        exif[272] = "ILCE-6700"
        exif[34853] = {1: "N", 2: (22.0, 31.0, 45.0)}  # GPSInfo (0x8825) - MUST BE STRIPPED!
        exif[37500] = b"SECRET_MAKERNOTE_GPS_DATA"     # MakerNote (0x927C) - MUST BE STRIPPED!
        exif[42033] = "SN-99887766"                    # BodySerialNumber (0xA431) - MUST BE STRIPPED!
        im.save(p, format="JPEG", quality=92, exif=exif.tobytes())
        src_paths.append(p)
        photos.append(
            PhotoRecord(
                file_path=str(p),
                folder_path=str(img_dir),
                file_name=p.name,
                file_ext=".jpg",
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                is_raw=False,
                width=1800,
                height=1200,
                taken_date="2026-12-26",
                manual_common_name_cn="仙八色鸫",
                manual_scientific_name="Pitta nympha",
            )
        )

    # 1. Verify direct backend export strips ALL GPS/serial/MakerNote while keeping safe optical EXIF
    out_single = tmp_path / "out" / "clean_xhs.jpg"
    opts = StealthShareOptions(
        preset_key="xiaohongshu",
        crop_norm=(0.15, 0.0, 0.5, 1.0),  # 900x1200 = exact 3:4
        max_long_edge=1200,
        sharpen_amount=30,
        brightness=8,
        contrast=6,
        saturation=5,
        strip_gps=True,
        strip_serial=True,
        keep_safe_exif=True,
        convert_srgb=True,
        signature_text="@观鸟手记",
    )
    saved_p, (ow, oh), nbytes, _q = export_stealth_share_photo(src_paths[0], out_single, opts)
    assert saved_p.exists() and nbytes > 5000
    assert (ow, oh) == (900, 1200)

    with Image.open(saved_p) as check_im:
        out_exif = check_im.getexif()
        assert 34853 not in out_exif  # GPSInfo 100% GONE
        assert 37500 not in out_exif  # MakerNote 100% GONE
        assert 42033 not in out_exif  # BodySerialNumber 100% GONE
        assert out_exif.get(271) == "SONY"
        assert out_exif.get(272) == "ILCE-6700"
        assert "icc_profile" in check_im.info  # Standard sRGB profile embedded

    # 2. Verify interactive StealthShareDialog (manual crop + Xiaohongshu Detail/Discovery + WeChat 2x2 grid + batch export)
    dlg = StealthShareDialog(
        None,
        photos,
        existing_bird_boxes={str(src_paths[0]).lower(): ((0.35, 0.25, 0.65, 0.72), 0.91)},
    )
    try:
        dlg.resize(1280, 810)
        dlg.show()
        app.processEvents()

        # Default preset is Xiaohongshu 3:4
        assert dlg.preset_buttons["xiaohongshu"].isChecked()
        assert dlg.btn_prev_xhs.isChecked()
        assert dlg.social_preview._platform == "xiaohongshu"

        # Manual crop update propagates live
        dlg.crop_canvas.set_crop_norm((0.1, 0.05, 0.6, 0.85), emit=True)
        dlg._recompute_active_preview()
        app.processEvents()
        assert dlg._per_photo_crops[0] == (0.1, 0.05, 0.6, 0.85)

        # Toggle Xiaohongshu Discovery 2-column cover & WeChat Moments 2x2 1:1 grid preview
        dlg._switch_xhs_submode("discovery")
        app.processEvents()
        assert dlg.social_preview._xhs_submode == "discovery"

        dlg._switch_social_preview("wechat_moments")
        app.processEvents()
        assert dlg.social_preview._platform == "wechat_moments"

        # Smart bird auto-frame works cleanly
        dlg._auto_frame_bird()
        app.processEvents()

        # Batch export all 4 photos cleanly with zero GPS leakage
        batch_out = tmp_path / "batch_export"
        exported = dlg.export_to_directory(batch_out, interactive=False)
        assert len(exported) == 4
        for ep in exported:
            assert ep.exists()
            with Image.open(ep) as im_chk:
                assert 34853 not in im_chk.getexif()
    finally:
        dlg.close()
        app.processEvents()
