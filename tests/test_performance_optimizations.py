"""Tests verifying startup & runtime performance optimizations preserve 100% fidelity."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.virtual_grid import PhotoGalleryModel, VirtualPhotoListView
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper
from bird_gallery.updater import create_windows_updater_script, stage_windows_exe_from_archive


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_china_regions_skips_pypinyin_at_import_time() -> None:
    """Importing bird_gallery.china_regions must NOT pull in pypinyin eagerly."""
    code = (
        "import sys; import bird_gallery.china_regions as cr; "
        "assert 'pypinyin' not in sys.modules, 'pypinyin imported eagerly!'; "
        "assert len(cr.ALL_CITIES) >= 400; "
        "sz = next(c for c in cr.ALL_CITIES if c.city == '深圳市'); "
        "assert sz.pinyin_initials == 'gdszs'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr


def test_taxonomy_binary_cache_roundtrip(tmp_path: Path) -> None:
    csv_file = tmp_path / "mini_tax.csv"
    csv_file.write_text(
        "scientific_name,common_name_cn,common_name_en,order_name,order_cn,family_name,family_cn,pinyin_initials,pinyin_full,in_china\n"
        "Alcedo atthis,普通翠鸟,Common Kingfisher,Coraciiformes,佛法僧目,Alcedinidae,翠鸟科,ptcn,putongcuiniao,1\n"
        "Platalea minor,黑脸琵鹭,Black-faced Spoonbill,Pelecaniformes,鹈形目,Threskiornithidae,鹮科,hlpl,heilianpilu,1\n",
        encoding="utf-8",
    )
    t1 = TaxonomyMapper.__new__(TaxonomyMapper)
    t1._by_scientific = {}
    t1._by_cn = {}
    assert t1.load_csv(csv_file) == 2
    cache_path = t1.save_binary_cache(csv_file)
    assert cache_path.is_file()

    t2 = TaxonomyMapper.__new__(TaxonomyMapper)
    t2._by_scientific = {}
    t2._by_cn = {}
    assert t2.load_csv(csv_file) == 2
    assert t2.lookup_by_cn("普通翠鸟") == t1.lookup_by_cn("普通翠鸟")
    assert t2.lookup("Platalea minor") == t1.lookup("Platalea minor")


def test_virtual_photo_grid_o1_reset_for_5000_photos() -> None:
    _ensure_qapp()
    icon_calls = 0
    tooltip_calls = 0

    def _icon_fn(_row: int, _photo: PhotoRecord) -> QIcon:
        nonlocal icon_calls
        icon_calls += 1
        return QIcon()

    def _tip_fn(_row: int, photo: PhotoRecord) -> str:
        nonlocal tooltip_calls
        tooltip_calls += 1
        return photo.file_name

    model = PhotoGalleryModel(icon_provider=_icon_fn, tooltip_provider=_tip_fn)
    view = VirtualPhotoListView(model)

    photos = [
        PhotoRecord(
            file_path=f"C:/fake/IMG_{i:05d}.JPG",
            folder_path="C:/fake",
            file_name=f"IMG_{i:05d}.JPG",
            file_ext=".jpg",
            file_size=1024,
            file_mtime=1700000000.0 + i,
            is_raw=False,
        )
        for i in range(5000)
    ]

    t0 = time.perf_counter()
    model.set_photos(photos)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert view.count() == 5000
    # O(1) model reset must NOT invoke icon/tooltip providers for all 5000 rows!
    assert icon_calls < 50
    assert tooltip_calls == 0
    assert elapsed_ms < 250.0


def test_db_schema_user_version_fast_path_and_onedir_updater(tmp_path: Path) -> None:
    db_file = tmp_path / "fast.db"
    db1 = GalleryDatabase(db_file)
    with db1.connect() as conn:
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
    assert ver == GalleryDatabase.CURRENT_SCHEMA_VERSION

    # Second open hits user_version fast-path cleanly
    db2 = GalleryDatabase(db_file)
    assert db2.get_stats()["total_photos"] == 0

    # Verify --onedir Windows updater swaps BOTH BirdGalleryStudio.exe AND _internal/
    if sys.platform.startswith("win"):
        zip_buf = io.BytesIO()
        new_exe_bytes = b"MZ" + b"\x90" * 512 + b"ONEDIR_V2"
        with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("BirdGalleryStudio/BirdGalleryStudio.exe", new_exe_bytes)
            zf.writestr("BirdGalleryStudio/_internal/runtime.dll", b"NEW_DLL_PAYLOAD")
        zip_path = tmp_path / "onedir_update.zip"
        zip_path.write_bytes(zip_buf.getvalue())

        app_dir = tmp_path / "鸟羽集目录版"
        (app_dir / "_internal").mkdir(parents=True, exist_ok=True)
        live_exe = app_dir / "BirdGalleryStudio.exe"
        live_dll = app_dir / "_internal" / "runtime.dll"
        live_db = app_dir / "bird_gallery.db"
        live_exe.write_bytes(b"MZ_OLD")
        live_dll.write_bytes(b"OLD_DLL")
        live_db.write_bytes(b"USER_SQLITE_SAFE")

        staged_exe = stage_windows_exe_from_archive(zip_path, app_dir / "_stage")
        assert (app_dir / "_stage" / "_internal.new" / "runtime.dll").exists()

        script = create_windows_updater_script(
            current_exe=live_exe,
            new_exe=staged_exe,
            pid=os.getpid(),
            script_path=tmp_path / "swap_onedir.cmd",
            relaunch=False,
        )
        res = subprocess.run(
            [os.environ.get("ComSpec") or "cmd.exe", "/d", "/c", str(script)],
            cwd=str(script.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert res.returncode == 0
        assert live_exe.read_bytes() == new_exe_bytes
        assert live_dll.read_bytes() == b"NEW_DLL_PAYLOAD"
        assert live_db.read_bytes() == b"USER_SQLITE_SAFE"
        assert not (app_dir / "_internal.bak").exists()
        assert not script.exists()
