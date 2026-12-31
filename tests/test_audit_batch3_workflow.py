"""Regression tests for Audit Batch 3: Stealth Share RAW/EXIF/Crop, Command Palette, Clipboard, External Editor, Workers."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.catalog import CatalogService
from bird_gallery.db import GalleryDatabase
from bird_gallery.external_editor import sync_edited_derivatives
from bird_gallery.gui.auto_species_dialog import AutoSpeciesBatchWorker
from bird_gallery.gui.command_palette import build_command_palette_entries
from bird_gallery.gui.focus_dialog import FocusBatchDetectWorker
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.metadata_clipboard import (
    METADATA_FIELD_ALBUMS,
    METADATA_FIELD_TAGS,
    PhotoMetadataPayload,
    apply_photo_metadata_payload,
)
from bird_gallery.models import ExifMetadata, PhotoRecord
from bird_gallery.stealth_share import (
    StealthShareOptions,
    build_sanitized_exif_bytes,
    compute_smart_bird_crop_norm,
    load_source_pil_for_share,
)


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_stealth_share_raw_load_exif_subifd_and_crop_aspect(tmp_path: Path, monkeypatch) -> None:
    # 1. P0 #1: load_source_pil_for_share supports RAW (.arw, .srw) via load_preview_image(full_raw=True)
    called: list[tuple[Path, bool]] = []

    def _fake_load_preview(p: Path, max_edge=None, *, full_raw: bool = False):
        called.append((p, full_raw))
        return Image.new("RGB", (320, 240), (30, 80, 50))

    import bird_gallery.image_io as image_io

    monkeypatch.setattr(image_io, "load_preview_image", _fake_load_preview)
    for ext in (".ARW", ".SRW"):
        raw_p = tmp_path / f"BIRD{ext}"
        raw_p.write_bytes(b"RAW")
        im = load_source_pil_for_share(raw_p)
        assert im.size == (320, 240)
    assert len(called) == 2 and all(fr is True for _, fr in called)

    # 2. P1 #25: build_sanitized_exif_bytes writes optical tags into Exif Sub-IFD (0x8769) & honours strip_gps/strip_serial
    jpg = tmp_path / "OPTICAL.JPG"
    exif = Image.Exif()
    exif[271] = "SONY"
    exif[272] = "ILCE-6700"
    sub = exif.get_ifd(0x8769)
    sub[33434] = 0.001   # ExposureTime
    sub[33437] = 5.6     # FNumber
    sub[34855] = 800     # ISOSpeedRatings
    sub[37386] = 600.0   # FocalLength
    sub[42036] = "FE 200-600mm F5.6-6.3 G OSS"
    sub[42033] = "BODY-SN-123"
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    Image.new("RGB", (200, 150), (40, 90, 60)).save(jpg, "JPEG", exif=exif.tobytes())

    # Default: strip_gps=True, strip_serial=True, keep_safe_exif=True
    b_clean = build_sanitized_exif_bytes(jpg, StealthShareOptions(keep_safe_exif=True, strip_gps=True, strip_serial=True))
    assert b_clean is not None
    out_im = tmp_path / "OUT_CLEAN.JPG"
    Image.new("RGB", (200, 150)).save(out_im, "JPEG", exif=b_clean)
    with Image.open(out_im) as im_chk:
        ex = im_chk.getexif()
        assert ex.get(271) == "SONY" and ex.get(272) == "ILCE-6700"
        out_sub = ex.get_ifd(0x8769)
        assert out_sub.get(34855) == 800
        assert out_sub.get(42036) == "FE 200-600mm F5.6-6.3 G OSS"
        assert 42033 not in out_sub
        assert 34853 not in ex

    # Unchecking strip_gps / strip_serial preserves them
    b_keep = build_sanitized_exif_bytes(jpg, StealthShareOptions(keep_safe_exif=True, strip_gps=False, strip_serial=False))
    assert b_keep is not None
    out_keep = tmp_path / "OUT_KEEP.JPG"
    Image.new("RGB", (200, 150)).save(out_keep, "JPEG", exif=b_keep)
    with Image.open(out_keep) as im_chk2:
        ex2 = im_chk2.getexif()
        assert ex2.get_ifd(0x8769).get(42033) == "BODY-SN-123"
        assert ex2.get_ifd(0x8825).get(1) == "N"

    # 3. P1 #26: compute_smart_bird_crop_norm preserves exact target aspect ratio even when large bird hits edge
    x, y, w, h = compute_smart_bird_crop_norm(1800, 1200, (0.1, 0.1, 0.9, 0.9), target_aspect=3.0 / 4.0)
    actual_ar = (w * 1800.0) / (h * 1200.0)
    assert abs(actual_ar - 0.75) < 0.01


def test_command_palette_location_filter_and_field_guide_guard(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "cp_b3.db"
    db = GalleryDatabase(db_path)
    db.set_setting("welcome_guide_seen", "1")
    img = tmp_path / "photos" / "BIRD.JPG"
    img.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (100, 80), (60, 100, 90)).save(img, "JPEG")

    pid = db.upsert_photo(
        PhotoRecord(
            file_path=str(img),
            folder_path=str(img.parent),
            file_name=img.name,
            file_ext=".jpg",
            file_size=img.stat().st_size,
            file_mtime=img.stat().st_mtime,
            is_raw=False,
            taken_date="2026-05-01",
            location_name="奥森公园",
            manual_common_name_cn="白鹭",
            primary_common_name_cn="白鹭",
            has_bird=True,
        )
    )
    win = MainWindow(db_path=db_path, thumbnail_dir=tmp_path / "thumbs")
    try:
        # P0 #2: Selecting a birding location in Ctrl+K must NOT crash with TypeError(location_name=...)
        entries, _ = build_command_palette_entries(win)
        loc_entries = [e for e in entries if e.category == "location"]
        assert loc_entries
        loc_entries[0].action()
        app.processEvents()
        assert len(win._current_photos) == 1
        assert win._current_photos[0].photo_id == pid

        # P1 #31: In Field Guide view (center_stack == 2), command palette must NOT expose alt_action on hidden selection
        win._switch_center_mode(2, animate_hero=False)
        app.processEvents()
        fg_entries, _ = build_command_palette_entries(win)
        sp_entries = [e for e in fg_entries if e.category == "species"]
        assert sp_entries and all(e.alt_action is None for e in sp_entries)
    finally:
        win.close()
        app.processEvents()


def test_metadata_clipboard_merge_does_not_wipe_when_copied_defs_deleted(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "clip_b3.db")
    p_dst = tmp_path / "D.JPG"
    Image.new("RGB", (64, 48)).save(p_dst, "JPEG")
    dst_id = db.upsert_photo(
        PhotoRecord(
            file_path=str(p_dst), folder_path=str(tmp_path), file_name="D.JPG",
            file_ext=".jpg", file_size=100, file_mtime=1700000000.0, is_raw=False,
        )
    )
    tags = db.list_tag_definitions()
    t_keep = tags[0].tag_id
    alb_keep = db.create_album("保留相册").album_id
    db.apply_tag_changes_to_photos([dst_id], add_tag_ids=[t_keep])
    db.add_photos_to_album(alb_keep, [dst_id])

    # Payload references deleted tag/album IDs in MERGE mode (replace_* = False) -> must NOT wipe target!
    payload = PhotoMetadataPayload(
        source_file_name="OLD.JPG",
        tag_ids=[999991],
        album_ids=[999992],
        selected_fields={METADATA_FIELD_TAGS, METADATA_FIELD_ALBUMS},
        replace_tags=False,
        replace_albums=False,
    )
    apply_photo_metadata_payload(db, [dst_id], payload)
    after = db.get_photo(dst_id)
    assert after is not None
    assert len(after.tags) == 1
    assert after.album_ids == [alb_keep]


def test_external_editor_skips_unindexed_preexisting_and_camera_raw_jpg_sidecar(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "ext_b3.db")
    cat = CatalogService(db=db)
    shoot = tmp_path / "shoot"
    shoot.mkdir()

    raw_p = shoot / "DSC01000.ARW"
    raw_p.write_bytes(b"RAW")
    pre_unindexed = shoot / "DSC01000_OLD.jpg"
    Image.new("RGB", (64, 48)).save(pre_unindexed, "JPEG")

    # 1. Pre-existing unindexed file MUST be skipped when in known_preexisting_paths
    src_rec = PhotoRecord(
        file_path=str(raw_p), folder_path=str(shoot), file_name=raw_p.name,
        file_ext=".arw", file_size=3, file_mtime=raw_p.stat().st_mtime,
        is_raw=True, taken_date="2026-05-01",
        exif=ExifMetadata(taken_at="2026-05-01T08:00:00"),
    )
    src_rec.photo_id = db.upsert_photo(src_rec)
    matches_pre = sync_edited_derivatives(
        cat, [src_rec], known_preexisting_paths={str(pre_unindexed)}
    )
    assert matches_pre == []

    # 2. Manual scan (known_preexisting_paths=None) skips camera-native RAW+JPG sidecar with identical timestamp & mtime
    sidecar_jpg = shoot / "DSC01000.JPG"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2026:05:01 08:00:00"
    Image.new("RGB", (64, 48)).save(sidecar_jpg, "JPEG", exif=exif.tobytes())
    os.utime(sidecar_jpg, (raw_p.stat().st_mtime, raw_p.stat().st_mtime))
    matches_sidecar = sync_edited_derivatives(cat, [src_rec], known_preexisting_paths=None)
    assert all(Path(m.edited_path).name.upper() != "DSC01000.JPG" for m in matches_sidecar)


def test_batch_workers_do_not_emit_finished_after_failed(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    # FocusBatchDetectWorker
    import bird_gallery.gui.focus_dialog as fd

    monkeypatch.setattr(fd, "FocusDetectionEngine", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom_focus")))
    fw = FocusBatchDetectWorker(
        jobs=[], data_dir=tmp_path, model_key="yolo11s-seg", raw_mode="fast",
        sharp_threshold=120.0, blur_threshold=45.0,
    )
    f_failed: list[str] = []
    f_finished: list[tuple] = []
    fw.failed.connect(f_failed.append)
    fw.finished_run.connect(lambda *a: f_finished.append(a))
    fw.run()
    assert f_failed == ["boom_focus"]
    assert f_finished == []

    # AutoSpeciesBatchWorker
    import bird_gallery.gui.auto_species_dialog as asd

    monkeypatch.setattr(asd, "FocusDetectionEngine", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom_ai")))
    aw = AutoSpeciesBatchWorker(
        jobs=[], data_dir=tmp_path, taxonomy=SimpleNamespace(), detector_model_key="yolo11s-seg", region="china"
    )
    a_failed: list[str] = []
    a_finished: list[tuple] = []
    aw.failed.connect(a_failed.append)
    aw.finished_run.connect(lambda *a: a_finished.append(a))
    aw.run()
    assert a_failed == ["boom_ai"]
    assert a_finished == []
