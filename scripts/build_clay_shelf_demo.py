"""Build standalone Windows executable for the Clay Bird Collection Shelf Demo.

Output: dist/ClayShelfDemo/ClayShelfDemo.exe
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run_clay_shelf_demo.py"
ASSETS = ROOT / "scripts" / "clay_shelf_assets"
ALIAS_JSON = ROOT / "data" / "sticker_aliases.json"
TAXONOMY_CSV = ROOT / "data" / "taxonomy_cn.csv"
ICON_ICO = ROOT / "data" / "app_icon.ico"
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build" / "ClayShelfDemo"
APP_NAME = "ClayShelfDemo"


def main() -> int:
    if not SCRIPT.is_file():
        raise FileNotFoundError(SCRIPT)
    if not (ASSETS / "shelf_unit.jpg").is_file() or not (ASSETS / "barn_owl_clay.png").is_file():
        raise FileNotFoundError(f"Missing shelf or owl asset in {ASSETS}")

    # Preserve user's clay_shelf_config.json if rebuilding an existing dist/ClayShelfDemo
    out_dir = DIST_DIR / APP_NAME
    saved_cfg: bytes | None = None
    cfg_path = out_dir / "clay_shelf_config.json"
    if cfg_path.is_file():
        saved_cfg = cfg_path.read_bytes()

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR, ignore_errors=True)
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        f"--name={APP_NAME}",
        f"--distpath={DIST_DIR}",
        f"--workpath={BUILD_DIR}",
        f"--specpath={BUILD_DIR}",
        f"--paths={ROOT / 'scripts'}",
        f"--add-data={ASSETS / 'shelf_unit.jpg'};clay_shelf_assets",
        f"--add-data={ASSETS / 'barn_owl_clay.png'};clay_shelf_assets",
    ]

    if ALIAS_JSON.is_file():
        cmd.append(f"--add-data={ALIAS_JSON};clay_shelf_assets")
    if TAXONOMY_CSV.is_file():
        cmd.append(f"--add-data={TAXONOMY_CSV};clay_shelf_assets")
    if ICON_ICO.is_file():
        cmd.append(f"--icon={ICON_ICO}")
        cmd.append(f"--add-data={ICON_ICO};clay_shelf_assets")

    # Exclude heavy unused libraries (KEEP onnxruntime for local BirdTrace detection!)
    for mod in (
        "torch",
        "torchvision",
        "cv2",
        "scipy",
        "matplotlib",
        "rawpy",
        "exifread",
        "tkinter",
        "unittest",
        "pytest",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.Qt3DCore",
        "PySide6.QtMultimedia",
        "PySide6.QtNetwork",
        "PySide6.QtSql",
        "PySide6.QtSvg",
        "PySide6.QtOpenGL",
    ):
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(SCRIPT))

    print("Running PyInstaller:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    if saved_cfg is not None:
        cfg_path.write_bytes(saved_cfg)

    exe_path = out_dir / f"{APP_NAME}.exe"
    if not exe_path.is_file():
        print(f"ERROR: expected executable missing at {exe_path}")
        return 1

    total_bytes = sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file())
    print(f"SUCCESS: {exe_path} (bundle size: {total_bytes / (1024 * 1024):.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
