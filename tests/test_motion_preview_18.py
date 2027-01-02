"""Automated regression tests for all 18 preview branch motion effects in BirdGalleryStudio."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QProgressBar, QTableWidget

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.motion_preview_18 import (
    MOTION_18_FLAGS,
    CameraReticleCropController,
    ElasticMarqueeGridController,
    FluidTableRowTracker,
    LiquidToggleButton,
    LiquidToggleCheckBox,
    MorphingButtonStateController,
    RadialCompletionRingWidget,
    SmartMorphingTooltipController,
    SmoothTreeBranchController,
    set_odometer_label_text,
    trigger_gentle_shake,
)
from bird_gallery.gui.table_utils import configure_modern_table
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_all_16_preview_motion_effects_wired_and_stable(tmp_path: Path) -> None:
    app = _ensure_qapp()
    assert len(MOTION_18_FLAGS) == 16
    assert "09_darkroom_crossfade" not in MOTION_18_FLAGS
    assert "41_skeleton_shimmer" not in MOTION_18_FLAGS

    win = MainWindow(db_path=tmp_path / "m18.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        photos_dir = tmp_path / "photos"
        photos_dir.mkdir(parents=True, exist_ok=True)
        for i in range(6):
            p = photos_dir / f"IMG_{i:03d}.JPG"
            Image.new("RGB", (120, 90), (40 + i * 20, 95, 130)).save(p, format="JPEG")
            win.db.upsert_photo(
                PhotoRecord(
                    file_path=str(p),
                    file_name=p.name,
                    folder_path=str(photos_dir),
                    file_ext=".jpg",
                    file_size=p.stat().st_size,
                    file_mtime=p.stat().st_mtime,
                    is_raw=False,
                    width=120,
                    height=90,
                    taken_date="2026-12-17",
                    thumbnail_path=str(p),
                )
            )
        win.resize(1240, 760)
        win.show()
        win.refresh_all()
        app.processEvents()

        # #04 Elastic Marquee + PERSISTENT checkmark badge on selected cards (never disappears after pop-in!)
        assert isinstance(win._elastic_marquee_ctrl, ElasticMarqueeGridController)
        win.grid_list.select_rows_batch([0, 1], clear_first=True)
        app.processEvents()
        for _ in range(400):
            if not win._elastic_marquee_ctrl._timer.isActive():
                break
            win._elastic_marquee_ctrl._tick()
        assert not win._elastic_marquee_ctrl._timer.isActive()
        assert win._elastic_marquee_ctrl._overlay.isVisible() is True
        win._elastic_marquee_ctrl._overlay.repaint()
        win.grid_list.clearSelection()
        app.processEvents()
        for _ in range(300):
            if not win._elastic_marquee_ctrl._timer.isActive():
                break
            win._elastic_marquee_ctrl._tick()
        assert not win._elastic_marquee_ctrl._timer.isActive()
        assert win._elastic_marquee_ctrl._overlay.isVisible() is False

        # #09 removed cleanly; #14 AI camera reticle stays active on Loupe canvas
        assert not hasattr(win.loupe_widget.canvas, "_crossfade_ctrl")
        assert isinstance(win.loupe_widget.canvas._crop_reticle_ctrl, CameraReticleCropController)
        win.loupe_widget.canvas._crop_reticle_ctrl.trigger_lock_pulse()
        win.loupe_widget.canvas._crop_reticle_ctrl._tick()

        # #21 Smooth tree branch chevron rotation on both Catalog & Disk trees
        assert isinstance(getattr(win.navigator.tree, "_smooth_branch_ctrl", None), SmoothTreeBranchController)
        assert isinstance(getattr(win.navigator.fs_tree, "_smooth_branch_ctrl", None), SmoothTreeBranchController)

        # #22 Fluid table row hover tracker installed automatically via configure_modern_table
        tbl = QTableWidget(3, 2, win)
        configure_modern_table(tbl, column_types=("text", "number"))
        assert isinstance(getattr(tbl, "_fluid_row_tracker", None), FluidTableRowTracker)

        # #25 Global dialog pop + #31 animated checkmarks + #42 fluid ribbon progress installed on QApplication
        assert getattr(app, "_global_dialog_spring_filter", None) is not None
        assert getattr(app, "_global_checkmark_filter", None) is not None
        assert getattr(app, "_global_fluid_progress_filter", None) is not None

        # #30 Liquid toggle switch (Settings & Exposure overlay)
        tog = LiquidToggleButton(initial=True)
        assert tog.text() == "✓ 已开启"
        tog.click()
        assert tog.text() == "已关闭"
        tog.repaint()
        assert isinstance(win.loupe_widget.exposure_overlay.chk_sync_ai, LiquidToggleCheckBox)

        # #33 Morphing async button state
        assert isinstance(win._import_btn_morph, MorphingButtonStateController)
        win._import_btn_morph.set_loading("导入中…")
        win._import_btn_morph._tick()
        win._import_btn_morph.set_success("✓ 完成")
        win._import_btn_morph._tick()
        win._import_btn_morph.reset()

        # #36 Gentle shake feedback on invalid input
        ed = QLineEdit(win)
        ed.show()
        trigger_gentle_shake(ed)
        ov = getattr(ed, "_gentle_shake_overlay", None)
        assert ov is not None
        ov._tick()

        # #38 Sonner depth-stacking toasts (preserves DynamicFloatingToast & zero QGraphicsOpacityEffect)
        assert win._toast.graphicsEffect() is None
        win._toast.show_message("通知 1")
        win._toast.show_message("通知 2")
        assert len(win._toast._sonner_history) >= 1
        win._toast._tick_motion()

        # #40 Spring Floating Action Dock
        assert hasattr(win.selection_dock, "_spring_prog")

        # #41 Skeleton shimmer cleanly removed
        assert not hasattr(win, "_grid_shimmer_ctrl")
        assert not hasattr(win.field_guide_view, "_cover_shimmer_ctrl")

        # #42 Fluid ribbon progress bar overlay
        pb = QProgressBar(win)
        pb.setRange(0, 100)
        pb.show()
        pb.setValue(50)
        app.processEvents()
        pb.setValue(100)
        app.processEvents()

        # #43 Smart morphing toolbar tooltips
        assert isinstance(win._smart_tooltip_ctrl, SmartMorphingTooltipController)
        win._smart_tooltip_ctrl._show_for_button(win.btn_import)
        win._smart_tooltip_ctrl._tick()
        win._smart_tooltip_ctrl._hide_bubble()

        # #44 Rolling odometer label preserves .text() cleanly
        set_odometer_label_text(win.lbl_view_count, "共 12 张")
        assert win.lbl_view_count.text() == "共 12 张"

        # #46 Spring species scrubber
        assert hasattr(win.species_scrubber, "_badge_y_spring")

        # #47 Radial completion ring in Regional Map View
        ring = win.field_guide_view.regional_view.region_completion_ring
        assert isinstance(ring, RadialCompletionRingWidget)
        ring.set_progress(0.42, animate=False)
        ring.repaint()
        app.processEvents()
    finally:
        win.close()
        app.processEvents()
