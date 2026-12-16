"""Tests for custom bird trait tags, cascading deletion, tri-state batch dialog, and Species-View tag bar."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from bird_gallery.catalog import CatalogService
from bird_gallery.db import GalleryDatabase
from bird_gallery.models import FilterQuery, PhotoRecord
from bird_gallery.undo import UndoManager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _insert_sample_photo(
    db: GalleryDatabase,
    folder: Path,
    name: str,
    *,
    species_cn: str = "普通翠鸟",
    taken_date: str = "2026-11-20",
) -> int:
    p = folder / name
    Image.new("RGB", (64, 48), color=(40, 110, 140)).save(p, format="JPEG", quality=85)
    rec = PhotoRecord(
        file_path=str(p),
        folder_path=str(folder),
        file_name=name,
        file_ext=".jpg",
        file_size=p.stat().st_size,
        file_mtime=p.stat().st_mtime,
        is_raw=False,
        width=64,
        height=48,
        taken_date=taken_date,
        has_bird=bool(species_cn),
        manual_common_name_cn=species_cn or None,
        burst_exif_scanned=True,
    )
    return db.upsert_photo(rec)


def test_tag_definitions_crud_cascade_delete_and_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "tags.db"
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    db = GalleryDatabase(db_path)
    defs = db.list_tag_definitions()
    names = {d.name for d in defs}
    assert {"飞版", "捕食", "雄鸟", "雌鸟", "数毛大头"}.issubset(names)

    # Deleting a builtin tag should not resurrect it on next GalleryDatabase init
    flying = next(d for d in defs if d.name == "飞版")
    db.delete_tag_definition(flying.tag_id)
    db2 = GalleryDatabase(db_path)
    assert "飞版" not in {d.name for d in db2.list_tag_definitions()}

    # Create custom category & custom tags
    custom_a = db.create_tag_definition("特殊姿态", "贴水俯冲")
    custom_b = db.create_tag_definition("特殊姿态", "悬停振翅")
    pred_tag = next(d for d in db.list_tag_definitions() if d.name == "捕食")

    pid1 = _insert_sample_photo(db, img_dir, "kf_01.jpg", species_cn="普通翠鸟")
    pid2 = _insert_sample_photo(db, img_dir, "kf_02.jpg", species_cn="普通翠鸟")

    undo = UndoManager(db)
    with undo.record([pid1, pid2], "设置特征标签"):
        db.apply_tag_changes_to_photos([pid1], add_tag_ids=[custom_a.tag_id, custom_b.tag_id, pred_tag.tag_id])
        db.apply_tag_changes_to_photos([pid2], add_tag_ids=[custom_a.tag_id])

    assert set(db.get_photo(pid1).tags) == {"贴水俯冲", "悬停振翅", "捕食"}
    assert db.get_photo(pid2).tags == ["贴水俯冲"]

    # Query intersection & untagged
    q_both = db.query_photos(FilterQuery(exact_species_cn="普通翠鸟", required_tags=["贴水俯冲", "捕食"]))
    assert [r.photo_id for r in q_both] == [pid1]

    # Deleting custom tag MUST automatically clear it from all tagged photos while preserving species/other tags
    removed_links = db.delete_tag_definition(custom_a.tag_id)
    assert removed_links == 2
    p1_after = db.get_photo(pid1)
    p2_after = db.get_photo(pid2)
    assert p1_after.tags == ["捕食", "悬停振翅"] or set(p1_after.tags) == {"捕食", "悬停振翅"}
    assert p1_after.effective_common_name_cn == "普通翠鸟"
    assert p2_after.tags == []

    # Deleting entire custom category clears remaining tags in that category from all photos
    del_tags, del_links = db.delete_tag_category("特殊姿态")
    assert del_tags == 1
    assert del_links == 1
    assert db.get_photo(pid1).tags == ["捕食"]

    # Undo rollback safely restores only tags that still exist without foreign-key failure
    assert undo.can_undo
    undo.undo()
    assert db.get_photo(pid1).tags == []
    assert db.get_photo(pid2).tags == []


def test_tristate_photo_tags_dialog_preserves_partial_tags(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from bird_gallery.gui.tag_dialog import PhotoTagsDialog

    app = QApplication.instance() or QApplication([])
    db = GalleryDatabase(tmp_path / "tri.db")
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    pid1 = _insert_sample_photo(db, img_dir, "b1.jpg")
    pid2 = _insert_sample_photo(db, img_dir, "b2.jpg")
    by_name = {d.name: d.tag_id for d in db.list_tag_definitions()}

    db.apply_tag_changes_to_photos([pid1], add_tag_ids=[by_name["飞版"], by_name["雄鸟"]])
    db.apply_tag_changes_to_photos([pid2], add_tag_ids=[by_name["飞版"]])

    dlg = PhotoTagsDialog(None, db, [pid1, pid2])
    try:
        assert dlg._checkboxes[by_name["飞版"]].checkState() == Qt.CheckState.Checked
        assert dlg._checkboxes[by_name["雄鸟"]].checkState() == Qt.CheckState.PartiallyChecked
        assert dlg._checkboxes[by_name["捕食"]].checkState() == Qt.CheckState.Unchecked

        # User checks "捕食" and leaves partially-checked "雄鸟" untouched
        dlg._checkboxes[by_name["捕食"]].setCheckState(Qt.CheckState.Checked)
        adds, rems = dlg.compute_tag_changes()
        assert adds == [by_name["捕食"]]
        assert rems == []

        db.apply_tag_changes_to_photos([pid1, pid2], add_tag_ids=adds, remove_tag_ids=rems)
        assert set(db.get_photo(pid1).tags) == {"飞版", "雄鸟", "捕食"}
        assert set(db.get_photo(pid2).tags) == {"飞版", "捕食"}
    finally:
        dlg.close()
        app.processEvents()


def test_mainwindow_species_only_tag_bar_filtering_and_cascade(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from bird_gallery.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "mw_tags.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "photos"
    img_dir.mkdir()

    db = GalleryDatabase(db_path)
    cat = CatalogService(db)
    p1 = _insert_sample_photo(db, img_dir, "kf1.jpg", species_cn="")
    p2 = _insert_sample_photo(db, img_dir, "kf2.jpg", species_cn="")
    p3 = _insert_sample_photo(db, img_dir, "kf3.jpg", species_cn="")
    cat.assign_species([p1, p2, p3], "普通翠鸟")

    by_name = {d.name: d.tag_id for d in db.list_tag_definitions()}
    custom_td = db.create_tag_definition("个人精选", "参赛候选")
    db.apply_tag_changes_to_photos([p1], add_tag_ids=[by_name["飞版"], by_name["雄鸟"], custom_td.tag_id])
    db.apply_tag_changes_to_photos([p2], add_tag_ids=[by_name["飞版"]])

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        # Outside species classification view ("全部照片"), tag bar MUST stay hidden
        assert win._is_species_classification_view() is False
        assert win.species_tag_bar.isHidden() is True

        # Jump into species view ("普通翠鸟") -> Way A tag bar becomes visible!
        win._jump_to_species_photos("普通翠鸟")
        assert win._is_species_classification_view() is True
        assert win.species_tag_bar.isHidden() is False
        assert len(win._current_photos) == 3

        # Inspector reflects selected photo's tags; Loupe toolbar has edit tags button
        win.grid_list.clearSelection()
        p1_row = next(i for i, p in enumerate(win._current_photos) if p.photo_id == p1)
        win.grid_list.item(p1_row).setSelected(True)
        assert "飞版" in win.inspector.lbl_trait_tags.text()
        assert win.loupe_widget.btn_edit_tags is not None

        # Multi-select intersection filter: 飞版 + 雄鸟 -> only p1
        win._toggle_tag_filter("飞版")
        assert len(win._current_photos) == 2
        win._toggle_tag_filter("雄鸟")
        assert [p.photo_id for p in win._current_photos] == [p1]

        # Untagged filter -> only p3
        win._toggle_untagged_filter()
        assert [p.photo_id for p in win._current_photos] == [p3]

        # Clear filters -> all 3 back; delete custom tag -> automatically cleared everywhere
        win._clear_tag_filters()
        assert len(win._current_photos) == 3
        win._toggle_tag_filter("参赛候选")
        assert [p.photo_id for p in win._current_photos] == [p1]
        db.delete_tag_definition(custom_td.tag_id)
        win._reload_grid()
        assert "参赛候选" not in win._active_tag_filters
        assert len(win._current_photos) == 3
        assert "参赛候选" not in db.get_photo(p1).tags

        # Switching back to "全部照片" hides tag bar again
        win._on_nav_filter_selected(FilterQuery(), "全部照片")
        assert win.species_tag_bar.isHidden() is True
    finally:
        win.close()
        app.processEvents()
