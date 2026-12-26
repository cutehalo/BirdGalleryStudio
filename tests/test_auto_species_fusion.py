"""Regression tests for fused Bird-Body + BirdTrace Auto Species ID & Loupe session replay."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.birdtrace_ai import BirdTraceInferenceResult, BirdTracePrediction
from bird_gallery.db import GalleryDatabase
from bird_gallery.focus_eval import norm_photo_key
from bird_gallery.gui.auto_species_dialog import (
    AutoSpeciesReviewDialog,
    SessionAutoSpeciesEntry,
    bind_species_entry_to_path,
)
from bird_gallery.gui.theme import apply_theme_to_app
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme_to_app(app, skin="studio", mode="dark")
    return app


def _make_pred(rank: int, cn: str, sci: str, conf: float) -> BirdTracePrediction:
    return BirdTracePrediction(
        rank=rank,
        class_index=rank,
        raw_species_name=sci,
        common_name_cn=cn,
        scientific_name=sci,
        common_name_en=sci,
        order_cn="佛法僧目",
        family_cn="翠鸟科",
        in_china=True,
        confidence=conf,
        matched_taxonomy=True,
        in_selected_region=True,
        region_badge="中国",
    )


def test_auto_species_review_probability_screening_confirm_and_loupe_replay(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from bird_gallery.gui.main_window import MainWindow

    db_path = tmp_path / "fusion.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    # Fake installed BirdTrace files so Inspector shows its AI card in Loupe
    bt_dir = tmp_path / ".bird_gallery_cache" / "models" / "birdtrace_fastvit_ma36"
    bt_dir.mkdir(parents=True, exist_ok=True)
    (bt_dir / "model.onnx").write_bytes(b"0" * 1_100_000)
    (bt_dir / "classes.json").write_text('[{"index": 0, "species_name": "Common_Kingfisher"}]', encoding="utf-8")

    db = GalleryDatabase(db_path)
    p_hi_jpg = img_dir / "DSC0001.JPG"
    p_hi_raw = img_dir / "DSC0001.ARW"
    p_mid = img_dir / "DSC0002.JPG"
    p_low = img_dir / "DSC0003.JPG"
    for p in (p_hi_jpg, p_hi_raw, p_mid, p_low):
        Image.new("RGB", (320, 240), (60, 120, 100)).save(p, format="JPEG")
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
                taken_date="2026-12-26",
                burst_exif_scanned=True,
            )
        )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        win.resize(1240, 760)
        win.show()
        app.processEvents()

        assert win.btn_auto_species_id.isVisible()

        # Simulate fused bird-body + BirdTrace results across 3 probability tiers + RAW+JPG binding
        inf_hi = BirdTraceInferenceResult(
            predictions=[
                _make_pred(1, "普通翠鸟", "Alcedo atthis", 0.93),
                _make_pred(2, "蓝耳翠鸟", "Alcedo meninting", 0.05),
            ],
            elapsed_ms=88.0,
            used_crop=True,
            region_label="全国",
        )
        e_hi = SessionAutoSpeciesEntry(
            file_path=str(p_hi_jpg),
            file_name=p_hi_jpg.name,
            inference=inf_hi,
            bird_bbox_norm=(0.2, 0.2, 0.7, 0.8),
            detect_conf=0.91,
            used_bird_box=True,
            bound_paths=(str(p_hi_jpg), str(p_hi_raw)),
        )
        e_mid = SessionAutoSpeciesEntry(
            file_path=str(p_mid),
            file_name=p_mid.name,
            inference=BirdTraceInferenceResult(
                predictions=[_make_pred(1, "戴胜", "Upupa epops", 0.64)],
                elapsed_ms=92.0,
                used_crop=True,
                region_label="全国",
            ),
            bird_bbox_norm=(0.3, 0.2, 0.7, 0.7),
            detect_conf=0.80,
            used_bird_box=True,
            bound_paths=(str(p_mid),),
        )
        e_low = SessionAutoSpeciesEntry(
            file_path=str(p_low),
            file_name=p_low.name,
            inference=BirdTraceInferenceResult(
                predictions=[_make_pred(1, "凤头鹰", "Lophospiza trivirgata", 0.28)],
                elapsed_ms=95.0,
                used_crop=False,
                region_label="全国",
            ),
            bird_bbox_norm=None,
            detect_conf=0.0,
            used_bird_box=False,
            bound_paths=(str(p_low),),
        )

        # Open review dialog and feed results
        dlg = AutoSpeciesReviewDialog(
            win,
            catalog=win.catalog,
            all_photos=list(win._current_photos),
            selected_photos=[],
            data_dir=tmp_path,
            session_ai_results=win._session_ai_results,
            on_results_updated=win._on_auto_species_results_updated,
            on_apply_assignments=win._apply_auto_species_assignments,
        )
        dlg._on_pair_identified(
            e_hi,
            {
                norm_photo_key(p_hi_jpg): e_hi,
                norm_photo_key(p_hi_raw): bind_species_entry_to_path(e_hi, p_hi_raw),
            },
        )
        dlg._on_pair_identified(e_mid, {norm_photo_key(p_mid): e_mid})
        dlg._on_pair_identified(e_low, {norm_photo_key(p_low): e_low})
        app.processEvents()

        # Verify probability screening tiers & counts
        assert len(dlg._filtered_entries()) == 3
        assert "1" in dlg.btn_tier_high.text()
        assert "1" in dlg.btn_tier_mid.text()
        assert "1" in dlg.btn_tier_low.text()

        dlg._on_tier_changed("high")
        assert [e.file_name for e in dlg._filtered_entries()] == ["DSC0001.JPG"]
        dlg._on_tier_changed("mid")
        assert [e.file_name for e in dlg._filtered_entries()] == ["DSC0002.JPG"]
        dlg._on_tier_changed("low")
        assert [e.file_name for e in dlg._filtered_entries()] == ["DSC0003.JPG"]
        dlg._on_tier_changed("all")

        # Default auto-check only checks high-confidence (>=80%): DSC0001.JPG + bound DSC0001.ARW = 2 photos
        dlg._apply_checked_species()
        app.processEvents()
        assert dlg.applied_count == 2

        # Verify both paired JPG & ARW got assigned "普通翠鸟", while mid/low untouched!
        rec_jpg = win.db.get_photo_by_path(str(p_hi_jpg))
        rec_raw = win.db.get_photo_by_path(str(p_hi_raw))
        rec_mid = win.db.get_photo_by_path(str(p_mid))
        assert rec_jpg is not None and "普通翠鸟" in rec_jpg.all_species_cn
        assert rec_raw is not None and "普通翠鸟" in rec_raw.all_species_cn
        assert rec_mid is not None and not rec_mid.has_assigned_species

        # Verify entering Loupe automatically displays the cached identification result in Inspector's AI area!
        for i, ph in enumerate(win._current_photos):
            if ph.file_name == "DSC0002.JPG":
                win.grid_list.select_rows_batch([i], clear_first=True)
                break
        win._switch_center_mode(1)
        app.processEvents()
        assert not win.btn_auto_species_id.isVisible()  # Grid-only button hidden in Loupe
        assert win.inspector.card_ai_id.isVisible()
        assert win.inspector.ai_results_box.isVisible()
        assert len(win.inspector._ai_last_predictions) == 1
        assert win.inspector._ai_last_predictions[0].common_name_cn == "戴胜"
        assert "自动框鸟体" in win.inspector.lbl_ai_status.text()
    finally:
        win.close()
        app.processEvents()
