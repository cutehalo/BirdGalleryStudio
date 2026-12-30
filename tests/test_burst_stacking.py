"""Tests for camera-native burst metadata extraction, two-level stacking, and MainWindow burst workflows."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from bird_gallery.db import GalleryDatabase
from bird_gallery.image_io import _extract_burst_tags_from_exifread, _parse_subsec_ms
from bird_gallery.models import ExifMetadata, PhotoRecord
from bird_gallery.stacking import (
    UNGROUPED_STACK_TOKEN,
    build_gallery_stacks,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _make_photo(
    folder: Path,
    name: str,
    *,
    is_raw: bool = False,
    taken_at: str | None = None,
    taken_at_ms: int | None = None,
    burst_group_id: str | None = None,
    burst_seq: int | None = None,
    release_mode: str | None = None,
    camera_make: str = "SONY",
    camera_model: str = "ILCE-6700",
    pick_flag: int = 0,
    manual_stack_id: str | None = None,
    is_stack_cover: bool = False,
    create_file: bool = False,
    color: tuple[int, int, int] = (70, 120, 150),
) -> PhotoRecord:
    p = folder / name
    if create_file:
        if is_raw:
            p.write_bytes(b"RAWDATA" * 8)
        else:
            Image.new("RGB", (64, 48), color=color).save(p, format="JPEG", quality=85)
    return PhotoRecord(
        file_path=str(p),
        folder_path=str(folder),
        file_name=name,
        file_ext=p.suffix.lower(),
        file_size=p.stat().st_size if p.exists() else 1024,
        file_mtime=p.stat().st_mtime if p.exists() else 1700000000.0,
        is_raw=is_raw,
        width=64,
        height=48,
        taken_date=(taken_at[:10] if taken_at else "2026-11-15"),
        exif=ExifMetadata(
            taken_at=taken_at,
            taken_at_ms=taken_at_ms,
            camera_make=camera_make,
            camera_model=camera_model,
            burst_group_id=burst_group_id,
            burst_seq=burst_seq,
            release_mode=release_mode,
        ),
        pick_flag=pick_flag,
        manual_stack_id=manual_stack_id,
        is_stack_cover=is_stack_cover,
        burst_exif_scanned=True,
    )


def test_sony_and_apple_burst_exif_parsing() -> None:
    assert _parse_subsec_ms("7") == 700
    assert _parse_subsec_ms("71") == 710
    assert _parse_subsec_ms("718") == 718
    assert _parse_subsec_ms("7189") == 718

    # Sony ILCE-6700 MakerNote Tag 0x203C (16-byte BurstUUID + 2 bytes + uint16 seq LE)
    uuid_bytes = list(bytes.fromhex("16335900591306d4dcfe23fffee1a9c3"))
    payload_frame2 = uuid_bytes + [1, 0, 2, 0, 0, 0, 0, 0]
    tags_sony = {
        "EXIF SubSecTimeOriginal": "873",
        "MakerNote ReleaseMode": "Continuous",
        "MakerNote SequenceNumber": "2",
        "MakerNote Tag 0x203C": SimpleNamespace(values=payload_frame2),
    }
    ms, bgid, seq, rel = _extract_burst_tags_from_exifread(tags_sony)
    assert ms == 873
    assert bgid == "sony:16335900591306d4dcfe23fffee1a9c3"
    assert seq == 2
    assert rel == "Continuous"

    # Explicit Normal single-shot without sequence number should not fabricate a burst group
    tags_single = {
        "EXIF SubSecTimeOriginal": "120",
        "MakerNote ReleaseMode": "Normal",
        "MakerNote Tag 0x203C": SimpleNamespace(values=uuid_bytes + [0, 0, 0, 0]),
    }
    ms_s, bgid_s, seq_s, rel_s = _extract_burst_tags_from_exifread(tags_single)
    assert ms_s == 120
    assert bgid_s is None
    assert seq_s is None
    assert rel_s == "Normal"

    # Apple iPhone BurstUUID
    tags_apple = {
        "EXIF SubSecTimeOriginal": "05",
        "MakerNote Tag 0x000B": "A1B2C3D4-E5F6-1234-5678-90ABCDEF1234",
    }
    ms_a, bgid_a, _seq_a, _rel_a = _extract_burst_tags_from_exifread(tags_apple)
    assert ms_a == 50
    assert bgid_a == "apple:a1b2c3d4-e5f6-1234-5678-90abcdef1234"


def test_two_level_burst_stacking_tiers_and_cover_selection(tmp_path: Path) -> None:
    # Group A: Sony native BurstUUID with JPG+RAW pairs (2 frames = 4 files)
    a1_jpg = _make_photo(
        tmp_path, "DSC05693.JPG", taken_at="2026-11-15T16:41:45", taken_at_ms=718,
        burst_group_id="sony:aaaa1111", burst_seq=1, release_mode="Continuous",
    )
    a1_raw = _make_photo(
        tmp_path, "DSC05693.ARW", is_raw=True, taken_at="2026-11-15T16:41:45", taken_at_ms=718,
        burst_group_id="sony:aaaa1111", burst_seq=1, release_mode="Continuous",
    )
    a2_jpg = _make_photo(
        tmp_path, "DSC05694.JPG", taken_at="2026-11-15T16:41:45", taken_at_ms=873,
        burst_group_id="sony:aaaa1111", burst_seq=2, release_mode="Continuous",
        pick_flag=1,  # Picked frame should automatically become burst cover
    )
    a2_raw = _make_photo(
        tmp_path, "DSC05694.ARW", is_raw=True, taken_at="2026-11-15T16:41:45", taken_at_ms=873,
        burst_group_id="sony:aaaa1111", burst_seq=2, release_mode="Continuous",
        pick_flag=1,
    )
    # Shot 0.76s later with a DIFFERENT camera BurstUUID -> MUST stay separate!
    b1_jpg = _make_photo(
        tmp_path, "DSC05695.JPG", taken_at="2026-11-15T16:41:46", taken_at_ms=632,
        burst_group_id="sony:bbbb2222", burst_seq=1, release_mode="Continuous",
    )

    # Tier 4 fallback: Two non-Sony photos without BurstUUID taken 400ms apart -> time burst
    t1 = _make_photo(
        tmp_path, "IMG_001.JPG", taken_at="2026-11-15T17:00:00", taken_at_ms=100,
        camera_make="CANON", camera_model="EOS R7",
    )
    t2 = _make_photo(
        tmp_path, "IMG_002.JPG", taken_at="2026-11-15T17:00:00", taken_at_ms=500,
        camera_make="CANON", camera_model="EOS R7",
    )
    t3_far = _make_photo(
        tmp_path, "IMG_003.JPG", taken_at="2026-11-15T17:00:05", taken_at_ms=0,
        camera_make="CANON", camera_model="EOS R7",
    )

    photos = [a1_jpg, a1_raw, a2_jpg, a2_raw, b1_jpg, t1, t2, t3_far]
    stacks, pair_cnt, burst_cnt = build_gallery_stacks(
        photos, stack_jpg_raw=True, stack_bursts=True
    )
    assert pair_cnt == 2
    assert burst_cnt == 2  # Group A (camera) + Group T (time)
    assert len(stacks) == 4  # [Group A collapsed, b1 single, Group T collapsed, t3_far single]

    st_a = stacks[0]
    assert st_a.is_burst_stack is True
    assert st_a.stack_source == "camera"
    assert st_a.burst_count == 2
    assert st_a.burst_badge == "⧉ 2"
    assert st_a.pair_badge == "JPG+RAW"
    assert st_a.primary.file_name == "DSC05694.JPG"  # Auto-picked cover!
    assert len(st_a.members) == 4
    assert len(st_a.frames) == 2

    # b1_jpg stayed separate despite being only 0.76s after a2_jpg
    assert stacks[1].primary.file_name == "DSC05695.JPG"
    assert stacks[1].is_burst_stack is False

    # Time-clustered Canon burst
    st_t = stacks[2]
    assert st_t.is_burst_stack is True
    assert st_t.stack_source == "time"
    assert st_t.burst_count == 2

    # Expanding Group A reveals both frames with 1/2 and 2/2 badges
    exp_stacks, _, _ = build_gallery_stacks(
        photos,
        stack_jpg_raw=True,
        stack_bursts=True,
        expanded_stack_ids={st_a.stack_id},
    )
    assert len(exp_stacks) == 5
    assert exp_stacks[0].is_expanded is True
    assert exp_stacks[0].burst_badge == "1/2"
    assert len(exp_stacks[0].members) == 2  # Only frame 1's JPG+RAW
    assert exp_stacks[1].burst_badge == "2/2"
    assert len(exp_stacks[1].members) == 2  # Only frame 2's JPG+RAW

    # Explicit ungrouping prevents auto-stacking
    a1_jpg.manual_stack_id = UNGROUPED_STACK_TOKEN
    a1_raw.manual_stack_id = UNGROUPED_STACK_TOKEN
    a2_jpg.manual_stack_id = UNGROUPED_STACK_TOKEN
    a2_raw.manual_stack_id = UNGROUPED_STACK_TOKEN
    un_stacks, _, un_burst_cnt = build_gallery_stacks(photos, stack_jpg_raw=True, stack_bursts=True)
    assert un_burst_cnt == 1  # Only Canon time burst remains
    assert len(un_stacks) == 5


def test_mainwindow_burst_workflows_cover_compare_manual_and_cull(tmp_path: Path, monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox

    from bird_gallery.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "burst_gui.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "photos"
    img_dir.mkdir()

    db = GalleryDatabase(db_path)
    # Create a 3-frame Sony JPG burst + 1 solo photo (JPG+RAW pair stacking removed)
    recs = [
        _make_photo(
            img_dir, "DSC01001.JPG", taken_at="2026-11-15T08:00:01", taken_at_ms=100,
            burst_group_id="sony:feed0001", burst_seq=1, release_mode="Continuous",
            create_file=True, color=(50, 90, 140),
        ),
        _make_photo(
            img_dir, "DSC01002.JPG", taken_at="2026-11-15T08:00:01", taken_at_ms=250,
            burst_group_id="sony:feed0001", burst_seq=2, release_mode="Continuous",
            pick_flag=1, create_file=True, color=(60, 150, 90),
        ),
        _make_photo(
            img_dir, "DSC01003.JPG", taken_at="2026-11-15T08:00:01", taken_at_ms=400,
            burst_group_id="sony:feed0001", burst_seq=3, release_mode="Continuous",
            create_file=True, color=(150, 90, 60),
        ),
        _make_photo(
            img_dir, "DSC02000.JPG", taken_at="2026-11-15T09:10:00", taken_at_ms=0,
            create_file=True, color=(120, 120, 120),
        ),
    ]
    for r in recs:
        db.upsert_photo(r)

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        # 4 files -> 2 visual items: 1 collapsed 3-frame burst + 1 solo photo
        assert len(win._current_stacks) == 2
        burst_st = next(st for st in win._current_stacks if st.is_burst_stack)
        assert burst_st.burst_count == 3
        assert burst_st.primary.file_name == "DSC01002.JPG"  # Picked frame is cover

        # Selecting the collapsed burst and invoking Compare sends all 3 burst frames!
        burst_row = next(i for i, st in enumerate(win._current_stacks) if st.is_burst_stack)
        win.grid_list.clearSelection()
        win.grid_list.item(burst_row).setSelected(True)
        cmp_stacks, l_idx, r_idx = win._build_compare_stacks_and_indices()
        assert len(cmp_stacks) == 3
        assert cmp_stacks[l_idx].primary.file_name == "DSC01002.JPG"
        assert l_idx != r_idx

        # Expand in-place -> 4 visual items (3 expanded frames + 1 solo)
        win.toggle_burst_stack_expanded(burst_st.stack_id)
        assert len(win._current_stacks) == 4
        frame3_st = next(st for st in win._current_stacks if st.primary.file_name == "DSC01003.JPG")
        assert frame3_st.is_expanded is True

        # Pin frame 3 as stack cover and collapse again -> frame 3 becomes cover!
        win.set_burst_stack_cover(frame3_st)
        win.toggle_burst_stack_expanded(burst_st.stack_id)
        assert len(win._current_stacks) == 2
        collapsed_after = next(st for st in win._current_stacks if st.is_burst_stack)
        assert collapsed_after.primary.file_name == "DSC01003.JPG"

        # Cull unpicked frames inside burst (auto-accept confirmation)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
        deleted = win.cull_unpicked_in_burst_stack(collapsed_after)
        # Unpicked: DSC01001.JPG + DSC01003.JPG = 2 files
        assert deleted == 2
        assert (img_dir / "DSC01002.JPG").exists()
        assert not (img_dir / "DSC01001.JPG").exists()
        assert not (img_dir / "DSC01003.JPG").exists()

        # Remaining: DSC01002.JPG + DSC02000.JPG -> manual merge into 1 stack!
        assert len(win._current_stacks) == 2
        win.merge_stacks_manually(list(win._current_stacks))
        assert len(win._current_stacks) == 1
        merged = win._current_stacks[0]
        assert merged.is_burst_stack is True
        assert merged.stack_source == "manual"
        assert merged.burst_count == 2

        # Ungroup manual stack -> back to 2 separate items
        win.ungroup_burst_stack(merged)
        assert len(win._current_stacks) == 2
    finally:
        win.close()
        app.processEvents()


def test_disk_folder_delete_burst_expand_pin_and_delete_preserves_scroll(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify:
    1. Deleting photos midway down a scrollable grid keeps scroll position & next surviving card.
    2. Expanding/collapsing a burst stack midway down pins the card without drifting to row 0.
    3. Disk Browser folder deletion moves folder to trash, removes DB records & tree node, and protects roots.
    """
    from PySide6.QtCore import QFile, Qt
    from PySide6.QtWidgets import QApplication, QTreeWidgetItem

    from bird_gallery.db import GalleryDatabase
    from bird_gallery.gui.main_window import MainWindow
    from bird_gallery.gui.navigator_panel import LazyDiskTreeWidget

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    def _make_jpg(path: Path) -> None:
        Image.new("RGB", (64, 48), color=(90, 130, 170)).save(path, format="JPEG", quality=85)

    img_dir = tmp_path / "gallery_scroll_test"
    img_dir.mkdir()
    del_sub = img_dir / "to_delete_folder"
    del_sub.mkdir()

    db_path = tmp_path / "scroll_test.db"
    thumb_dir = tmp_path / "thumbs"
    db = GalleryDatabase(db_path)

    # Create 40 solo photos (10s apart so they don't time-cluster) + 1 3-frame burst midway so grid scrolls
    for i in range(40):
        fname = f"IMG_{i:04d}.JPG"
        fp = img_dir / fname
        _make_jpg(fp)
        total_sec = i * 10
        sec = total_sec % 60
        minute = 10 + (total_sec // 60)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(fp),
                folder_path=str(img_dir),
                file_name=fname,
                file_ext=".jpg",
                file_size=fp.stat().st_size,
                file_mtime=fp.stat().st_mtime,
                is_raw=False,
                taken_date="2026-12-10",
                exif=ExifMetadata(
                    taken_at=f"2026-12-10T10:{minute:02d}:{sec:02d}",
                    taken_at_ms=0,
                    camera_model="ILCE-6700",
                ),
                burst_exif_scanned=True,
            )
        )

    # Add a 3-frame camera burst right at timestamp 10:13:05 (midway through the 40 solo photos)
    for seq in (1, 2, 3):
        fname = f"BURST_{seq}.JPG"
        fp = img_dir / fname
        _make_jpg(fp)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(fp),
                folder_path=str(img_dir),
                file_name=fname,
                file_ext=".jpg",
                file_size=fp.stat().st_size,
                file_mtime=fp.stat().st_mtime,
                is_raw=False,
                taken_date="2026-12-10",
                exif=ExifMetadata(
                    taken_at="2026-12-10T10:13:05",
                    taken_at_ms=seq * 100,
                    burst_group_id="sony:scrollburst",
                    burst_seq=seq,
                    camera_model="ILCE-6700",
                ),
                burst_exif_scanned=True,
            )
        )

    # Add 1 photo inside the subfolder to be deleted
    sub_img = del_sub / "SUB_001.JPG"
    _make_jpg(sub_img)
    db.upsert_photo(
        PhotoRecord(
            file_path=str(sub_img),
            folder_path=str(del_sub),
            file_name="SUB_001.JPG",
            file_ext=".jpg",
            file_size=sub_img.stat().st_size,
            file_mtime=sub_img.stat().st_mtime,
            is_raw=False,
            taken_date="2026-12-10",
        )
    )

    # Avoid polluting real OS Recycle Bin during automated tests: mock moveToTrash to unlink/rmtree in tmp_path
    import shutil

    def _fake_trash(path_str: str) -> bool:
        p = Path(path_str)
        if p.is_dir():
            shutil.rmtree(p)
            return True
        if p.is_file():
            p.unlink()
            return True
        return False

    monkeypatch.setattr(QFile, "moveToTrash", staticmethod(_fake_trash))

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        win.resize(1100, 620)
        win.show()
        win.set_stack_bursts_enabled(True)
        app.processEvents()

        sb = win.grid_list.verticalScrollBar()
        assert sb.maximum() > 300

        # 1. Scroll down and expand burst stack -> stays pinned, does NOT jump to top or row 0
        burst_row = next(i for i, s in enumerate(win._current_stacks) if s.is_burst_stack)
        burst_sid = win._current_stacks[burst_row].stack_id
        sb.setValue(min(sb.maximum(), max(200, (burst_row // 3) * 180)))
        app.processEvents()
        rect_before = win.grid_list.visualItemRect(win.grid_list.item(burst_row))

        win.toggle_burst_stack_expanded(burst_sid, anchor_row=burst_row)
        app.processEvents()
        sel_rows = [it.row for it in win.grid_list.selectedItems()]
        assert sel_rows and win._current_stacks[sel_rows[0]].stack_id == burst_sid
        rect_after = win.grid_list.visualItemRect(win.grid_list.item(sel_rows[0]))
        assert abs(rect_after.y() - rect_before.y()) <= 4

        # 2. Scroll to middle and delete a photo -> scroll position & nearby selection preserved (NOT reset to 0!)
        sb.setValue(sb.maximum() // 2)
        app.processEvents()
        scroll_before_del = sb.value()
        assert scroll_before_del > 150
        v_start, _v_end = win.grid_list.visible_row_range()
        del_row = max(v_start + 1, min(len(win._current_photos) - 2, v_start + 2))
        target_rec = win._current_photos[del_row]
        expected_next_path = win._current_photos[del_row + 1].file_path

        deleted = win._delete_photos_to_trash([target_rec], skip_confirm=True)
        app.processEvents()
        assert deleted == 1
        assert abs(sb.value() - scroll_before_del) <= 20
        cur_sel_rows = [it.row for it in win.grid_list.selectedItems()]
        assert cur_sel_rows and win._current_photos[cur_sel_rows[0]].file_path == expected_next_path

        # 3. Protected roots cannot be deleted; normal subfolder in Disk Browser can be trashed cleanly
        assert LazyDiskTreeWidget.is_protected_root("C:\\", "drive") is True
        assert LazyDiskTreeWidget.is_protected_root(str(del_sub), "folder") is False

        tree = win.navigator.fs_tree
        parent_node = QTreeWidgetItem(tree, [img_dir.name])
        parent_node.setData(0, Qt.ItemDataRole.UserRole, str(img_dir))
        tree.load_subdirectories_for_item(parent_node)
        assert parent_node.childCount() == 1

        ok = win._delete_disk_folder_to_trash(str(del_sub), skip_confirm=True)
        app.processEvents()
        assert ok is True
        assert not del_sub.exists()
        assert parent_node.childCount() == 0
        assert db.get_photo_by_path(str(sub_img)) is None
    finally:
        win.close()
        app.processEvents()


def test_burst_stacking_never_leaves_middle_frame_unstacked(tmp_path: Path) -> None:
    d = tmp_path / "burst_gap_fix"
    d.mkdir()

    # Case A: 3787 & 3789 have no BurstUUID (edited/time-gap), while middle 3788 has a single-frame BurstUUID
    p7 = _make_photo(
        d, "DSC03787-NR.JPG", taken_at="2026-11-15T10:05:12", taken_at_ms=100,
        camera_make="Sony Corporation", camera_model="ILCE-6700", burst_group_id=None,
    )
    p8 = _make_photo(
        d, "DSC03788.JPG", taken_at="2026-11-15T10:05:12", taken_at_ms=220,
        camera_make="SONY", camera_model="ILCE-6700", burst_group_id="sony:solo_mid_uuid", burst_seq=2,
        release_mode="Continuous",
    )
    p9 = _make_photo(
        d, "DSC03789-NR.JPG", taken_at="2026-11-15T10:05:12", taken_at_ms=340,
        camera_make="Sony Corporation", camera_model="ILCE-6700", burst_group_id=None,
    )
    st_a, _, bc_a = build_gallery_stacks([p7, p8, p9], stack_jpg_raw=False, stack_bursts=True)
    assert bc_a == 1
    assert len(st_a) == 1
    assert {m.file_name for m in st_a[0].members} == {"DSC03787-NR.JPG", "DSC03788.JPG", "DSC03789-NR.JPG"}

    # Case B: 3787 & 3789 share a camera BurstUUID, while middle 3788 lacks BurstUUID (un-backfilled/stripped)
    q7 = _make_photo(
        d, "DSC04787.JPG", taken_at="2026-11-15T11:00:01", taken_at_ms=100,
        camera_make="SONY", camera_model="ILCE-6700", burst_group_id="sony:pair_uuid", burst_seq=1,
        release_mode="Continuous",
    )
    q8 = _make_photo(
        d, "DSC04788.JPG", taken_at="2026-11-15T11:00:01", taken_at_ms=220,
        camera_make="SONY", camera_model="ILCE-6700", burst_group_id=None,
    )
    q9 = _make_photo(
        d, "DSC04789.JPG", taken_at="2026-11-15T11:00:01", taken_at_ms=340,
        camera_make="SONY", camera_model="ILCE-6700", burst_group_id="sony:pair_uuid", burst_seq=3,
        release_mode="Continuous",
    )
    st_b, _, bc_b = build_gallery_stacks([q7, q8, q9], stack_jpg_raw=False, stack_bursts=True)
    assert bc_b == 1
    assert len(st_b) == 1
    assert {m.file_name for m in st_b[0].members} == {"DSC04787.JPG", "DSC04788.JPG", "DSC04789.JPG"}
