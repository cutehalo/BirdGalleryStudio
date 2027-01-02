"""Build standalone Windows executable dist/MotionStudio50/MotionStudio50.exe via PyInstaller.

Completely isolated from dist/BirdGalleryStudio/ (never touches user bird_gallery.db).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"
ENTRY_SCRIPT = REPO_ROOT / "scripts" / "run_motion_demo.py"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build" / "motion_studio"

EXCLUDED_MODULES = [
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtQml",
    "PySide6.QtQmlCore",
    "PySide6.QtQmlMeta",
    "PySide6.QtQmlModels",
    "PySide6.QtQmlWorkerScript",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickDialogs2",
    "PySide6.QtQuick3D",
    "PySide6.QtPositioning",
    "PySide6.QtPrintSupport",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtDBus",
    "PySide6.QtSvgWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtDesigner",
    "PySide6.QtUiTools",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtWebSockets",
    "cv2",
    "rawpy",
    "onnxruntime",
    "numpy",
    "scipy",
    "torch",
    "torchvision",
    "ultralytics",
    "bioclip",
    "pytest",
    "typer",
    "rich",
    "tkinter",
    "xlwt",
    "openpyxl",
]


def _trim_unused_qt(bundle_dir: Path) -> None:
    internal = bundle_dir / "_internal" / "PySide6"
    removed = 0
    for rel in ("translations", "opengl32sw.dll", "Qt6Pdf.dll", "Qt6Network.dll"):
        target = internal / rel
        if target.is_dir():
            for f in target.rglob("*"):
                if f.is_file():
                    removed += f.stat().st_size
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            removed += target.stat().st_size
            target.unlink(missing_ok=True)
    if removed:
        print(f"[trim] Removed {removed / (1024 * 1024):.1f} MB of unused Qt packs")


def build() -> None:
    icon_ico = DATA_DIR / "app_icon.ico"
    sep = os.pathsep
    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "MotionStudio50",
        *(["--icon", str(icon_ico)] if icon_ico.exists() else []),
        "--paths",
        str(REPO_ROOT),
        "--paths",
        str(REPO_ROOT / "src"),
        "--hidden-import",
        "PySide6.QtSvg",
        "--hidden-import",
        "scripts.motion_studio",
        "--hidden-import",
        "scripts.motion_studio.core",
        "--hidden-import",
        "scripts.motion_studio.cat_photo_grid",
        "--hidden-import",
        "scripts.motion_studio.cat_loupe_view",
        "--hidden-import",
        "scripts.motion_studio.cat_nav_tabs",
        "--hidden-import",
        "scripts.motion_studio.cat_cards_panels",
        "--hidden-import",
        "scripts.motion_studio.cat_controls_micro",
        "--hidden-import",
        "scripts.motion_studio.cat_overlays_toasts",
        "--hidden-import",
        "scripts.motion_studio.cat_guide_data",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
    ]

    for fname in ("app_icon.ico", "app_icon.png", "stickers_atlas_anime.webp", "sticker_aliases.json"):
        fp = DATA_DIR / fname
        if fp.exists():
            cmd.extend(["--add-data", f"{fp}{sep}data"])

    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(ENTRY_SCRIPT))
    print("[build] Building standalone dist/MotionStudio50/MotionStudio50.exe ...")
    subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)

    bundle_dir = DIST_DIR / "MotionStudio50"
    _trim_unused_qt(bundle_dir)
    total_mb = sum(f.stat().st_size for f in bundle_dir.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"[done] Built {bundle_dir / 'MotionStudio50.exe'} (folder total: {total_mb:.1f} MB)")


if __name__ == "__main__":
    build()
