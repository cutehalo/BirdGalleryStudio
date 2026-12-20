"""Automated regression tests for integrated PySide6 UI motion effects in Bird Gallery Studio."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.motion import (
    DynamicFloatingToast,
    GridFlipOverlay,
    RippleGridDelegate,
    SidebarRowBloomController,
    SpringSegmentedCapsuleFrame,
    SpringValue,
)
from bird_gallery.gui.theme import render_photo_card_from_qimage
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_spring_value_converges_cleanly() -> None:
    sp = SpringValue(0.0, stiffness=300.0, damping=24.0)
    sp.set_target(100.0)
    steps = 0
    while sp.step(0.016) and steps < 300:
        steps += 1
    assert sp.is_settled
    assert abs(sp.value - 100.0) < 0.01


def test_motion_effects_integrated_in_main_window(tmp_path: Path) -> None:
    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "motion.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        photos_dir = tmp_path / "photos"
        photos_dir.mkdir(parents=True, exist_ok=True)
        p = photos_dir / "DSC02001.JPG"
        Image.new("RGB", (96, 64), (45, 110, 125)).save(p, format="JPEG")
        rec = PhotoRecord(
            file_path=str(p),
            file_name=p.name,
            folder_path=str(photos_dir),
            file_ext=".jpg",
            file_size=p.stat().st_size,
            file_mtime=p.stat().st_mtime,
            is_raw=False,
            width=96,
            height=64,
            taken_date="2026-12-17",
            thumbnail_path=str(p),
        )
        win.db.upsert_photo(rec)

        win.resize(1280, 780)
        win.show()
        win.refresh_all()
        app.processEvents()

        # Removed effects (grid lift 3, old cross-row sidebar overlay, lifer overlay 8) are cleanly absent
        assert not hasattr(win, "_grid_motion_delegate")
        assert not hasattr(win, "_lifer_overlay")
        assert getattr(win.navigator.tree, "_fluid_sidebar_overlay", None) is None

        # Effect 5 (Redesigned): self-contained row ink-wash bloom + icon pop on BOTH Catalog & Disk trees
        cat_bloom = getattr(win.navigator.tree, "_row_bloom_ctrl", None)
        disk_bloom = getattr(win.navigator.fs_tree, "_row_bloom_ctrl", None)
        assert isinstance(cat_bloom, SidebarRowBloomController)
        assert isinstance(disk_bloom, SidebarRowBloomController)
        if win.navigator.tree.topLevelItemCount() > 0:
            first_idx = win.navigator.tree.indexFromItem(win.navigator.tree.topLevelItem(0))
            cat_bloom.trigger_index(first_idx, click_x_in_vp=42.0)
            cat_bloom._tick()
            win.navigator.tree.viewport().repaint()

        # Effect 1: Spring Sliding Segmented Capsule
        assert isinstance(win._mode_capsule, SpringSegmentedCapsuleFrame)
        assert win._mode_capsule.property("springCapsule") is True
        win.btn_mode_guide.click()
        app.processEvents()
        win._mode_capsule._tick()
        win._mode_capsule.repaint()
        win.btn_mode_grid.click()
        app.processEvents()

        # Effect 2: Tactile button porcelain sweep & ripple overlay
        ov = getattr(win.btn_import, "_tactile_motion_overlay", None)
        assert ov is not None
        ov._sweeping = True
        ov._sweep_pos = 0.45
        ov._ripples.append([24.0, 14.0, 0.3, 0.7])
        ov.repaint()

        # Effect 6: DynamicFloatingToast (message + progress shimmer)
        assert isinstance(win._toast, DynamicFloatingToast)
        win._toast.show_progress("正在离线 AI 识鸟…", 0.55)
        win._toast._tick_motion()
        win._toast.repaint()
        win._toast.show_message("✓ 已归档入仓 1 张照片")
        win._toast._tick_motion()
        assert win._toast.isVisible()

        # Effect 4 (Flush-height inset burst stack + hover scrub progress bar, zero gray overlay on photo!)
        from PySide6.QtGui import QImage

        vivid_img = QImage(160, 120, QImage.Format.Format_RGB32)
        vivid_img.fill(0xFFE05020)
        pix_single = render_photo_card_from_qimage(vivid_img, box_size=176, burst_collapsed=False)
        pix_burst = render_photo_card_from_qimage(
            vivid_img,
            box_size=176,
            burst_collapsed=True,
            burst_badge="预览 2/3",
            scrub_index=1,
            scrub_total=3,
        )
        pix_mega = render_photo_card_from_qimage(
            vivid_img,
            box_size=176,
            burst_collapsed=True,
            burst_badge="预览 64/128",
            burst_total=128,
            scrub_index=63,
            scrub_total=128,
        )
        assert pix_single.size() == pix_burst.size() == pix_mega.size()
        assert pix_single.toImage().pixelColor(88, 88) == pix_burst.toImage().pixelColor(88, 88)
        assert pix_single.toImage().pixelColor(88, 88) == pix_mega.toImage().pixelColor(88, 88)
        assert win.grid_list.viewport().hasMouseTracking()

        # Removed Loupe physics (Proposal 1) is cleanly absent
        assert not hasattr(win.loupe_widget.canvas, "_phys_timer")
        assert not hasattr(win.loupe_widget.canvas, "_slide_overlay")

        # Proposal 2: Grid FLIP spatial reflow overlay (preserves card plates)
        assert isinstance(win._grid_flip_overlay, GridFlipOverlay)
        snap = win._grid_flip_overlay.capture_visible_snapshot(win._current_photos)
        assert isinstance(snap, dict)
        win._grid_flip_overlay.cancel()

        # New Proposal 3: Field Guide & Regional Map diagonal ripple entrance delegates
        assert isinstance(win.field_guide_view._ripple_delegate, RippleGridDelegate)
        assert isinstance(win.field_guide_view.regional_view._ripple_delegate, RippleGridDelegate)
        win.field_guide_view._ripple_delegate.trigger_ripple()
        win.field_guide_view._ripple_delegate._tick()
        win.field_guide_view._ripple_delegate.stop()
        app.processEvents()
    finally:
        win.close()
        app.processEvents()


def test_disk_preview_unimported_folder_auto_stacks_bursts(tmp_path: Path) -> None:
    """Fresh DB + un-imported disk folder must auto-extract EXIF & stack burst shots in Disk Browser."""
    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "fresh_disk.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        burst_dir = tmp_path / "unimported_burst"
        burst_dir.mkdir(parents=True, exist_ok=True)
        for idx, subsec in enumerate(("100", "350", "620"), start=1):
            p = burst_dir / f"DSC0900{idx}.JPG"
            img = Image.new("RGB", (64, 48), (40 + idx * 20, 110, 140))
            exif = img.getexif()
            exif[0x010F] = "SONY"
            exif[0x0110] = "ILCE-7M4"
            exif[0x0132] = "2026:12:20 08:15:10"
            exif_ifd = exif.get_ifd(0x8769)
            exif_ifd[0x9003] = "2026:12:20 08:15:10"
            exif_ifd[0x9291] = subsec
            img.save(p, format="JPEG", exif=exif)

        win.show()
        win.set_stack_bursts_enabled(True)
        win._on_disk_folder_preview(str(burst_dir))

        # Wait cleanly for DiskFolderScanWorker + DiskBurstMetaWorker to finish
        for _ in range(120):
            app.processEvents()
            scan_busy = win._active_scan_worker is not None and win._active_scan_worker.isRunning()
            burst_busy = win._active_disk_burst_worker is not None and win._active_disk_burst_worker.isRunning()
            if win._raw_disk_records and not scan_busy and not burst_busy:
                if len(win._current_stacks) == 1 and win._current_stacks[0].is_burst_stack:
                    break
            QApplication.processEvents()
            import time

            time.sleep(0.02)

        assert len(win._raw_disk_records) == 3
        assert len(win._current_stacks) == 1
        assert win._current_stacks[0].is_burst_stack
        assert win._current_stacks[0].burst_count == 3
    finally:
        win.close()
        app.processEvents()
