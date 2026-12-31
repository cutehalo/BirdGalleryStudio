"""Regression tests for Audit Batch 4: Updater rollback, build_exe DB safety, checklists, sync, covers & export."""

from __future__ import annotations

import json
from pathlib import Path

from bird_gallery.birding_export import resolve_species_for_platform
from bird_gallery.birdreport_sync import _INSPECT_PAGE_JS_TPL
from bird_gallery.catalog import CatalogService
from bird_gallery.checklists import PersonalChecklistService
from bird_gallery.db import GalleryDatabase
from bird_gallery.footprint_report import build_birding_report
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TAXONOMY_STANDARD_AVILIST, TAXONOMY_STANDARD_ZHENG4, TaxonomyMapper
from bird_gallery.updater import create_windows_updater_script


def test_windows_updater_script_has_internal_cross_drive_fallback_and_full_rollback(tmp_path: Path) -> None:
    target_exe = tmp_path / "app" / "BirdGalleryStudio.exe"
    staged_exe = tmp_path / "stage" / "BirdGalleryStudio.exe"
    staged_internal = tmp_path / "stage" / "_internal.new"
    target_exe.parent.mkdir(parents=True)
    staged_internal.mkdir(parents=True)
    target_exe.write_bytes(b"OLD")
    staged_exe.write_bytes(b"NEW")

    script_path = create_windows_updater_script(
        target_exe,
        staged_exe,
        pid=12345,
        script_path=tmp_path / "update.cmd",
        relaunch=False,
    )
    txt = script_path.read_text(encoding="utf-8")
    # P0 #6: cross-drive xcopy fallback for _internal AND unconditional rollback of %BACKUP% in :end_fail
    assert 'xcopy /E /I /H /Y /Q "%INT_SOURCE%" "%INT_TARGET%"' in txt
    fail_section = txt.split(":end_fail", 1)[1]
    assert 'if not exist "%TARGET%"' not in fail_section
    assert 'if exist "%BACKUP%" (' in fail_section
    assert 'del /F /Q "%TARGET%"' in fail_section
    assert 'move /Y "%BACKUP%" "%TARGET%"' in fail_section


def test_build_exe_never_unconditionally_wipes_stranded_stash() -> None:
    build_script = Path(__file__).resolve().parents[1] / "scripts" / "build_exe.py"
    src = build_script.read_text(encoding="utf-8")
    # P0 #7: Never delete stash_dir before stashing; stashing lives inside try...finally
    assert "shutil.rmtree(stash_dir" not in src
    assert "Detected stranded user data from an interrupted build" in src


def test_checklists_parse_birdreport_aliases_and_honours_saved_standard(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "cl_b4.db")
    db.set_setting("taxonomy_display_standard", TAXONOMY_STANDARD_AVILIST)
    svc = PersonalChecklistService(db)
    assert svc.taxonomy.display_standard == TAXONOMY_STANDARD_AVILIST

    # P1 #10: Zheng 4th names in BirdReport text (金鸻, 灰鸻, 黑苇鳽, 日本鹰鸮, 东方寿带, 西伯利亚银鸥)
    # must resolve cleanly to their exact species instead of dropping or matching shorter substrings!
    raw_text = (
        "观测时间：2026-05-01 07:30\n"
        "观测地点：上海南汇东滩\n"
        "1. 金鸻 5\n"
        "2. 灰鸻 3\n"
        "3. 黑苇鳽 1\n"
        "4. 日本鹰鸮 2\n"
        "5. 东方寿带 1\n"
        "6. 西伯利亚银鸥 4\n"
    )
    draft = svc.parse_birdreport_text(raw_text)
    parsed_scis = {it.scientific_name.lower() for it in draft.items}
    assert len(draft.items) == 6
    assert "pluvialis fulva" in parsed_scis        # 金鸻 -> 金斑鸻
    assert "pluvialis squatarola" in parsed_scis   # 灰鸻 -> 灰斑鸻
    assert "ninox japonica" in parsed_scis         # 日本鹰鸮 (NOT 鹰鸮!)
    assert "botaurus flavicollis" in parsed_scis   # 黑苇鳽 -> 黑鳽
    assert "larus vegae" in parsed_scis            # 西伯利亚银鸥
    assert "terpsiphone affinis" in parsed_scis    # 东方寿带 (NOT 寿带!)

    # Switching saved setting to zheng4 is respected automatically
    db.set_setting("taxonomy_display_standard", TAXONOMY_STANDARD_ZHENG4)
    svc_z4 = PersonalChecklistService(db)
    assert svc_z4.taxonomy.display_standard == TAXONOMY_STANDARD_ZHENG4


def test_birdreport_sync_js_guards_stale_previous_report_dom() -> None:
    # P1 #11: Verify JS template checks __agy_nav_prev and both expectedSerial & prevSerial
    js = (
        _INSPECT_PAGE_JS_TPL
        .replace("%SERIAL_JSON%", json.dumps("2026112501741"))
        .replace("%PREV_SERIAL_JSON%", json.dumps("2026112501740"))
    )
    assert "window.__agy_nav_prev" in js
    assert "parsedSerial !== expectedSerial" in js
    assert "parsedSerial === prevSerial" in js


def test_birding_export_preserves_hainan_hwamei_and_swapped_names_and_global_species() -> None:
    t_av = TaxonomyMapper(display_standard=TAXONOMY_STANDARD_AVILIST)
    t_z4 = TaxonomyMapper(display_standard=TAXONOMY_STANDARD_ZHENG4)

    # P1 #13a: 海南画眉 keeps distinct Zheng 4th birdreport_cn='海南画眉' while mapping to AviList '画眉' (Garrulax canorus)
    r_hn = resolve_species_for_platform("海南画眉", t_av)
    assert r_hn.birdreport_cn == "海南画眉"
    assert r_hn.avilist_cn == "画眉"
    assert r_hn.scientific_name == "Garrulax canorus"

    # P1 #13b: scientific_hint disambiguates name-swapped species (田鹨 Anthus richardi vs Anthus rufulus)
    r_rich = resolve_species_for_platform("田鹨", t_av, scientific_hint="Anthus richardi")
    assert r_rich.scientific_name == "Anthus richardi"
    assert r_rich.birdreport_cn == "田鹨"
    assert r_rich.avilist_cn == "理氏鹨"

    # P1 #13c: Global species resolves scientific name even when taxonomy=None
    global_entry = next(e for e in t_av.all_entries(china_only=False) if not e.in_china and e.common_name_cn)
    r_glob = resolve_species_for_platform(global_entry.common_name_cn, None)
    assert r_glob.scientific_name != ""
    assert r_glob.avilist_genus != ""
    assert r_glob.avilist_species != ""

    # P1 #13d: Every AviList China bird resolves cleanly in zheng4 mode too
    for entry in t_av.all_entries(china_only=True):
        assert t_z4.lookup_by_cn(entry.common_name_cn) is not None


def test_species_covers_and_footprint_report_survive_taxonomy_standard_switch(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "fg_b4.db")
    p1 = tmp_path / "G1.JPG"
    p2 = tmp_path / "G2.JPG"
    p1.write_bytes(b"IMG1")
    p2.write_bytes(b"IMG2")

    id1 = db.upsert_photo(
        PhotoRecord(
            file_path=str(p1), folder_path=str(tmp_path), file_name="G1.JPG",
            file_ext=".jpg", file_size=4, file_mtime=1700000000.0, is_raw=False,
            taken_date="2026-05-01",
        )
    )
    id2 = db.upsert_photo(
        PhotoRecord(
            file_path=str(p2), folder_path=str(tmp_path), file_name="G2.JPG",
            file_ext=".jpg", file_size=4, file_mtime=1700000010.0, is_raw=False,
            taken_date="2026-05-02",
        )
    )
    # Tag photo 1 under Zheng 4th name "金鸻" and photo 2 under AviList name "金斑鸻" (same bird: Pluvialis fulva!)
    db.batch_assign_species([id1], common_name_cn="金鸻", scientific_name="Pluvialis fulva")
    db.batch_assign_species([id2], common_name_cn="金斑鸻", scientific_name="Pluvialis fulva")

    # P1 #12: Pin custom cover + crop under Zheng 4th name "金鸻", then inspect in AviList mode ("金斑鸻")
    db.set_species_cover("金鸻", id2, crop_rect=(0.1, 0.1, 0.6, 0.6))
    t_av = TaxonomyMapper(display_standard=TAXONOMY_STANDARD_AVILIST)
    aliases_av = t_av.aliases_for_cn("金斑鸻")
    cov_info = db.get_species_cover_info("金斑鸻", aliases=aliases_av)
    assert cov_info is not None and cov_info[0] == id2 and cov_info[1] == (0.1, 0.1, 0.6, 0.6)

    cat = CatalogService(db=db, taxonomy=t_av)
    overview = cat.get_field_guide(scope="china", status_filter="lit")
    golden_cards = [c for c in overview.cards if c.scientific_name.lower() == "pluvialis fulva"]
    assert len(golden_cards) == 1
    assert golden_cards[0].cover_photo_id == id2
    assert golden_cards[0].cover_crop == (0.1, 0.1, 0.6, 0.6)

    # Clearing cover from AviList mode removes the Zheng 4th alias row too!
    db.clear_species_cover("金斑鸻", aliases=aliases_av)
    assert db.get_species_cover_info("金鸻") is None
    assert db.get_species_cover_info("金斑鸻", aliases=aliases_av) is None

    # P1 #14: Footprint report deduplicates 金鸻 + 金斑鸻 into 1 species (NOT 2!)
    report = build_birding_report(db, taxonomy=t_av)
    assert report.total_species == 1
    assert report.new_lifers == 1
