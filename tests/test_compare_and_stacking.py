"""Tests for JPG+RAW same-stem pair stacking and synchronized dual-photo comparison studio."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox

from bird_gallery.gui.compare_dialog import ComparePhotosDialog
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.models import FilterQuery, PhotoRecord
from bird_gallery.stacking import (
    STACK_JPG_RAW_SETTING_KEY,
    PhotoStack,
    expand_stacks_to_photos,
    group_jpg_raw_stacks,
)


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _fake_rec(folder: Path, name: str, *, is_raw: bool) -> PhotoRecord:
    p = folder / name
    return PhotoRecord(
        file_path=str(p),
        folder_path=str(folder),
        file_name=name,
        file_ext=p.suffix.lower(),
        file_size=1024,
        file_mtime=1.0,
        is_raw=is_raw,
    )


def test_group_jpg_raw_stacks_pairs_same_stem_and_preserves_order(tmp_path: Path) -> None:
    r1_raw = _fake_rec(tmp_path, "DSC0001.ARW", is_raw=True)
    r1_jpg = _fake_rec(tmp_path, "DSC0001.JPG", is_raw=False)
    r2_jpg = _fake_rec(tmp_path, "DSC0002.JPG", is_raw=False)
    r3_raw = _fake_rec(tmp_path, "DSC0003.CR3", is_raw=True)

    stacks = group_jpg_raw_stacks([r1_raw, r2_jpg, r1_jpg, r3_raw], enabled=True)
    assert len(stacks) == 3
    assert stacks[0].primary.file_name == "DSC0001.JPG"
    assert stacks[0].is_jpg_raw_pair is True
    assert stacks[0].pair_badge == "JPG+RAW"
    assert len(stacks[0].members) == 2

    assert stacks[1].primary.file_name == "DSC0002.JPG"
    assert stacks[1].pair_badge == ""
    assert stacks[2].primary.file_name == "DSC0003.CR3"
    assert stacks[2].pair_badge == ""

    # Disabled keeps all 4 separate
    unstacked = group_jpg_raw_stacks([r1_raw, r2_jpg, r1_jpg, r3_raw], enabled=False)
    assert len(unstacked) == 4

    # Expanding selected primary includes both JPG and RAW
    smap = {st.primary.file_path: st for st in stacks}
    expanded = expand_stacks_to_photos([stacks[0].primary], smap)
    assert {m.file_name for m in expanded} == {"DSC0001.JPG", "DSC0001.ARW"}


def test_main_window_no_jpg_raw_stacking_keeps_files_separate(tmp_path: Path) -> None:
    app = _ensure_qapp()
    photos_dir = tmp_path / "burst"
    photos_dir.mkdir()
    jpg1 = photos_dir / "BIRD_01.jpg"
    raw1 = photos_dir / "BIRD_01.arw"
    jpg2 = photos_dir / "BIRD_02.jpg"
    Image.new("RGB", (480, 320), (40, 125, 130)).save(jpg1, quality=92)
    raw1.write_bytes(b"FAKE_RAW_BYTES")
    Image.new("RGB", (480, 320), (145, 90, 55)).save(jpg2, quality=92)

    win = MainWindow(db_path=tmp_path / "stack.db", thumbnail_dir=tmp_path / "thumbs")
    for p, is_raw in ((jpg1, False), (raw1, True), (jpg2, False)):
        rec = PhotoRecord(
            file_path=str(p),
            folder_path=str(photos_dir),
            file_name=p.name,
            file_ext=p.suffix.lower(),
            file_size=p.stat().st_size,
            file_mtime=p.stat().st_mtime,
            is_raw=is_raw,
            width=480,
            height=320,
            thumbnail_path=str(jpg1) if p == raw1 else str(p),
        )
        win.db.upsert_photo(rec)

    win.refresh_all()
    app.processEvents()

    # JPG+RAW pair stacking removed: all 3 files appear as separate cards without JPG+RAW badge
    assert not hasattr(win, "set_stack_jpg_raw_enabled")
    assert win.grid_list.count() == 3
    assert "JPG+RAW" not in win.lbl_view_count.text()

    # Selecting BIRD_01.jpg only selects that single file and tags only it
    row_jpg1 = next(i for i, p in enumerate(win._current_photos) if p.file_name == "BIRD_01.jpg")
    win.grid_list.clearSelection()
    win.grid_list.item(row_jpg1).setSelected(True)
    app.processEvents()

    sel = win._get_selected_photos()
    assert {p.file_name for p in sel} == {"BIRD_01.jpg"}

    win.inspector.edit_species.setText("普通翠鸟")
    win.inspector._apply_species()
    app.processEvents()
    by_name = {p.file_name: p for p in win.db.query_photos(FilterQuery())}
    assert by_name["BIRD_01.jpg"].effective_common_name_cn == "普通翠鸟"
    assert not by_name["BIRD_01.arw"].has_assigned_species

    # Deleting BIRD_01.jpg only deletes BIRD_01.jpg, preserving BIRD_01.arw
    trashed: list[str] = []

    def _fake_trash(path_str: str) -> bool:
        trashed.append(Path(path_str).name)
        Path(path_str).unlink(missing_ok=True)
        return True

    row_jpg1 = next(i for i, p in enumerate(win._current_photos) if p.file_name == "BIRD_01.jpg")
    win.grid_list.clearSelection()
    win.grid_list.item(row_jpg1).setSelected(True)
    app.processEvents()

    with (
        patch("bird_gallery.gui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes),
        patch("bird_gallery.gui.main_window.QFile.moveToTrash", side_effect=_fake_trash),
    ):
        win._shortcut_delete_photos()
        app.processEvents()

    assert set(trashed) == {"BIRD_01.jpg"}
    assert win.grid_list.count() == 2
    assert win.db.get_stats()["total_photos"] == 2

    win.close()
    app.processEvents()


def test_compare_photos_dialog_synced_zoom_step_swap_and_delete(tmp_path: Path) -> None:
    app = _ensure_qapp()
    photos_dir = tmp_path / "cmp"
    photos_dir.mkdir()
    stacks: list[PhotoStack] = []
    for idx, color in enumerate(((45, 130, 120), (140, 95, 50), (70, 95, 160)), start=1):
        p = photos_dir / f"shot_{idx}.jpg"
        Image.new("RGB", (800, 600), color).save(p, quality=92)
        rec = PhotoRecord(
            file_path=str(p),
            folder_path=str(photos_dir),
            file_name=p.name,
            file_ext=".jpg",
            file_size=p.stat().st_size,
            file_mtime=p.stat().st_mtime,
            is_raw=False,
            width=800,
            height=600,
            thumbnail_path=str(p),
        )
        stacks.append(PhotoStack(primary=rec, members=[rec]))

    deleted_names: list[str] = []
    picked_events: list[tuple[str, int]] = []

    def _on_del(st: PhotoStack) -> bool:
        deleted_names.append(st.primary.file_name)
        return True

    def _on_pick(st: PhotoStack, flag: int) -> None:
        picked_events.append((st.primary.file_name, flag))

    dlg = ComparePhotosDialog(
        None,
        stacks,
        initial_left_idx=0,
        initial_right_idx=1,
        on_delete_stack=_on_del,
        on_pick_stack=_on_pick,
    )
    dlg.resize(1200, 760)
    # Wait briefly for async full-res decode workers to finish
    deadline = time.time() + 5.0
    while (dlg.left_canvas._full_qimage is None or dlg.right_canvas._full_qimage is None) and time.time() < deadline:
        app.processEvents()
        time.sleep(0.03)

    assert dlg.left_canvas._full_qimage is not None
    assert dlg.right_canvas._full_qimage is not None
    assert dlg.burst_strip.count() == 3

    # Synchronized zoom: zooming left to 2.0 automatically syncs right to 2.0
    dlg.zoom_both(2.0)
    app.processEvents()
    assert abs(dlg.left_canvas.zoom_factor - 2.0) < 0.05
    assert abs(dlg.right_canvas.zoom_factor - 2.0) < 0.05

    dlg.left_canvas.set_zoom_level(1.5, emit=True)
    app.processEvents()
    assert abs(dlg.right_canvas.zoom_factor - 1.5) < 0.05

    # Step right candidate from shot_2 -> shot_3, then swap sides
    dlg.step_right(1)
    assert dlg._stack_for_side("right").primary.file_name == "shot_3.jpg"
    dlg.swap_sides()
    assert dlg._stack_for_side("left").primary.file_name == "shot_3.jpg"
    assert dlg._stack_for_side("right").primary.file_name == "shot_1.jpg"

    # Pick-flag buttons removed from compare studio
    assert not hasattr(dlg, "btn_left_pick")
    assert not hasattr(dlg, "btn_right_pick")

    # Delete right side -> invokes callback and shrinks burst to 2
    dlg._delete_side("right")
    app.processEvents()
    assert deleted_names == ["shot_1.jpg"]
    assert len(dlg.stacks) == 2

    dlg.close()
    app.processEvents()
