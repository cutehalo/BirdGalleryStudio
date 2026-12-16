"""Tests for OrganizedArchiveImporter and ArchiveImportDialog (folder species & favorite spot matching)."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from bird_gallery.archive_importer import OrganizedArchiveImporter
from bird_gallery.catalog import CatalogService
from bird_gallery.config import EngineConfig
from bird_gallery.db import GalleryDatabase


def _make_jpg(path: Path, color: tuple[int, int, int] = (80, 140, 200)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.full((120, 160, 3), color, dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(path, format="JPEG")


def test_archive_importer_infers_species_from_current_and_parent_folders_and_favorite_spot(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "archive.db")
    cfg = EngineConfig(db_path=tmp_path / "archive.db", thumbnail_dir=tmp_path / "thumbs")
    cat = CatalogService(db, config=cfg)

    db.upsert_favorite_location(
        "深圳湾公园",
        ebird_loc_id="L2586431",
        ebird_loc_name="Shenzhen Bay Park",
        lat=22.5212,
        lng=113.9921,
        province="广东",
        city="深圳市",
    )
    db.upsert_favorite_location(
        "北京·圆明园遗址公园",
        ebird_loc_id="L1092384",
        ebird_loc_name="Yuanmingyuan Park",
        lat=40.0081,
        lng=116.2982,
        province="北京",
        city="海淀区",
    )

    p1 = tmp_path / "organized" / "2026-04-18_深圳湾公园" / "普通翠鸟" / "IMG_001.jpg"
    p2 = tmp_path / "organized" / "圆明园遗址公园" / "黑脸琵鹭" / "精选" / "IMG_002.jpg"
    p3 = tmp_path / "organized" / "2026-04-18" / "东亚石䳭" / "IMG_003.jpg"
    _make_jpg(p1)
    _make_jpg(p2)
    _make_jpg(p3)

    importer = OrganizedArchiveImporter(cat)
    previews = importer.scan_archive_folder(tmp_path / "organized")
    assert len(previews) == 3

    by_name = {it.file_path.name: it for it in previews}

    assert [t.common_name_cn for t in by_name["IMG_001.jpg"].matched_species] == ["普通翠鸟"]
    assert by_name["IMG_001.jpg"].matched_favorite is not None
    assert by_name["IMG_001.jpg"].matched_favorite.name == "深圳湾公园"

    assert [t.common_name_cn for t in by_name["IMG_002.jpg"].matched_species] == ["黑脸琵鹭"]
    assert by_name["IMG_002.jpg"].matched_favorite is not None
    assert by_name["IMG_002.jpg"].matched_favorite.name == "北京·圆明园遗址公园"

    assert [t.common_name_cn for t in by_name["IMG_003.jpg"].matched_species] == ["东亚石䳭"]
    assert by_name["IMG_003.jpg"].matched_favorite is None

    summary = importer.commit_archive_import(tmp_path / "organized", previews)
    assert summary.total_files == 3
    assert summary.processed == 3
    assert summary.species_filled == 3
    assert summary.location_filled == 2

    rec1 = db.get_photo_by_path(str(p1.resolve()))
    rec2 = db.get_photo_by_path(str(p2.resolve()))
    rec3 = db.get_photo_by_path(str(p3.resolve()))
    assert rec1 is not None and rec1.effective_common_name_cn == "普通翠鸟"
    assert rec1.location_name == "深圳湾公园" and rec1.ebird_loc_id == "L2586431"

    assert rec2 is not None and rec2.effective_common_name_cn == "黑脸琵鹭"
    assert rec2.location_name == "北京·圆明园遗址公园" and rec2.ebird_loc_id == "L1092384"

    assert rec3 is not None and rec3.effective_common_name_cn == "东亚石䳭"
    assert rec3.location_name == ""


def test_archive_import_dialog_fast_preview_and_toggle(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from bird_gallery.gui.archive_import_dialog import ArchiveImportDialog

    app = QApplication.instance() or QApplication([])
    db = GalleryDatabase(tmp_path / "fast_dlg.db")
    cfg = EngineConfig(db_path=tmp_path / "fast_dlg.db", thumbnail_dir=tmp_path / "thumbs")
    cat = CatalogService(db, config=cfg)

    db.upsert_favorite_location("福田红树林", province="广东", city="深圳市")
    p_a = tmp_path / "by_spot" / "福田红树林" / "普通翠鸟" / "A1.jpg"
    _make_jpg(p_a)

    dlg = ArchiveImportDialog(None, cat)
    assert not hasattr(dlg, "chk_checklist")
    dlg.load_folder(tmp_path / "by_spot", synchronous=True)
    app.processEvents()

    assert dlg.preview_table.rowCount() == 1
    assert "识别鸟种 1 张" in dlg.lbl_summary.text()
    assert "匹配已登记观鸟点 1 张" in dlg.lbl_summary.text()

    dlg.chk_location.setChecked(False)
    app.processEvents()
    assert "匹配已登记观鸟点 0 张" in dlg.lbl_summary.text()

    dlg.close()
    app.processEvents()
