"""Tests for Cross-Photo Metadata Copy / Paste (Ctrl+Shift+C / Ctrl+Shift+V)."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.command_palette import build_command_palette_entries
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.metadata_clipboard_dialog import CopyMetadataDialog
from bird_gallery.metadata_clipboard import (
    ALL_METADATA_FIELDS,
    METADATA_FIELD_ALBUMS,
    METADATA_FIELD_LOCATION,
    METADATA_FIELD_SPECIES,
    METADATA_FIELD_TAGS,
    apply_photo_metadata_payload,
    extract_photo_metadata_payload,
)
from bird_gallery.models import ExifMetadata, PhotoRecord


def _make_sample_jpg(path: Path, color: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 90), color=color).save(path, "JPEG")
    return path


def _seed_photo(
    db: GalleryDatabase,
    img_path: Path,
    *,
    taken_date: str = "2026-10-15",
    gps: tuple[float, float] | None = None,
) -> int:
    st = img_path.stat()
    rec = PhotoRecord(
        file_path=str(img_path),
        folder_path=str(img_path.parent),
        file_name=img_path.name,
        file_ext=".jpg",
        file_size=st.st_size,
        file_mtime=st.st_mtime,
        is_raw=False,
        width=120,
        height=90,
        taken_date=taken_date,
        exif=ExifMetadata(
            taken_at=f"{taken_date}T08:30:00",
            gps_lat=gps[0] if gps else None,
            gps_lon=gps[1] if gps else None,
        ),
    )
    return db.upsert_photo(rec)


def test_metadata_payload_extract_selective_paste_merge_and_replace(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "meta_clip.db")
    p_src = _make_sample_jpg(tmp_path / "photos" / "SRC.JPG", (30, 120, 90))
    p_dst1 = _make_sample_jpg(tmp_path / "photos" / "DST1.JPG", (90, 90, 90))
    p_dst2 = _make_sample_jpg(tmp_path / "photos" / "DST2.JPG", (120, 80, 60))

    src_id = _seed_photo(db, p_src, taken_date="2026-10-01", gps=(40.0156, 116.3912))
    dst1_id = _seed_photo(db, p_dst1, taken_date="2026-10-20", gps=(22.5210, 113.9980))
    dst2_id = _seed_photo(db, p_dst2, taken_date="2026-10-22", gps=None)

    # Populate rich multi-species, location, tags, albums on SRC
    db.batch_set_species_list(
        [src_id],
        [
            ("普通翠鸟", "Alcedo atthis", "Common Kingfisher", "佛法僧目", "翠鸟科"),
            ("白鹭", "Egretta garzetta", "Little Egret", "鹈形目", "鹭科"),
        ],
    )
    db.batch_update_attributes(
        [src_id],
        location_name="北京·奥森公园",
        location_province="北京",
        location_city="朝阳区",
        ebird_loc_id="L2586431",
        set_lat=40.0156,
        set_lon=116.3912,
        manual_date="2026-10-01",
    )

    tags = db.list_tag_definitions()
    assert len(tags) >= 2
    t1, t2 = tags[0], tags[1]
    db.apply_tag_changes_to_photos([src_id], add_tag_ids=[t1.tag_id])
    db.apply_tag_changes_to_photos([dst1_id], add_tag_ids=[t2.tag_id])

    alb1 = db.create_album("年度精选")
    alb2 = db.create_album("保留原相册")
    db.add_photos_to_album(alb1.album_id, [src_id])
    db.add_photos_to_album(alb2.album_id, [dst1_id])

    src_rec = db.get_photos_by_ids([src_id])[src_id]
    payload = extract_photo_metadata_payload(db, src_rec)

    assert len(payload.species_tuples) == 2
    assert payload.location_name == "北京·奥森公园"
    assert payload.ebird_loc_id == "L2586431"
    assert payload.tag_ids == [t1.tag_id]
    assert payload.album_ids == [alb1.album_id]
    assert "date" not in ALL_METADATA_FIELDS
    assert payload.selected_fields == {
        METADATA_FIELD_SPECIES,
        METADATA_FIELD_LOCATION,
        METADATA_FIELD_TAGS,
        METADATA_FIELD_ALBUMS,
    }

    # 1. Selective paste (species + tags merge + albums merge — date & location untouched on DST1)
    payload.selected_fields = {METADATA_FIELD_SPECIES, METADATA_FIELD_TAGS, METADATA_FIELD_ALBUMS}
    payload.replace_tags = False
    payload.replace_albums = False
    res = apply_photo_metadata_payload(db, [dst1_id, dst2_id], payload)
    assert res["updated_count"] == 2

    reloaded = db.get_photos_by_ids([dst1_id, dst2_id])
    assert reloaded[dst1_id].all_species_cn == ["普通翠鸟", "白鹭"]
    assert reloaded[dst2_id].all_species_cn == ["普通翠鸟", "白鹭"]
    # DST1 kept its original date, GPS, existing tag t2 (merged with t1), and existing album alb2 (merged with alb1)
    assert reloaded[dst1_id].taken_date == "2026-10-20"
    assert reloaded[dst1_id].location_name == ""
    assert reloaded[dst1_id].exif.gps_lat == 22.5210
    assert set(reloaded[dst1_id].tags) == {t1.name, t2.name}
    assert set(reloaded[dst1_id].album_ids) == {alb1.album_id, alb2.album_id}

    # 2. Replace mode for tags & albums + paste location (target's intrinsic shooting date ALWAYS preserved!)
    payload.selected_fields = {
        METADATA_FIELD_LOCATION,
        METADATA_FIELD_TAGS,
        METADATA_FIELD_ALBUMS,
    }
    payload.replace_tags = True
    payload.replace_albums = True
    apply_photo_metadata_payload(db, [dst1_id], payload)

    d1_after = db.get_photos_by_ids([dst1_id])[dst1_id]
    assert d1_after.location_name == "北京·奥森公园"
    assert d1_after.location_province == "北京"
    assert d1_after.ebird_loc_id == "L2586431"
    assert d1_after.exif.gps_lat == 40.0156
    assert d1_after.taken_date == "2026-10-20"  # Intrinsic shooting date never overwritten!
    assert d1_after.tags == [t1.name]
    assert d1_after.album_ids == [alb1.album_id]

    # 3. Copying a location WITHOUT GPS must NOT wipe target photo's existing camera GPS
    payload_no_gps = extract_photo_metadata_payload(db, src_rec)
    payload_no_gps.gps_lat = None
    payload_no_gps.gps_lon = None
    payload_no_gps.location_name = "上海·南汇东滩"
    payload_no_gps.selected_fields = {METADATA_FIELD_LOCATION}
    apply_photo_metadata_payload(db, [dst1_id], payload_no_gps)
    d1_gps_safe = db.get_photos_by_ids([dst1_id])[dst1_id]
    assert d1_gps_safe.location_name == "上海·南汇东滩"
    assert d1_gps_safe.exif.gps_lat == 40.0156


def test_copy_metadata_dialog_mainwindow_paste_undo_and_command_palette(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "gui_clip.db"
    db = GalleryDatabase(db_path)

    p1 = _make_sample_jpg(tmp_path / "shoot" / "BIRD_A.JPG", (40, 130, 110))
    p2 = _make_sample_jpg(tmp_path / "shoot" / "BIRD_B.JPG", (70, 90, 120))
    p3 = _make_sample_jpg(tmp_path / "shoot" / "BIRD_C.JPG", (110, 80, 90))
    id1 = _seed_photo(db, p1, taken_date="2026-11-05")
    id2 = _seed_photo(db, p2, taken_date="2026-11-06")
    id3 = _seed_photo(db, p3, taken_date="2026-11-07")

    db.batch_assign_species(
        [id1],
        common_name_cn="红隼",
        scientific_name="Falco tinnunculus",
        common_name_en="Common Kestrel",
        order_cn="隼形目",
        family_cn="隼科",
    )
    db.batch_update_attributes(
        [id1],
        location_name="深圳·深圳湾公园",
        location_province="广东",
        location_city="深圳市",
    )
    alb = db.create_album("猛禽集")
    db.add_photos_to_album(alb.album_id, [id1])

    win = MainWindow(db_path=db_path, theme_already_applied=True)
    try:
        # 1. Verify CopyMetadataDialog shows ONLY 4 curatable fields (no date!) and auto-checks non-empty ones
        rec1 = win.db.get_photos_by_ids([id1])[id1]
        raw_payload = extract_photo_metadata_payload(win.db, rec1, taxonomy=win.taxonomy)
        dlg = CopyMetadataDialog(win, raw_payload, taxonomy=win.taxonomy)
        assert list(dlg._checkboxes.keys()) == [
            METADATA_FIELD_SPECIES,
            METADATA_FIELD_LOCATION,
            METADATA_FIELD_TAGS,
            METADATA_FIELD_ALBUMS,
        ]
        assert dlg._checkboxes[METADATA_FIELD_SPECIES].isChecked() is True
        assert dlg._checkboxes[METADATA_FIELD_LOCATION].isChecked() is True
        assert dlg._checkboxes[METADATA_FIELD_ALBUMS].isChecked() is True
        assert dlg._checkboxes[METADATA_FIELD_TAGS].isChecked() is False

        dlg._select_none()
        assert dlg.btn_copy.isEnabled() is False
        dlg._select_non_empty()
        assert dlg.btn_copy.isEnabled() is True
        built = dlg.build_selected_payload()
        assert built.selected_fields == {
            METADATA_FIELD_SPECIES,
            METADATA_FIELD_LOCATION,
            METADATA_FIELD_ALBUMS,
        }
        dlg.close()

        # 2. Populate MainWindow clipboard and verify Command Palette shows live summary
        win._metadata_clipboard = built
        entries, _dyn_search = build_command_palette_entries(win)
        by_id = {e.entry_id: e for e in entries}
        assert "act:copy_metadata" in by_id
        assert "act:paste_metadata" in by_id
        assert "红隼" in by_id["act:paste_metadata"].subtitle

        # 3. Paste onto BIRD_B and BIRD_C in ONE batch
        recs_targets = [win.db.get_photos_by_ids([id2, id3])[k] for k in (id2, id3)]
        cnt = win.paste_photo_metadata(recs_targets)
        assert cnt == 2

        after = win.db.get_photos_by_ids([id2, id3])
        for tid, orig_date in ((id2, "2026-11-06"), (id3, "2026-11-07")):
            assert after[tid].all_species_cn == ["红隼"]
            assert after[tid].location_name == "深圳·深圳湾公园"
            assert after[tid].album_ids == [alb.album_id]
            assert after[tid].taken_date == orig_date  # Date was NOT selected -> preserved!

        # 4. Single Ctrl+Z reverts BOTH target photos losslessly!
        assert win.undo_manager.can_undo is True
        win.trigger_undo()
        app.processEvents()
        reverted = win.db.get_photos_by_ids([id2, id3])
        for tid in (id2, id3):
            assert reverted[tid].has_assigned_species is False
            assert reverted[tid].location_name == ""
            assert reverted[tid].album_ids == []
    finally:
        win.close()
        app.processEvents()
