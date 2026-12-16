"""Tests for configurable Photo Repository directory levels, move/copy ingest, undo, and GUI dialog."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from bird_gallery.catalog import CatalogService
from bird_gallery.db import GalleryDatabase
from bird_gallery.models import FilterQuery, PhotoRecord
from bird_gallery.repository import (
    PhotoRepositoryService,
    RepositoryConfig,
    is_path_inside_dir,
)
from bird_gallery.taxonomy import TaxonomyMapper

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _create_photo_in_db(
    db: GalleryDatabase,
    cat: CatalogService,
    folder: Path,
    name: str,
    *,
    is_raw: bool = False,
    species_cn: str = "",
    taken_date: str = "2026-11-15",
    location_name: str = "奥森北园",
    province: str = "北京",
    city: str = "朝阳区",
) -> int:
    p = folder / name
    if is_raw:
        p.write_bytes(b"ARWDATA" * 16)
    else:
        Image.new("RGB", (64, 48), color=(45, 120, 150)).save(p, format="JPEG", quality=85)
    rec = PhotoRecord(
        file_path=str(p),
        folder_path=str(folder),
        file_name=name,
        file_ext=p.suffix.lower(),
        file_size=p.stat().st_size,
        file_mtime=p.stat().st_mtime,
        is_raw=is_raw,
        width=64,
        height=48,
        taken_date=taken_date,
        location_name=location_name,
        location_province=province,
        location_city=city,
        burst_exif_scanned=True,
    )
    pid = db.upsert_photo(rec)
    if species_cn:
        cat.assign_species([pid], species_cn)
    return pid


def test_repository_composable_levels_move_ingest_and_undo(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "repo_move.db")
    tax = TaxonomyMapper()
    cat = CatalogService(db, tax)
    repo = PhotoRepositoryService(db, tax)

    inbox = tmp_path / "inbox"
    repo_root = tmp_path / "BirdRepo"
    inbox.mkdir()

    pid_jpg = _create_photo_in_db(db, cat, inbox, "DSC05693.JPG", species_cn="普通翠鸟")
    pid_raw = _create_photo_in_db(db, cat, inbox, "DSC05693.ARW", is_raw=True, species_cn="普通翠鸟")
    pid_un = _create_photo_in_db(db, cat, inbox, "DSC05699.JPG", species_cn="")

    # Tag the pair so we also test tag retention & tag token
    flying_id = next(d.tag_id for d in db.list_tag_definitions() if d.name == "飞版")
    db.apply_tag_changes_to_photos([pid_jpg, pid_raw], add_tag_ids=[flying_id])

    cfg = RepositoryConfig(
        root_dir=str(repo_root),
        levels=[["order_cn"], ["family_cn"], ["species_cn"], ["date", "location"]],
        separator="_",
        default_mode="move",
        skip_unclassified=True,
    )
    repo.save_config(cfg)
    reloaded = repo.load_config()
    assert reloaded.root_dir == str(repo_root)
    assert reloaded.levels == [["order_cn"], ["family_cn"], ["species_cn"], ["date", "location"]]
    assert "目 / 科 / 鸟种 / 日期_观鸟点" == reloaded.format_template_summary()

    # Pre-create a conflicting file at destination to verify paired JPG+RAW stem numbering stays synchronized
    sample_p = db.get_photo(pid_jpg)
    rel = repo.build_relative_folder(sample_p, reloaded)
    assert rel.parts == ("佛法僧目", "翠鸟科", "普通翠鸟", "2026-11-15_奥森北园")
    (repo_root / rel).mkdir(parents=True, exist_ok=True)
    conflict_file = repo_root / rel / "DSC05693.JPG"
    conflict_file.write_bytes(b"EXISTING")

    all_photos = db.query_photos(FilterQuery(include_rejected=False))
    plan = repo.plan_ingest(all_photos, reloaded, mode="move")
    assert len(plan.planned_items) == 2
    assert plan.skipped_unclassified_count == 1
    target_names = sorted(it.target_path.name for it in plan.planned_items)
    assert target_names == ["DSC05693_1.ARW", "DSC05693_1.JPG"]

    exec_rep = repo.execute_plan(plan)
    assert exec_rep.succeeded == 2
    assert exec_rep.failed == 0
    assert exec_rep.batch_id is not None

    # Original files moved out of inbox; DB updated & tags/species preserved
    assert not (inbox / "DSC05693.JPG").exists()
    assert not (inbox / "DSC05693.ARW").exists()
    assert (inbox / "DSC05699.JPG").exists()
    moved_jpg = db.get_photo(pid_jpg)
    assert is_path_inside_dir(moved_jpg.file_path, repo_root)
    assert moved_jpg.file_name == "DSC05693_1.JPG"
    assert moved_jpg.effective_common_name_cn == "普通翠鸟"
    assert moved_jpg.tags == ["飞版"]

    # Planning again skips files already inside repository
    plan2 = repo.plan_ingest(db.query_photos(FilterQuery()), reloaded, mode="move")
    assert len(plan2.planned_items) == 0
    assert plan2.skipped_in_repo_count == 2

    # Undo the move batch -> files return to inbox, DB paths restored, conflict_file untouched!
    undo_rep = repo.undo_batch(exec_rep.batch_id)
    assert undo_rep.restored == 2
    assert undo_rep.failed == 0
    assert (inbox / "DSC05693.JPG").exists()
    assert (inbox / "DSC05693.ARW").exists()
    assert conflict_file.exists()
    restored_jpg = db.get_photo(pid_jpg)
    assert Path(restored_jpg.file_path).resolve() == (inbox / "DSC05693.JPG").resolve()
    assert restored_jpg.tags == ["飞版"]


def test_repository_copy_ingest_and_undo_cleans_empty_dirs(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "repo_copy.db")
    tax = TaxonomyMapper()
    cat = CatalogService(db, tax)
    repo = PhotoRepositoryService(db, tax)

    inbox = tmp_path / "inbox"
    repo_root = tmp_path / "CopyRepo"
    inbox.mkdir()

    pid = _create_photo_in_db(db, cat, inbox, "BIRD_01.JPG", species_cn="普通翠鸟")
    cfg = RepositoryConfig(
        root_dir=str(repo_root),
        levels=[["species_cn"]],
        default_mode="copy",
    )
    repo.save_config(cfg)

    plan = repo.plan_ingest([db.get_photo(pid)], cfg, mode="copy")
    assert len(plan.planned_items) == 1
    expected_copy = repo_root / "普通翠鸟" / "BIRD_01.JPG"
    assert plan.planned_items[0].target_path == expected_copy

    exec_rep = repo.execute_plan(plan)
    assert exec_rep.succeeded == 1
    assert (inbox / "BIRD_01.JPG").exists()
    assert expected_copy.exists()

    # Undo copy -> removes copied file and empty species subdir while keeping original & repo_root intact
    undo_rep = repo.undo_batch(exec_rep.batch_id)
    assert undo_rep.restored == 1
    assert (inbox / "BIRD_01.JPG").exists()
    assert not expected_copy.exists()
    assert not (repo_root / "普通翠鸟").exists()
    assert repo_root.exists()


def test_repository_dialog_builder_and_mainwindow_pending_nav(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.gui.repository_dialog import RepositoryDialog

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "mw_repo.db"
    thumb_dir = tmp_path / "thumbs"
    inbox = tmp_path / "outside"
    repo_root = tmp_path / "MyArchive"
    inbox.mkdir()
    repo_root.mkdir()

    db = GalleryDatabase(db_path)
    cat = CatalogService(db)
    _create_photo_in_db(db, cat, inbox, "OUT_01.JPG", species_cn="普通翠鸟")
    _create_photo_in_db(db, cat, repo_root, "IN_01.JPG", species_cn="普通翠鸟")

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        dlg = RepositoryDialog(win, win.catalog, win.repo_service)
        try:
            dlg.edit_root_dir.setText(str(repo_root))
            # Apply single-level species preset then add a custom Date+Location child level
            dlg._apply_preset([["species_cn"]])
            dlg._add_level()
            dlg.list_levels.setCurrentRow(1)
            dlg._token_buttons["location"].setChecked(True)
            dlg._on_token_toggled("location")
            assert "普通翠鸟" in dlg.lbl_preview_path.text()
            assert "2026-11-15_奥森北园" in dlg.lbl_preview_path.text()

            assert dlg._save_config_clicked() is True
            dlg._refresh_ingest_plan()
            assert dlg._current_plan is not None
            # Only OUT_01.JPG is outside repo_root; IN_01.JPG is skipped as already in repo
            assert len(dlg._current_plan.planned_items) == 1
            assert dlg._current_plan.skipped_in_repo_count == 1
        finally:
            dlg.close()

        # Refresh MainWindow -> left nav should now include "待入仓照片 · 1"
        win.refresh_all()
        assert win.db.count_photos_outside_folder(str(repo_root), classified_only=True) == 1
        out_photos = win.db.query_photos(FilterQuery(has_bird=True, exclude_folder_prefix=str(repo_root)))
        assert [p.file_name for p in out_photos] == ["OUT_01.JPG"]
    finally:
        win.close()
        app.processEvents()


def test_repository_ingest_and_undo_transfers_matching_sidecars(tmp_path: Path) -> None:
    """Verify .acr, .xmp, and double-extension (.ARW.dop) sidecars move/copy/rename/undo with their photos."""
    db = GalleryDatabase(tmp_path / "repo_sidecars.db")
    tax = TaxonomyMapper()
    cat = CatalogService(db, tax)
    repo = PhotoRepositoryService(db, tax)

    inbox = tmp_path / "inbox"
    repo_root = tmp_path / "SidecarRepo"
    inbox.mkdir()

    # Paired JPG+RAW plus same-stem .acr / .XMP and full-name .ARW.dop sidecars, plus unrelated files
    pid_jpg = _create_photo_in_db(db, cat, inbox, "DSC04242.JPG", species_cn="普通翠鸟")
    pid_raw = _create_photo_in_db(db, cat, inbox, "DSC04242.ARW", is_raw=True, species_cn="普通翠鸟")
    sc_acr = inbox / "DSC04242.acr"
    sc_xmp = inbox / "DSC04242.XMP"
    sc_dop = inbox / "DSC04242.ARW.dop"
    unrelated_xmp = inbox / "OTHER_999.xmp"
    unrelated_txt = inbox / "DSC04242.txt"
    sc_acr.write_bytes(b"ACR-SIDECAR")
    sc_xmp.write_text("<x:xmpmeta>test</x:xmpmeta>", encoding="utf-8")
    sc_dop.write_text("Sidecar = { }", encoding="utf-8")
    unrelated_xmp.write_text("<x:xmpmeta>other</x:xmpmeta>", encoding="utf-8")
    unrelated_txt.write_text("plain notes", encoding="utf-8")

    cfg = RepositoryConfig(
        root_dir=str(repo_root),
        levels=[["species_cn"]],
        default_mode="move",
    )
    repo.save_config(cfg)

    # Pre-create a conflicting DSC04242.JPG in destination so pair + sidecars must rename together to _1
    dst_dir = repo_root / "普通翠鸟"
    dst_dir.mkdir(parents=True, exist_ok=True)
    (dst_dir / "DSC04242.JPG").write_bytes(b"EXISTING")

    plan = repo.plan_ingest([db.get_photo(pid_jpg), db.get_photo(pid_raw)], cfg, mode="move")
    assert len(plan.planned_items) == 2
    assert plan.planned_sidecar_count == 3  # .acr, .XMP, .ARW.dop deduplicated across JPG+RAW pair

    rep = repo.execute_plan(plan)
    assert rep.succeeded == 2
    assert rep.sidecar_succeeded == 3
    assert rep.failed == 0
    assert rep.sidecar_failed == 0
    assert rep.batch_id is not None

    # Photos and all 3 sidecars moved & renamed synchronously to DSC04242_1.*
    assert not (inbox / "DSC04242.JPG").exists()
    assert not (inbox / "DSC04242.ARW").exists()
    assert not sc_acr.exists()
    assert not sc_xmp.exists()
    assert not sc_dop.exists()
    assert (dst_dir / "DSC04242_1.JPG").exists()
    assert (dst_dir / "DSC04242_1.ARW").exists()
    assert (dst_dir / "DSC04242_1.acr").read_bytes() == b"ACR-SIDECAR"
    assert (dst_dir / "DSC04242_1.XMP").read_text(encoding="utf-8") == "<x:xmpmeta>test</x:xmpmeta>"
    assert (dst_dir / "DSC04242_1.ARW.dop").read_text(encoding="utf-8") == "Sidecar = { }"
    # Unrelated files must remain untouched in inbox
    assert unrelated_xmp.exists()
    assert unrelated_txt.exists()

    # Batch item_count records photo count (2), while undo restores BOTH photos and all 3 sidecars!
    batches = db.list_repository_batches(limit=5)
    assert batches[0]["item_count"] == 2

    undo_rep = repo.undo_batch(rep.batch_id)
    assert undo_rep.restored == 2
    assert undo_rep.sidecar_restored == 3
    assert undo_rep.failed == 0
    assert (inbox / "DSC04242.JPG").exists()
    assert (inbox / "DSC04242.ARW").exists()
    assert sc_acr.exists()
    assert sc_xmp.exists()
    assert sc_dop.exists()
    assert not (dst_dir / "DSC04242_1.acr").exists()
    assert not (dst_dir / "DSC04242_1.XMP").exists()
    assert not (dst_dir / "DSC04242_1.ARW.dop").exists()

    # Also verify copy mode + undo cleans copied sidecars while keeping originals in inbox
    # (Only DSC04242.ARW is copied here; dst_dir only has DSC04242.JPG so no collision rename occurs)
    copy_plan = repo.plan_ingest([db.get_photo(pid_raw)], cfg, mode="copy")
    assert copy_plan.planned_sidecar_count == 3
    copy_rep = repo.execute_plan(copy_plan)
    assert copy_rep.succeeded == 1
    assert copy_rep.sidecar_succeeded == 3
    assert sc_acr.exists() and (dst_dir / "DSC04242.acr").exists()
    assert sc_xmp.exists() and (dst_dir / "DSC04242.XMP").exists()
    assert sc_dop.exists() and (dst_dir / "DSC04242.ARW.dop").exists()

    undo_copy = repo.undo_batch(copy_rep.batch_id)
    assert undo_copy.restored == 1
    assert undo_copy.sidecar_restored == 3
    assert sc_acr.exists() and not (dst_dir / "DSC04242.acr").exists()
    assert sc_xmp.exists() and not (dst_dir / "DSC04242.XMP").exists()
    assert sc_dop.exists() and not (dst_dir / "DSC04242.ARW.dop").exists()

