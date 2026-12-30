"""Tests for Taxonomy Species Sorting (Order -> Family -> Species) and Floating Circular Bird Sprite Scrubber."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QWidget

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.command_palette import build_command_palette_entries
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.species_scrubber import GridSpeciesScrubberOverlay, build_species_runs
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.models import ExifMetadata, PhotoRecord
from bird_gallery.species_sorting import build_taxonomy_rank_maps, sort_photos_by_species_taxonomy
from bird_gallery.taxonomy import TaxonomyMapper


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_jpg(path: Path, color: tuple[int, int, int] = (40, 80, 60)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 90), color).save(path, "JPEG", quality=90)
    return path


def _make_record(
    img_path: Path,
    *,
    species_cn: str = "",
    taken_at: str = "2026-12-30T08:00:00",
) -> PhotoRecord:
    st = img_path.stat()
    return PhotoRecord(
        file_path=str(img_path),
        folder_path=str(img_path.parent),
        file_name=img_path.name,
        file_ext=".jpg",
        file_size=st.st_size,
        file_mtime=st.st_mtime,
        is_raw=False,
        width=120,
        height=90,
        taken_date="2026-12-30",
        primary_common_name_cn=species_cn,
        exif=ExifMetadata(taken_at=taken_at),
    )


def test_sort_photos_by_species_taxonomy_rules(tmp_path: Path) -> None:
    tax = TaxonomyMapper()
    ranks = build_taxonomy_rank_maps(tax)

    p1 = _make_jpg(tmp_path / "Z_UN1.JPG")
    p2 = _make_jpg(tmp_path / "A_UN2.JPG")
    p3 = _make_jpg(tmp_path / "M_UN3.JPG")

    # 1. Directory with ZERO classified photos -> exact original order preserved untouched
    unclassified = [_make_record(p1), _make_record(p2), _make_record(p3)]
    res_none = sort_photos_by_species_taxonomy(unclassified, tax, rank_maps=ranks)
    assert [r.file_name for r in res_none] == ["Z_UN1.JPG", "A_UN2.JPG", "M_UN3.JPG"]

    # 2. Partial classification -> classified photos move to front in Order->Family->Species order,
    #    unclassified photos remain at the back in their original relative order
    p_tit = _make_jpg(tmp_path / "TIT.JPG")          # 大山雀 (雀形目)
    p_duck = _make_jpg(tmp_path / "DUCK.JPG")        # 绿头鸭 (雁形目)
    p_king = _make_jpg(tmp_path / "KING.JPG")        # 普通翠鸟 (佛法僧目)
    mixed = [
        _make_record(p1, species_cn=""),
        _make_record(p_tit, species_cn="大山雀"),
        _make_record(p2, species_cn=""),
        _make_record(p_king, species_cn="普通翠鸟"),
        _make_record(p_duck, species_cn="绿头鸭"),
    ]
    res_mixed = sort_photos_by_species_taxonomy(mixed, tax, rank_maps=ranks)
    names = [r.file_name for r in res_mixed]

    assert names[3:] == ["Z_UN1.JPG", "A_UN2.JPG"]
    duck_rk = ranks.order_rank[tax.lookup_by_cn("绿头鸭").order_cn]
    king_rk = ranks.order_rank[tax.lookup_by_cn("普通翠鸟").order_cn]
    tit_rk = ranks.order_rank[tax.lookup_by_cn("大山雀").order_cn]
    expected_front = [
        n for _rk, n in sorted([(duck_rk, "DUCK.JPG"), (king_rk, "KING.JPG"), (tit_rk, "TIT.JPG")])
    ]
    assert names[:3] == expected_front


def test_species_scrubber_floating_circular_sprite_badge(tmp_path: Path) -> None:
    app = _ensure_qapp()
    tax = TaxonomyMapper()
    stickers = StickerIconProvider()

    host = QWidget()
    host.resize(800, 560)
    host.show()

    scrubber = GridSpeciesScrubberOverlay(host, stickers=stickers, taxonomy=tax)

    # Empty / unclassified -> hidden
    p_un = _make_jpg(tmp_path / "UN.JPG")
    scrubber.set_photos([_make_record(p_un)])
    assert not scrubber.isVisible()
    assert not scrubber.floating_badge.isVisible()

    # Mixed classified runs + unclassified tail
    photos = [
        _make_record(_make_jpg(tmp_path / "D1.JPG"), species_cn="绿头鸭"),
        _make_record(_make_jpg(tmp_path / "D2.JPG"), species_cn="绿头鸭"),
        _make_record(_make_jpg(tmp_path / "K1.JPG"), species_cn="普通翠鸟"),
        _make_record(_make_jpg(tmp_path / "K2.JPG"), species_cn="普通翠鸟"),
        _make_record(_make_jpg(tmp_path / "U1.JPG"), species_cn=""),
    ]
    runs = build_species_runs(photos, tax)
    assert len(runs) == 2
    assert runs[0].species_cn == "绿头鸭" and runs[0].count == 2
    assert runs[1].species_cn == "普通翠鸟" and runs[1].count == 2

    scrubber.set_photos(photos)
    app.processEvents()
    assert scrubber.isVisible()
    assert len(scrubber._rail_nodes) == 2

    # Scroll into Kingfisher section -> floating circular Sprite badge appears with sprite pixmap
    scrubber.notify_scroll_position(2, 3, 0.55, show_badge=True)
    app.processEvents()
    assert scrubber.floating_badge.isVisible()
    assert scrubber.floating_badge.current_run().species_cn == "普通翠鸟"
    assert not scrubber.floating_badge._sprite_pix.isNull()

    # Scroll into unclassified tail -> floating badge hides cleanly
    scrubber.notify_scroll_position(4, 4, 1.0, show_badge=True)
    app.processEvents()
    assert not scrubber.floating_badge.isVisible()

    host.close()


def test_main_window_species_sort_and_scrubber_integration(tmp_path: Path) -> None:
    app = _ensure_qapp()
    db_path = tmp_path / "demo_sort_scrub.db"
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()

    p_un = _make_jpg(tmp_path / "photos" / "01_UN.JPG")
    p_tit = _make_jpg(tmp_path / "photos" / "02_TIT.JPG")
    p_duck = _make_jpg(tmp_path / "photos" / "03_DUCK.JPG")

    db = GalleryDatabase(db_path)
    id_un = db.upsert_photo(_make_record(p_un, species_cn="", taken_at="2026-12-30T09:00:00"))
    id_tit = db.upsert_photo(_make_record(p_tit, species_cn="大山雀", taken_at="2026-12-30T08:30:00"))
    id_duck = db.upsert_photo(_make_record(p_duck, species_cn="绿头鸭", taken_at="2026-12-30T08:00:00"))
    db.set_setting("welcome_guide_seen", "1")

    win = MainWindow(db_path, thumb_dir)
    try:
        win.show()
        app.processEvents()

        entries, _ = build_command_palette_entries(win)
        entry_ids = {e.entry_id for e in entries}
        assert "act:sort_species_taxonomy" in entry_ids
        assert "act:light_table" not in entry_ids

        win.set_sort_mode("species_taxonomy")
        app.processEvents()
        ordered_ids = [p.photo_id for p in win._current_photos]
        assert ordered_ids[-1] == id_un
        assert set(ordered_ids[:2]) == {id_duck, id_tit}
        assert win.species_scrubber.isVisible()
    finally:
        win.loupe_widget.release_file_handles()
        win.close()
        app.processEvents()


def test_time_sorting_milliseconds_manual_date_and_disk_mtime(tmp_path: Path) -> None:
    from bird_gallery.models import FilterQuery

    db = GalleryDatabase(tmp_path / "time_sort.db")

    # 1. Same-second burst frames differentiated by taken_at_ms must sort strictly DESC / ASC
    p_early = _make_jpg(tmp_path / "DSC0001.JPG")
    p_late = _make_jpg(tmp_path / "DSC0002.JPG")
    p_manual = _make_jpg(tmp_path / "DSC0003.JPG")
    p_no_exif = _make_jpg(tmp_path / "DSC0004.JPG")

    r_early = _make_record(p_early, taken_at="2026-11-15T16:46:17")
    r_early.exif.taken_at_ms = 210
    r_late = _make_record(p_late, taken_at="2026-11-15T16:46:17")
    r_late.exif.taken_at_ms = 850
    r_manual = _make_record(p_manual, taken_at="2025-01-01T10:00:00")
    r_manual.manual_date = "2026-12-30"  # Manually corrected date -> should sort newest!
    r_no_exif = _make_record(p_no_exif, taken_at="")
    r_no_exif.exif.taken_at = None
    r_no_exif.taken_date = ""
    r_no_exif.file_mtime = 1700000000.0  # 2023-11 -> oldest

    db.upsert_photo(r_early)
    db.upsert_photo(r_late)
    db.upsert_photo(r_manual)
    db.upsert_photo(r_no_exif)

    desc_names = [p.file_name for p in db.query_photos(FilterQuery(sort_by="taken_at_desc"))]
    assert desc_names == ["DSC0003.JPG", "DSC0002.JPG", "DSC0001.JPG", "DSC0004.JPG"]

    asc_names = [p.file_name for p in db.query_photos(FilterQuery(sort_by="taken_at_asc"))]
    assert asc_names == ["DSC0004.JPG", "DSC0001.JPG", "DSC0002.JPG", "DSC0003.JPG"]

    # 2. Disk-mode unimported photos without EXIF must fall back to file_mtime (not filename!)
    d_old = _make_record(_make_jpg(tmp_path / "Z_OLD.JPG"))
    d_old.exif.taken_at = None
    d_old.taken_date = ""
    d_old.file_mtime = 1700000100.0

    d_new = _make_record(_make_jpg(tmp_path / "A_NEW.JPG"))
    d_new.exif.taken_at = None
    d_new.taken_date = ""
    d_new.file_mtime = 1760000100.0

    disk_desc = sorted([d_old, d_new], key=MainWindow._photo_effective_time_key, reverse=True)
    assert [r.file_name for r in disk_desc] == ["A_NEW.JPG", "Z_OLD.JPG"]

    disk_asc = sorted([d_old, d_new], key=MainWindow._photo_effective_time_key, reverse=False)
    assert [r.file_name for r in disk_asc] == ["Z_OLD.JPG", "A_NEW.JPG"]
