"""Regression tests for session-only Grid & Loupe Dual-Evidence Focus Detection."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.focus_eval import (
    BirdFocusTarget,
    FocusEvalResult,
    QuickExifInfo,
    VERDICT_MARGINAL,
    VERDICT_OUT_OF_FOCUS,
    VERDICT_SHARP,
    bind_result_to_path,
    norm_photo_key,
    plan_paired_focus_jobs,
    reclassify_result,
)
from bird_gallery.gui.theme import apply_theme_to_app, render_photo_card_from_qimage
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme_to_app(app, skin="studio", mode="dark")
    return app


def _make_dummy_result(path: Path, score: float, verdict: str, label: str, *, stolen: bool = False) -> FocusEvalResult:
    bird = BirdFocusTarget(
        bbox_norm=(0.25, 0.20, 0.75, 0.80),
        detect_conf=0.88,
        sharpness_score=score,
        acutance_score=score,
        energy_score=score,
        noise_sigma=1.1,
        motion_ratio=0.82,
        crop_px_size=(400, 360),
        peak_patch_norm=(0.35, 0.28, 0.55, 0.48),
        contour_norm=[(0.30, 0.25), (0.70, 0.25), (0.70, 0.75), (0.30, 0.75)],
        af_on_mask=(not stolen),
        af_on_bbox=(not stolen),
        af_edge_dist=0.0 if not stolen else 0.12,
    )
    return FocusEvalResult(
        file_path=str(path),
        file_name=path.name,
        verdict=verdict,
        verdict_label=label,
        reason=f"测试原因 ({score:.1f})",
        overall_score=score,
        bird_sharpness=score,
        af_point_sharpness=78.0 if stolen else None,
        focus_stolen=stolen,
        af_status="stolen" if stolen else "hit_mask",
        af_info=None,
        exif=QuickExifInfo(camera_model="ILCE-6700", iso=800, shutter_speed="1/1000"),
        primary_bird=bird,
        all_birds=[bird],
        image_size=(600, 400),
    )


def test_plan_paired_focus_jobs_merges_same_stem_jpg_and_raw(tmp_path: Path) -> None:
    jpg = tmp_path / "DSC08702.JPG"
    arw = tmp_path / "DSC08702.ARW"
    solo = tmp_path / "DSC08715.ARW"
    for p in (jpg, arw, solo):
        p.write_bytes(b"stub")

    jobs_fast = plan_paired_focus_jobs([str(arw), str(jpg), str(solo)], raw_mode="fast")
    assert len(jobs_fast) == 2
    pair_job = jobs_fast[0]
    assert Path(pair_job.primary_path) == jpg
    assert Path(pair_job.af_fallback_path or "") == arw
    assert {norm_photo_key(b) for b in pair_job.bound_paths} == {norm_photo_key(jpg), norm_photo_key(arw)}

    jobs_acc = plan_paired_focus_jobs([str(jpg), str(arw)], raw_mode="accurate")
    assert len(jobs_acc) == 1
    assert Path(jobs_acc[0].primary_path) == arw
    assert Path(jobs_acc[0].af_fallback_path or "") == jpg

    base_res = _make_dummy_result(jpg, 82.0, VERDICT_SHARP, "确认合焦")
    bound = bind_result_to_path(base_res, arw)
    assert bound.file_name == "DSC08702.ARW"
    assert bound.verdict == VERDICT_SHARP
    assert bound.bird_sharpness == 82.0


def test_photo_card_renders_distinct_green_yellow_red_borders(tmp_path: Path) -> None:
    _ensure_qapp()
    from PySide6.QtGui import QImage

    img = QImage(160, 120, QImage.Format.Format_RGB32)
    img.fill(0xFF404040)

    def _top_border_rgb(verdict: str, badge: str) -> tuple[int, int, int]:
        pix = render_photo_card_from_qimage(
            img,
            box_size=180,
            focus_verdict=verdict,
            focus_badge=badge,
        )
        qim = pix.toImage()
        c = qim.pixelColor(90, 2)  # Top border center of card_rect (y=2.0)
        return (c.red(), c.green(), c.blue())

    rgb_g = _top_border_rgb(VERDICT_SHARP, "合焦 85")
    rgb_y = _top_border_rgb(VERDICT_MARGINAL, "临界 52")
    rgb_r = _top_border_rgb(VERDICT_OUT_OF_FOCUS, "脱焦 28")

    # Green border is green-dominant, yellow is high R+G, red is red-dominant
    assert rgb_g[1] > rgb_g[0] and rgb_g[1] > 140
    assert rgb_y[0] > 180 and rgb_y[1] > 140 and rgb_y[2] < 100
    assert rgb_r[0] > rgb_r[1] + 50 and rgb_r[0] > 180


def test_mainwindow_grid_filter_loupe_overlay_toggle_and_ephemeral_cleanup(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from bird_gallery.gui.main_window import MainWindow

    db_path = tmp_path / "focus_ephemeral.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    db = GalleryDatabase(db_path)
    p_sharp = img_dir / "A_SHARP.JPG"
    p_marg = img_dir / "B_MARG.JPG"
    p_oof = img_dir / "C_OOF.JPG"
    p_oof_raw = img_dir / "C_OOF.ARW"
    for idx, p in enumerate((p_sharp, p_marg, p_oof, p_oof_raw)):
        Image.new("RGB", (320, 240), (40 + idx * 30, 100, 120)).save(p, format="JPEG")
        db.upsert_photo(
            PhotoRecord(
                file_path=str(p),
                folder_path=str(img_dir),
                file_name=p.name,
                file_ext=p.suffix.lower(),
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                is_raw=(p.suffix.lower() == ".arw"),
                width=320,
                height=240,
                taken_date="2026-12-25",
                burst_exif_scanned=True,
            )
        )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        win.resize(1200, 740)
        win.show()
        app.processEvents()

        assert win.btn_focus_detect.isVisible()
        assert not win.focus_filter_bar.isVisible()
        assert len(win._current_photos) == 4

        # Inject paired session results (simulating worker emission for 1 sharp, 1 marginal, 1 paired JPG+RAW OOF)
        r_s = _make_dummy_result(p_sharp, 82.0, VERDICT_SHARP, "确认合焦")
        r_m = _make_dummy_result(p_marg, 52.0, VERDICT_MARGINAL, "临界 / 略柔")
        r_o = _make_dummy_result(p_oof, 31.0, VERDICT_OUT_OF_FOCUS, "跑焦（被抢焦）", stolen=True)
        r_o_raw = bind_result_to_path(r_o, p_oof_raw)

        win._on_focus_pair_ready(
            {
                norm_photo_key(p_sharp): r_s,
                norm_photo_key(p_marg): r_m,
                norm_photo_key(p_oof): r_o,
                norm_photo_key(p_oof_raw): r_o_raw,
            }
        )
        app.processEvents()

        # Filter bar automatically appears in Grid mode with exact counts
        assert win.focus_filter_bar.isVisible()
        assert "1" in win.btn_focus_filter_sharp.text()
        assert "1" in win.btn_focus_filter_marginal.text()
        assert "2" in win.btn_focus_filter_oof.text()  # Both C_OOF.JPG and C_OOF.ARW bound!

        # Test Green / Yellow / Red filtering
        win._set_focus_filter(VERDICT_SHARP)
        app.processEvents()
        assert [p.file_name for p in win._current_photos] == ["A_SHARP.JPG"]

        win._set_focus_filter(VERDICT_MARGINAL)
        app.processEvents()
        assert [p.file_name for p in win._current_photos] == ["B_MARG.JPG"]

        win._set_focus_filter(VERDICT_OUT_OF_FOCUS)
        app.processEvents()
        assert {p.file_name for p in win._current_photos} == {"C_OOF.JPG", "C_OOF.ARW"}

        # Threshold reclassification works instantaneously without re-running detector
        reclassify_result(r_m, sharp_threshold=50.0, blur_threshold=40.0)
        assert r_m.verdict == VERDICT_SHARP

        # Reset filter to All & switch to Loupe -> verify detection overlay toggle ON/OFF
        win._set_focus_filter("all")
        win._switch_center_mode(1)
        app.processEvents()
        assert not win.btn_focus_detect.isVisible()
        assert not win.focus_filter_bar.isVisible()
        assert win.loupe_widget.btn_toggle_focus_overlay.isChecked() is True
        assert win.loupe_widget.canvas._focus_eval_result is not None

        # Toggle camera AF focus-point switch directly on Loupe top bar -> syncs with MainWindow setting
        assert win.loupe_widget.btn_toggle_focus_points.isChecked() is False
        win.loupe_widget.btn_toggle_focus_points.setChecked(True)
        app.processEvents()
        assert win._show_focus_point is True
        assert "开" in win.loupe_widget.btn_toggle_focus_points.text()
        win.set_show_focus_point_enabled(False)
        app.processEvents()
        assert win.loupe_widget.btn_toggle_focus_points.isChecked() is False

        # Toggle overlay OFF -> hides all vector items & HUD immediately
        win.loupe_widget.btn_toggle_focus_overlay.setChecked(False)
        app.processEvents()
        assert not win.loupe_widget.canvas._eval_bbox_item.isVisible()
        assert not win.loupe_widget.canvas._eval_mask_item.isVisible()
        assert not win.loupe_widget.canvas._eval_hud.isVisible()
    finally:
        win.close()
        app.processEvents()

    # Ephemeral guarantee: reopening MainWindow on the same DB has ZERO persisted focus state!
    win2 = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        win2.show()
        app.processEvents()
        assert len(win2._focus_results) == 0
        assert not win2.focus_filter_bar.isVisible()
    finally:
        win2.close()
        app.processEvents()
