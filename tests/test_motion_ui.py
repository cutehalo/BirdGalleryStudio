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
    get_target_frame_interval_ms,
)
from bird_gallery.gui.theme import render_photo_card_from_qimage
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_spring_value_converges_cleanly() -> None:
    for step_dt in (0.008, 0.016, 0.032):
        sp = SpringValue(0.0, stiffness=300.0, damping=24.0)
        sp.set_target(100.0)
        steps = 0
        while sp.step(step_dt) and steps < 500:
            steps += 1
        assert sp.is_settled
        assert abs(sp.value - 100.0) < 0.05


def test_high_fps_motion_invariants(tmp_path: Path) -> None:
    """Verify adaptive frame pacing, opaque FLIP overlay, zero QGraphicsOpacityEffect toast, and Loupe deferral."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    app = _ensure_qapp()
    iv = get_target_frame_interval_ms()
    assert 7 <= iv <= 12

    win = MainWindow(db_path=tmp_path / "fps_opt.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        # GridFlipOverlay must be opaque so Qt never repaints underlying grid cards mid-flight
        assert win._grid_flip_overlay.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        assert win._hero_overlay.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

        # DynamicFloatingToast must not install a software QGraphicsOpacityEffect
        assert win._toast.graphicsEffect() is None

        # LoupeViewWidget transition deferral buffers full-res QImage until hero landing
        win.loupe_widget.set_transition_deferral(True)
        win.loupe_widget._current_path = "virtual_test.jpg"
        win.loupe_widget._request_id = 7
        img = QImage(320, 200, QImage.Format.Format_RGB32)
        img.fill(0xFF336699)
        win.loupe_widget._on_high_res_loaded(7, "virtual_test.jpg", img, 320, 200, False)
        assert win.loupe_widget.canvas._full_qimage is None
        win.loupe_widget.set_transition_deferral(False)
        assert win.loupe_widget.canvas._full_qimage is not None
        assert win.loupe_widget.canvas._full_qimage.width() == 320
        app.processEvents()
    finally:
        win.close()
        app.processEvents()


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


def test_disk_preview_stays_zero_overhead_without_burst_exif_worker(tmp_path: Path) -> None:
    """Opening an un-imported disk folder must stay instant with zero background EXIF burst scanning."""
    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "fresh_disk.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        assert not hasattr(win, "_active_disk_burst_worker")
        assert not hasattr(win, "_maybe_scan_disk_burst_meta")
        app.processEvents()
    finally:
        win.close()
        app.processEvents()
