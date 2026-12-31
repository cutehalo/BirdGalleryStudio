"""Regression tests for P2 polish & hardening across UI overlays, repository, regions, watermark, focus, undo & DB."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from bird_gallery.checklists import normalize_date_str
from bird_gallery.china_regions import get_city_entry
from bird_gallery.db import GalleryDatabase
from bird_gallery.focus_eval import BirdFocusTarget, FocusEvalResult, VERDICT_OUT_OF_FOCUS, reclassify_result
from bird_gallery.gui.compare_dialog import ComparePhotosDialog
from bird_gallery.gui.exposure_overlay import ExposureBoostOverlay
from bird_gallery.gui.field_guide_renderer import AsyncSpeciesCoverLoader
from bird_gallery.gui.floating_dock import SelectionFloatingDock
from bird_gallery.gui.species_scrubber import GridSpeciesScrubberOverlay
from bird_gallery.models import BirdingChecklist, ChecklistItem, FilterQuery, PhotoRecord
from bird_gallery.repository import PhotoRepositoryService, RepositoryConfig
from bird_gallery.stacking import PhotoStack
from bird_gallery.taxonomy import TAXONOMY_STANDARD_AVILIST, TaxonomyMapper
from bird_gallery.undo import UndoManager
from bird_gallery.watermark import resolve_photo_species_texts


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_exposure_overlay_hide_releases_compare_bypass() -> None:
    app = _ensure_qapp()
    ov = ExposureBoostOverlay()
    ov.show()
    app.processEvents()
    events: list[bool] = []
    ov.compare_toggled.connect(events.append)
    ov.compare_toggled.emit(True)
    ov.hide()
    app.processEvents()
    assert events[-1] is False


def test_species_scrubber_rail_spreads_bottom_clustered_nodes(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    host.resize(800, 420)
    scrubber = GridSpeciesScrubberOverlay(host, taxonomy=TaxonomyMapper())
    # 40 unclassified photos at start + 5 distinct species clustered at very bottom (rows 40..44)
    photos: list[PhotoRecord] = []
    for i in range(40):
        photos.append(
            PhotoRecord(
                file_path=str(tmp_path / f"U_{i}.JPG"),
                folder_path=str(tmp_path),
                file_name=f"U_{i}.JPG",
                file_ext=".jpg",
                file_size=100,
                file_mtime=1700000000.0,
                is_raw=False,
            )
        )
    for idx, sp in enumerate(("白鹭", "苍鹭", "红隼", "普通翠鸟", "大山雀")):
        photos.append(
            PhotoRecord(
                file_path=str(tmp_path / f"S_{idx}.JPG"),
                folder_path=str(tmp_path),
                file_name=f"S_{idx}.JPG",
                file_ext=".jpg",
                file_size=100,
                file_mtime=1700000000.0,
                is_raw=False,
                has_bird=True,
                manual_common_name_cn=sp,
                primary_common_name_cn=sp,
            )
        )
    scrubber.set_photos(photos)
    ys = [ny for _r, ny, _pm in scrubber._rail_nodes]
    assert len(ys) == 5
    # Backwards pass ensures consecutive nodes never collapse onto identical pixel y
    for a, b in zip(ys, ys[1:]):
        assert b - a >= 25.0
    host.close()


def test_field_guide_cover_loader_marks_failed_even_with_visible_range_set() -> None:
    _ensure_qapp()
    loader = AsyncSpeciesCoverLoader()
    loader.set_visible_row_range(0, 50)
    key = ("/nonexistent/corrupt.jpg", 200, 140, None, 8.0)
    loader._inflight[key] = (0,)
    # Non-culled empty decode marks key as permanently failed so it doesn't loop forever
    loader._on_decoded(loader._generation, key, 1.0, QImage(), was_culled=False)
    assert key in loader._failed

    # Culled skip does NOT mark key failed
    key2 = ("/valid/scrolled_past.jpg", 200, 140, None, 8.0)
    loader._inflight[key2] = (100,)
    loader._on_decoded(loader._generation, key2, 1.0, QImage(), was_culled=True)
    assert key2 not in loader._failed


def test_compare_dialog_disables_delete_without_callback_and_dock_resizes_on_count_growth(tmp_path: Path) -> None:
    app = _ensure_qapp()
    p1 = tmp_path / "A.JPG"
    p2 = tmp_path / "B.JPG"
    Image.new("RGB", (64, 48)).save(p1, "JPEG")
    Image.new("RGB", (64, 48)).save(p2, "JPEG")
    r1 = PhotoRecord(file_path=str(p1), folder_path=str(tmp_path), file_name="A.JPG", file_ext=".jpg", file_size=50, file_mtime=1.0, is_raw=False)
    r2 = PhotoRecord(file_path=str(p2), folder_path=str(tmp_path), file_name="B.JPG", file_ext=".jpg", file_size=50, file_mtime=2.0, is_raw=False)
    dlg = ComparePhotosDialog(None, [PhotoStack(r1, [r1]), PhotoStack(r2, [r2])], on_delete_stack=None)
    assert dlg.btn_left_del.isEnabled() is False
    assert dlg.btn_right_del.isEnabled() is False
    dlg.close()

    from PySide6.QtWidgets import QWidget

    host = QWidget()
    host.resize(1000, 700)
    host.show()
    dock = SelectionFloatingDock(host)
    dock.update_selection(2, visible_context=True)
    app.processEvents()
    w2 = dock.width()
    dock.update_selection(12345, visible_context=True)
    app.processEvents()
    assert dock.width() >= w2
    assert "12345" in dock.lbl_count.text()
    host.close()


def test_china_regions_checklist_dates_watermark_and_focus_reclassify() -> None:
    # 1. china_regions: 福州市 must not strip down to 1-char '福' and match unrelated '福田...'
    assert get_city_entry("福建", "福州市") is not None
    fujian_fake = get_city_entry("福建", "福安村")
    assert fujian_fake is None or fujian_fake.city != "福州市"

    # 2. checklists: normalize_date_str handles "%d %b %Y" with trailing time
    assert normalize_date_str("15 May 2026 08:30") == "2026-05-15"
    assert normalize_date_str("3 Nov 2025 14:20:00") == "2025-11-03"

    # 3. watermark: aligns Chinese title and Latin name to active taxonomy (AviList: 金鸻 -> 金斑鸻 + Pluvialis fulva)
    tax = TaxonomyMapper(display_standard=TAXONOMY_STANDARD_AVILIST)
    rec = PhotoRecord(
        file_path="/x/a.jpg", folder_path="/x", file_name="a.jpg", file_ext=".jpg",
        file_size=10, file_mtime=1.0, is_raw=False, has_bird=True,
        manual_common_name_cn="金鸻", primary_common_name_cn="金鸻",
    )
    cn_title, sci_title = resolve_photo_species_texts(rec, taxonomy=tax)
    assert cn_title == "金斑鸻"
    assert sci_title == "Pluvialis fulva"

    # 4. focus_eval: reclassify_result recomputes focus_stolen against new blur_threshold
    bird = BirdFocusTarget(
        bbox_norm=(0.2, 0.2, 0.6, 0.6), detect_conf=0.9, sharpness_score=30.0,
        acutance_score=30.0, energy_score=25.0, noise_sigma=2.0, motion_ratio=0.9,
        crop_px_size=(200, 200), af_on_mask=False, af_on_bbox=False, af_edge_dist=0.1,
    )
    fres = FocusEvalResult(
        file_path="/x/a.jpg", file_name="a.jpg", verdict=VERDICT_OUT_OF_FOCUS, verdict_label="脱焦",
        reason="old", overall_score=22.0, bird_sharpness=30.0, af_status="stolen",
        focus_stolen=True, af_point_sharpness=54.0, primary_bird=bird,
        af_info=None, exif=None,
    )
    # Raising blur_threshold to 50 -> threshold for stolen becomes 58.0 (>54.0) -> focus_stolen clears!
    reclassify_result(fres, sharp_threshold=70.0, blur_threshold=50.0)
    assert fres.focus_stolen is False
    assert fres.af_status == "missed"


def test_undo_peek_before_pop_db_like_escape_orphan_stack_and_checklist_cleanup(tmp_path: Path, monkeypatch) -> None:
    db = GalleryDatabase(tmp_path / "p2_db.db")
    # 1. Folder LIKE escaping with '_' wildcard
    d_under = tmp_path / "trip_1"
    d_other = tmp_path / "tripA1"
    d_under.mkdir()
    d_other.mkdir()
    f1 = d_under / "A.JPG"
    f2 = d_other / "B.JPG"
    f1.write_bytes(b"1")
    f2.write_bytes(b"2")
    p1 = db.upsert_photo(PhotoRecord(file_path=str(f1), folder_path=str(d_under), file_name="A.JPG", file_ext=".jpg", file_size=1, file_mtime=1.0, is_raw=False))
    p2 = db.upsert_photo(PhotoRecord(file_path=str(f2), folder_path=str(d_other), file_name="B.JPG", file_ext=".jpg", file_size=1, file_mtime=2.0, is_raw=False))
    found = db.query_photos(FilterQuery(folder_path=str(d_under), include_subfolders=True))
    assert [r.file_name for r in found] == ["A.JPG"]

    # 2. Orphan 1-photo manual_stack_id cleaned up when deleting 1 of 2 photos
    db.set_manual_stack([p1, p2], "mstack_test")
    db.delete_photos([p1])
    survivor = db.get_photo(p2)
    assert survivor is not None and survivor.manual_stack_id is None

    # 3. Deleting checklist clears photos.checklist_id
    cl = db.upsert_checklist(
        "2026-05-01",
        [ChecklistItem(common_name_cn="白鹭", scientific_name="Egretta garzetta")],
        source="manual",
        external_id="cl_p2",
        location_name="奥森",
    )
    db.batch_update_attributes([p2], checklist_id=cl.checklist_id)
    assert db.get_photo(p2).checklist_id == cl.checklist_id
    db.delete_checklists([cl.checklist_id])
    assert db.get_photo(p2).checklist_id is None

    # 4. UndoManager preserves checklist_id/manual_stack_id and does NOT lose entry if restore raises
    um = UndoManager(db)
    with um.record([p2], "修改备注"):
        db.batch_update_attributes([p2], notes="changed")
    assert um.count == 1
    orig_restore = db.restore_photos_snapshot
    monkeypatch.setattr(db, "restore_photos_snapshot", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("db_locked")))
    try:
        um.undo()
        assert False, "expected RuntimeError"
    except RuntimeError:
        pass
    assert um.count == 1  # Entry NOT lost!
    monkeypatch.setattr(db, "restore_photos_snapshot", orig_restore)
    assert um.undo() is not None
    assert um.count == 0


def test_repository_move_collision_atomic_and_partial_undo_not_marked_done(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "repo_p2.db")
    repo_root = tmp_path / "repo"
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    f1 = src_dir / "P1.JPG"
    f2 = src_dir / "P2.JPG"
    f1.write_bytes(b"IMG1")
    f2.write_bytes(b"IMG2")
    id1 = db.upsert_photo(PhotoRecord(file_path=str(f1), folder_path=str(src_dir), file_name="P1.JPG", file_ext=".jpg", file_size=4, file_mtime=1.0, is_raw=False, taken_date="2026-05-01"))
    id2 = db.upsert_photo(PhotoRecord(file_path=str(f2), folder_path=str(src_dir), file_name="P2.JPG", file_ext=".jpg", file_size=4, file_mtime=2.0, is_raw=False, taken_date="2026-05-01"))

    svc = PhotoRepositoryService(db)
    cfg = RepositoryConfig(root_dir=str(repo_root), levels=[["year"]], default_mode="move", skip_unclassified=False)
    r1 = db.get_photo(id1)
    r2 = db.get_photo(id2)
    plan = svc.plan_ingest([r1, r2], config=cfg, mode="move")
    rep = svc.execute_plan(plan)
    assert rep.succeeded == 2 and rep.batch_id is not None

    # Create a blocking file at P1's original source path so undo partially fails (1 succeeds, 1 fails)
    f1.write_bytes(b"BLOCKER")
    undo_rep = svc.undo_batch(rep.batch_id)
    assert undo_rep.restored == 1 and undo_rep.failed == 1
    batches = {int(b["id"]): b for b in db.list_repository_batches(limit=20)}
    # Partial failure must NOT mark batch is_undone=1!
    assert int(batches[rep.batch_id]["is_undone"]) == 0
