"""Regression tests for Audit Batch 1: Core DB, stacking, image IO, species sorting, catalog maintenance."""

from __future__ import annotations

import io
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from bird_gallery import catalog_maintenance as cm
from bird_gallery.db import GalleryDatabase
from bird_gallery.image_io import _load_raw_preview, _normalize_exif_datetime
from bird_gallery.models import ExifMetadata, FilterQuery, PhotoRecord, format_gps_bucket
from bird_gallery.species_sorting import sort_photos_by_species_taxonomy
from bird_gallery.stacking import _frame_timestamp_ms, build_gallery_stacks, PhotoStack
from bird_gallery.taxonomy import TaxonomyMapper


def _make_rec(
    tmp_path: Path,
    name: str,
    *,
    taken_at: str | None = None,
    taken_at_ms: int | None = None,
    taken_date: str | None = None,
    file_mtime: float = 1700000000.0,
    is_raw: bool = False,
    width: int = 800,
    height: int = 600,
    thumb: str | None = None,
    burst_group_id: str | None = None,
    burst_seq: int | None = None,
    release_mode: str | None = None,
    gps_lat: float | None = None,
    gps_lon: float | None = None,
    has_bird: bool = False,
    primary_cn: str = "",
    primary_sci: str = "",
    primary_ord: str = "",
    primary_fam: str = "",
    manual_cn: str | None = None,
    manual_sci: str | None = None,
) -> PhotoRecord:
    p = tmp_path / name
    return PhotoRecord(
        file_path=str(p),
        folder_path=str(tmp_path),
        file_name=name,
        file_ext=p.suffix.lower() or ".jpg",
        file_size=2048,
        file_mtime=file_mtime,
        is_raw=is_raw,
        width=width,
        height=height,
        thumbnail_path=thumb,
        taken_date=taken_date,
        has_bird=has_bird,
        primary_common_name_cn=primary_cn,
        primary_scientific_name=primary_sci,
        primary_order_cn=primary_ord,
        primary_family_cn=primary_fam,
        manual_common_name_cn=manual_cn,
        manual_scientific_name=manual_sci,
        exif=ExifMetadata(
            taken_at=taken_at,
            taken_at_ms=taken_at_ms,
            camera_make="SONY",
            camera_model="ILCE-6700",
            burst_group_id=burst_group_id,
            burst_seq=burst_seq,
            release_mode=release_mode,
            gps_lat=gps_lat,
            gps_lon=gps_lon,
        ),
        burst_exif_scanned=True,
    )


def test_stacking_1970_timestamps_and_tier3_tier4_guards(tmp_path: Path) -> None:
    # P0 #5: 1970-01-01 and pre-1970 EXIF timestamps must never raise OSError on Windows
    r_1970 = _make_rec(tmp_path, "A1970.JPG", taken_at="1970-01-01T00:00:00", taken_at_ms=100)
    r_1969 = _make_rec(tmp_path, "A1969.JPG", taken_at="1969-12-31T23:59:59", taken_at_ms=500)
    assert _frame_timestamp_ms(PhotoStack(primary=r_1970, members=[r_1970])) == 100
    assert _frame_timestamp_ms(PhotoStack(primary=r_1969, members=[r_1969])) == -500
    stacks_old, _, bc_old = build_gallery_stacks([r_1969, r_1970], stack_jpg_raw=False, stack_bursts=True)
    assert bc_old == 1 and len(stacks_old) == 1

    # P1 #35a: Tier 4 must NOT merge two frames carrying DIFFERENT single-survivor BurstUUIDs
    u1 = _make_rec(
        tmp_path, "B1.JPG", taken_at="2026-05-01T09:00:00", taken_at_ms=100,
        burst_group_id="sony:uuid_aaa", burst_seq=1, release_mode="Continuous",
    )
    u2 = _make_rec(
        tmp_path, "B2.JPG", taken_at="2026-05-01T09:00:00", taken_at_ms=300,
        burst_group_id="sony:uuid_bbb", burst_seq=1, release_mode="Continuous",
    )
    stacks_u, _, bc_u = build_gallery_stacks([u1, u2], stack_jpg_raw=False, stack_bursts=True)
    assert bc_u == 0
    assert len(stacks_u) == 2

    # P1 #35b: Tier 3 must NOT split a burst when an edited derivative duplicates burst_seq with same timestamp
    s1 = _make_rec(
        tmp_path, "S1.JPG", taken_at="2026-05-01T10:00:00", taken_at_ms=100,
        burst_seq=1, release_mode="Continuous",
    )
    s2 = _make_rec(
        tmp_path, "S2.JPG", taken_at="2026-05-01T10:00:00", taken_at_ms=250,
        burst_seq=2, release_mode="Continuous",
    )
    s2_edit = _make_rec(
        tmp_path, "S2-Edit.JPG", taken_at="2026-05-01T10:00:00", taken_at_ms=250,
        burst_seq=2, release_mode="Continuous",
    )
    s3 = _make_rec(
        tmp_path, "S3.JPG", taken_at="2026-05-01T10:00:00", taken_at_ms=400,
        burst_seq=3, release_mode="Continuous",
    )
    stacks_s, _, bc_s = build_gallery_stacks([s1, s2, s2_edit, s3], stack_jpg_raw=False, stack_bursts=True)
    assert bc_s == 1
    assert len(stacks_s) == 1
    assert stacks_s[0].burst_count == 4


def test_linux_mount_detection_run_media_and_ismount(monkeypatch) -> None:
    monkeypatch.setattr(cm.os, "name", "posix")
    monkeypatch.setattr(cm.sys, "platform", "linux")
    assert cm._volume_root_key("/run/media/alice/SDCARD/DCIM/1.JPG").replace("\\", "/") == "/run/media/alice/SDCARD"
    assert cm._volume_root_key("/mnt/nas_birds/2026/a.jpg").replace("\\", "/") == "/mnt/nas_birds"

    # Persistent empty /mnt/nas_birds exists on disk but is NOT mounted -> must return False
    monkeypatch.setattr(cm.os.path, "exists", lambda _p: True)
    monkeypatch.setattr(cm.os.path, "ismount", lambda _p: False)
    assert cm.is_volume_mounted("/mnt/nas_birds/2026/a.jpg") is False
    assert cm.is_volume_mounted("/run/media/alice/SDCARD/DCIM/1.JPG") is False

    # When mounted -> True
    monkeypatch.setattr(
        cm.os.path,
        "ismount",
        lambda p: str(p).replace("\\", "/") == "/run/media/alice/SDCARD",
    )
    assert cm.is_volume_mounted("/run/media/alice/SDCARD/DCIM/1.JPG") is True


def test_exif_datetime_normalization_and_raw_preview_fallback(tmp_path: Path, monkeypatch) -> None:
    assert _normalize_exif_datetime("0000:00:00 00:00:00") is None
    assert _normalize_exif_datetime("0000-00-00") is None
    assert _normalize_exif_datetime("2026-05-01 08:15:30") == "2026-05-01T08:15:30"
    assert _normalize_exif_datetime("2026:05:01 08:15:30\x00") == "2026-05-01T08:15:30"
    assert _normalize_exif_datetime("2026:99:99 12:00:00") is None

    # Mock rawpy: corrupt JPEG thumb falls back to postprocess, and BITMAP thumb respects raw.sizes.flip=6 (90° CW)
    class _FakeThumbFormat:
        JPEG = "jpeg"
        BITMAP = "bitmap"

    class _FakeNoThumb(Exception):
        pass

    class _FakeUnsupported(Exception):
        pass

    raw_file = tmp_path / "test.arw"
    raw_file.write_bytes(b"RAW")

    # Case 1: corrupt JPEG thumb -> falls back cleanly to half-size postprocess
    class _CorruptRaw:
        sizes = SimpleNamespace(flip=0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_thumb(self):
            return SimpleNamespace(format=_FakeThumbFormat.JPEG, data=b"NOT_A_VALID_JPEG")

        def postprocess(self, **_kw):
            return np.full((24, 32, 3), 120, dtype=np.uint8)

    fake_rawpy = SimpleNamespace(
        ThumbFormat=_FakeThumbFormat,
        LibRawNoThumbnailError=_FakeNoThumb,
        LibRawUnsupportedThumbnailError=_FakeUnsupported,
        imread=lambda _p: _CorruptRaw(),
    )
    monkeypatch.setitem(sys.modules, "rawpy", fake_rawpy)
    img1 = _load_raw_preview(raw_file)
    assert img1.size == (32, 24)

    # Case 2: BITMAP landscape 40x20 with flip=6 (90° CW) -> becomes portrait 20x40
    class _FlipRaw(_CorruptRaw):
        sizes = SimpleNamespace(flip=6)

        def extract_thumb(self):
            return SimpleNamespace(
                format=_FakeThumbFormat.BITMAP,
                data=np.zeros((20, 40, 3), dtype=np.uint8),
            )

    fake_rawpy.imread = lambda _p: _FlipRaw()
    img2 = _load_raw_preview(raw_file)
    assert img2.size == (20, 40)


def test_db_core_fixes_batch1(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "core_b1.db")

    # 1. P0 #8: apply_tag_changes_to_photos across 1,100 photos without SQLite param crash
    tags = db.list_tag_definitions()
    t1 = tags[0].tag_id if tags else db.create_tag_definition("测试", "飞版").tag_id
    pids = db.upsert_photos_batch([_make_rec(tmp_path, f"T_{i:04d}.JPG", taken_date="2026-05-01") for i in range(1100)])
    db.apply_tag_changes_to_photos(pids, add_tag_ids=[t1])
    removed = db.apply_tag_changes_to_photos(pids, remove_tag_ids=[t1])
    assert removed == 1100

    # 2. P1 #32: eff_ts_sql preserves file_mtime HH:MM:SS for EXIF-less photos even when taken_date is set
    db2 = GalleryDatabase(tmp_path / "time_sort.db")
    base_dt = datetime(2026, 6, 15, 8, 0, 0)
    m_early = time.mktime(base_dt.timetuple())
    m_late = m_early + 3600  # 09:00:00 same day
    db2.upsert_photo(_make_rec(tmp_path, "Z_EARLY.JPG", taken_at=None, taken_date="2026-06-15", file_mtime=m_early))
    db2.upsert_photo(_make_rec(tmp_path, "A_LATE.JPG", taken_at=None, taken_date="2026-06-15", file_mtime=m_late))
    res_desc = db2.query_photos(FilterQuery(sort_by="taken_at_desc"))
    assert [r.file_name for r in res_desc] == ["A_LATE.JPG", "Z_EARLY.JPG"]
    res_asc = db2.query_photos(FilterQuery(sort_by="taken_at_asc"))
    assert [r.file_name for r in res_asc] == ["Z_EARLY.JPG", "A_LATE.JPG"]

    # 3. P1 #33: clearing manual_date restores taken_date from taken_at
    pid_md = db2.upsert_photo(
        _make_rec(tmp_path, "MD.JPG", taken_at="2026-04-10T10:20:30", taken_date="2026-04-10")
    )
    db2.batch_update_attributes([pid_md], manual_date="2026-01-02T12:00:00")
    rec_md = db2.get_photo(pid_md)
    assert rec_md is not None and rec_md.manual_date == "2026-01-02" and rec_md.taken_date == "2026-01-02"
    db2.batch_update_attributes([pid_md], manual_date="")
    rec_md2 = db2.get_photo(pid_md)
    assert rec_md2 is not None and rec_md2.manual_date is None and rec_md2.taken_date == "2026-04-10"

    # 4. P1 #34: species reassignment clears stale primary_* (no ghost search) & update_review preserves pick_flag
    pid_sp = db2.upsert_photo(
        _make_rec(
            tmp_path, "SP.JPG", has_bird=True,
            primary_cn="普通翠鸟", primary_sci="Alcedo atthis",
            primary_ord="佛法僧目", primary_fam="翠鸟科",
        )
    )
    db2.batch_assign_species([pid_sp], common_name_cn="自定义鸟", scientific_name="", order_cn="", family_cn="")
    rec_sp = db2.get_photo(pid_sp)
    assert rec_sp is not None
    assert rec_sp.primary_common_name_cn == "自定义鸟"
    assert rec_sp.primary_order_cn == ""
    assert db2.query_photos(FilterQuery(keyword="普通翠鸟")) == []

    db2.update_review(pid_sp, pick_flag=1)
    db2.update_review(pid_sp, is_rejected=False, manual_common_name_cn="白鹭")
    rec_sp2 = db2.get_photo(pid_sp)
    assert rec_sp2 is not None and rec_sp2.pick_flag == 1 and rec_sp2.has_bird is True

    # 5. P1 #36: re-upserting preserves thumbnail_path, RAW dimensions, and has_bird
    pid_raw = db2.upsert_photo(
        _make_rec(
            tmp_path, "RAW1.ARW", is_raw=True, width=6000, height=4000,
            thumb=str(tmp_path / "t.jpg"), has_bird=True,
        )
    )
    db2.upsert_photo(_make_rec(tmp_path, "RAW1.ARW", is_raw=True, width=0, height=0, thumb=None, has_bird=False))
    rec_raw = db2.get_photo(pid_raw)
    assert rec_raw is not None
    assert rec_raw.thumbnail_path == str(tmp_path / "t.jpg")
    assert rec_raw.width == 6000 and rec_raw.height == 4000
    assert rec_raw.has_bird is True

    # 6. P1 #37: GPS bucket filter paginates AFTER bucket matching
    db3 = GalleryDatabase(tmp_path / "gps_page.db")
    target_bucket = format_gps_bucket(31.23, 121.47)
    for i in range(15):
        db3.upsert_photo(_make_rec(tmp_path, f"OTHER_{i:02d}.JPG", taken_at=f"2026-07-01T12:00:{i:02d}", gps_lat=39.90, gps_lon=116.40))
    db3.upsert_photo(_make_rec(tmp_path, "SH_TARGET.JPG", taken_at="2026-07-01T08:00:00", gps_lat=31.23, gps_lon=121.47))
    found = db3.query_photos(FilterQuery(location_key=target_bucket, sort_by="taken_at_desc", limit=5, offset=0))
    assert [r.file_name for r in found] == ["SH_TARGET.JPG"]

    # 7. P1 #38: inherit_photo_metadata syncs taken_date with manual_date and is_rejected with pick_flag=-1
    src_id = db3.upsert_photo(_make_rec(tmp_path, "SRC.JPG", taken_date="2025-12-20"))
    db3.batch_update_attributes([src_id], manual_date="2025-12-20", pick_flag=-1)
    dst_id = db3.upsert_photo(_make_rec(tmp_path, "DST.JPG", taken_date="2026-05-01"))
    db3.inherit_photo_metadata(src_id, dst_id)
    dst_rec = db3.get_photo(dst_id)
    assert dst_rec is not None
    assert dst_rec.manual_date == "2025-12-20" and dst_rec.taken_date == "2025-12-20"
    assert dst_rec.pick_flag == -1 and dst_rec.is_rejected is True


def test_species_sorting_resolves_aliases_and_ignores_stale_order_family(tmp_path: Path) -> None:
    tax = TaxonomyMapper()
    r1 = _make_rec(
        tmp_path, "G1.JPG", has_bird=True, manual_cn="金鸻",
        primary_cn="金鸻", primary_ord="错误的目", primary_fam="错误的科",
    )
    r2 = _make_rec(
        tmp_path, "G2.JPG", has_bird=True, manual_cn="金斑鸻",
        primary_cn="金斑鸻", primary_ord="", primary_fam="",
    )
    r3 = _make_rec(
        tmp_path, "SPARROW.JPG", has_bird=True, manual_cn="树麻雀",
        primary_cn="树麻雀", primary_ord="雀形目", primary_fam="雀科",
    )
    # 鸻形目 (Pluvialis fulva: 金鸻/金斑鸻) comes before 雀形目 (Passer montanus: 树麻雀)
    ordered = sort_photos_by_species_taxonomy([r3, r2, r1], taxonomy=tax)
    assert [r.file_name for r in ordered] == ["G2.JPG", "G1.JPG", "SPARROW.JPG"]
