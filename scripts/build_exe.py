"""Cross-platform build script to package BirdGalleryStudio (.exe on Windows, .app on macOS) via PyInstaller."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"
ICON_PNG_PATH = DATA_DIR / "app_icon.png"
ICON_ICO_PATH = DATA_DIR / "app_icon.ico"
ICON_ICNS_PATH = DATA_DIR / "app_icon.icns"
ENTRY_SCRIPT = REPO_ROOT / "src" / "bird_gallery" / "gui" / "app.py"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"


def _render_icon_image(size: int = 512) -> Image.Image:
    """Render a high-res emerald & obsidian studio bird icon."""
    scale = size / 256.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def _s(v: float) -> int:
        return int(round(v * scale))

    draw.rounded_rectangle(
        (_s(12), _s(12), _s(244), _s(244)),
        radius=_s(52),
        fill=(26, 36, 48, 255),
        outline=(58, 122, 254, 255),
        width=max(2, _s(6)),
    )
    draw.ellipse(
        (_s(52), _s(48), _s(204), _s(200)),
        fill=(24, 68, 62, 255),
        outline=(76, 195, 148, 255),
        width=max(2, _s(5)),
    )

    wing_main = [(_s(66), _s(148)), (_s(118), _s(78)), (_s(186), _s(92)), (_s(144), _s(142))]
    body_tail = [(_s(62), _s(166)), (_s(132), _s(126)), (_s(196), _s(146)), (_s(122), _s(174))]
    beak_head = [(_s(146), _s(108)), (_s(182), _s(98)), (_s(212), _s(108)), (_s(176), _s(124))]
    draw.polygon(wing_main, fill=(110, 231, 183, 255))
    draw.polygon(body_tail, fill=(56, 189, 248, 255))
    draw.polygon(beak_head, fill=(250, 204, 21, 255))
    return img


def _prepare_macos_dock_icon(master_rgba: Image.Image, canvas_size: int = 1024) -> Image.Image:
    """Apply Apple HIG macOS Dock inset (~84% squircle) with a soft drop shadow for .icns parity."""
    from PIL import ImageFilter

    base = master_rgba.convert("RGBA")
    inner_sz = int(round(canvas_size * 0.84))
    icon_sq = base.resize((inner_sz, inner_sz), Image.Resampling.LANCZOS)
    offset = (canvas_size - inner_sz) // 2

    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    # Subtle soft drop shadow matching macOS Dock icon elevation
    alpha = icon_sq.getchannel("A")
    shadow_alpha = alpha.point(lambda a: int(a * 0.34))
    shadow = Image.new("RGBA", (inner_sz, inner_sz), (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha)
    shadow_layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    shadow_layer.paste(shadow, (offset, offset + int(round(canvas_size * 0.016))), shadow)
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=canvas_size * 0.018))
    canvas.alpha_composite(shadow_layer)
    canvas.alpha_composite(icon_sq, (offset, offset))
    return canvas


def generate_app_icons() -> Path:
    """Generate `.ico` (Windows) and `.icns` (macOS) from the master B5 optical feather `data/app_icon.png`."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if ICON_PNG_PATH.exists():
        master = Image.open(ICON_PNG_PATH).convert("RGBA")
        print(f"[icon] Using master icon {ICON_PNG_PATH} ({master.width}x{master.height})")
    else:
        master = _render_icon_image(512)

    img256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    # Use classic Windows 32-bit DIB BMP format inside .ico (not PNG-compressed small entries)
    # so Windows 11 Taskbar & Explorer always render 16/24/32/48px icons crisply without blanking.
    img256.save(
        ICON_ICO_PATH,
        format="ICO",
        bitmap_format="bmp",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)],
    )
    print(f"[icon] Generated Windows-native BMP ICO: {ICON_ICO_PATH}")

    if sys.platform == "darwin":
        try:
            mac_master = _prepare_macos_dock_icon(master, canvas_size=1024)
            mac_master.save(ICON_ICNS_PATH, format="ICNS")
            print(f"[icon] Generated {ICON_ICNS_PATH}")
            return ICON_ICNS_PATH
        except Exception as exc:
            print(f"[warn] ICNS generation fallback to ICO: {exc}")
    return ICON_ICO_PATH


EXCLUDED_MODULES = [
    # Strip embedded Chromium / QtWebEngine & transitive QML/Quick/OpenGL/Positioning bloat (~450 MB!)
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
    "bird_gallery.gui.birdreport_web_dialog",
    # Unused heavy CV/AI/CLI/test modules for pure desktop studio
    "cv2",
    "torch",
    "torchvision",
    "ultralytics",
    "bioclip",
    "pytest",
    "typer",
    "rich",
    "tkinter",
]


def build() -> None:
    is_macos = sys.platform == "darwin"
    icon_file = generate_app_icons()

    taxonomy_csv = DATA_DIR / "taxonomy_cn.csv"
    if not taxonomy_csv.exists():
        raise FileNotFoundError(f"Missing taxonomy file: {taxonomy_csv}")

    # Pre-compile binary taxonomy cache so packaged app skips CSV parsing on startup
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from bird_gallery.taxonomy import TaxonomyMapper

    tm = TaxonomyMapper()
    taxonomy_cache = tm.save_binary_cache(taxonomy_csv)
    print(f"[cache] Compiled {taxonomy_cache.name} ({taxonomy_cache.stat().st_size / 1024:.0f} KB)")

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
        "BirdGalleryStudio",
        "--icon",
        str(icon_file),
        "--paths",
        str(REPO_ROOT / "src"),
        "--add-data",
        f"{taxonomy_csv}{sep}data",
        "--add-data",
        f"{taxonomy_cache}{sep}data",
        "--add-data",
        f"{ICON_ICO_PATH}{sep}data",
        *(["--add-data", f"{ICON_PNG_PATH}{sep}data"] if ICON_PNG_PATH.exists() else []),
        "--add-data",
        f"{DATA_DIR / 'sticker_aliases.json'}{sep}data",
        "--add-data",
        f"{DATA_DIR / 'ebird_species_codes.json'}{sep}data",
        "--add-data",
        f"{DATA_DIR / 'china_province_birds.json'}{sep}data",
        "--add-data",
        f"{DATA_DIR / 'china_admin_geo.json.gz'}{sep}data",
        "--add-data",
        f"{DATA_DIR / 'platform_taxonomy_map.json.gz'}{sep}data",
        "--add-data",
        f"{DATA_DIR / 'stickers_atlas_anime.webp'}{sep}data",
        "--collect-binaries",
        "rawpy",
        "--collect-binaries",
        "onnxruntime",
        "--collect-data",
        "certifi",
        "--hidden-import",
        "certifi",
        "--hidden-import",
        "onnxruntime",
        "--hidden-import",
        "xlwt",
        "--hidden-import",
        "pypinyin",
        "--hidden-import",
        "PySide6.QtSvg",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
    ]

    if is_macos:
        if ICON_ICNS_PATH.exists():
            cmd.extend(["--add-data", f"{ICON_ICNS_PATH}{sep}data"])
        cmd.extend(["--osx-bundle-identifier", "com.birdgallerystudio.app"])

    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(ENTRY_SCRIPT))

    if is_macos:
        # Clean previous macOS bundle folders before building
        for old_dir in (DIST_DIR / "BirdGalleryStudio.app", DIST_DIR / "BirdGalleryStudio"):
            if old_dir.exists():
                shutil.rmtree(old_dir, ignore_errors=True)

    # Preserve any live portable user database & thumbnail cache inside dist/BirdGalleryStudio before PyInstaller wipes it.
    # NEVER delete a non-empty stash_dir from a previously interrupted build — recover/carry it over safely!
    stash_dir = BUILD_DIR / "_preserve_user_data"
    preserve_targets = (
        "bird_gallery.db",
        "bird_gallery.db-wal",
        "bird_gallery.db-shm",
        ".bird_gallery_cache",
        "ui_style_override.json",
    )
    preserved_names: list[str] = []
    bundle_dir = DIST_DIR / "BirdGalleryStudio"

    try:
        if not is_macos:
            if stash_dir.exists():
                for name in preserve_targets:
                    stranded = stash_dir / name
                    if stranded.exists():
                        preserved_names.append(name)
                if preserved_names:
                    print(
                        f"[preserve] Detected stranded user data from an interrupted build — keeping safe: {', '.join(preserved_names)}"
                    )
            if bundle_dir.exists():
                for name in preserve_targets:
                    src_item = bundle_dir / name
                    if src_item.exists():
                        stash_dir.mkdir(parents=True, exist_ok=True)
                        dst_stash = stash_dir / name
                        if dst_stash.exists():
                            # Keep newer / existing stranded stash untouched unless bundle copy is newer
                            if src_item.is_file() and dst_stash.is_file() and src_item.stat().st_mtime > dst_stash.stat().st_mtime:
                                dst_stash.unlink(missing_ok=True)
                                shutil.move(str(src_item), str(dst_stash))
                        else:
                            shutil.move(str(src_item), str(dst_stash))
                        if name not in preserved_names:
                            preserved_names.append(name)
                if preserved_names:
                    print(f"[preserve] Stashed live user data before rebuild: {', '.join(preserved_names)}")

        print(f"[build] Running PyInstaller ({'macOS .app bundle' if is_macos else 'Windows --onedir fast-start bundle'})...")
        subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)
    finally:
        if preserved_names and stash_dir.exists():
            bundle_dir.mkdir(parents=True, exist_ok=True)
            restored: list[str] = []
            for name in preserved_names:
                stashed = stash_dir / name
                if stashed.exists():
                    dst_item = bundle_dir / name
                    if dst_item.exists():
                        if dst_item.is_dir():
                            shutil.rmtree(dst_item, ignore_errors=True)
                        else:
                            dst_item.unlink(missing_ok=True)
                    shutil.move(str(stashed), str(dst_item))
                    restored.append(name)
            try:
                if stash_dir.exists() and not any(stash_dir.iterdir()):
                    stash_dir.rmdir()
            except OSError:
                pass
            if restored:
                print(f"[preserve] Restored live user data into {bundle_dir}: {', '.join(restored)}")

    # Trim any residual WebEngine/OpenGL software rasterizer/unused translation packs (zero feature/quality impact)
    keep_locales = {"zh-cn.pak", "zh-tw.pak", "en-us.pak", "en-gb.pak"}
    trim_root = (DIST_DIR / "BirdGalleryStudio.app") if is_macos else (DIST_DIR / "BirdGalleryStudio")
    trimmed_bytes = 0
    if trim_root.exists():
        for p in list(trim_root.rglob("*")):
            if not p.is_file():
                continue
            low = p.name.lower()
            if low in (
                "qtwebengine_devtools_resources.debug.pak",
                "qtwebengine_devtools_resources.pak",
                "opengl32sw.dll",
                "d3dcompiler_47.dll",
            ):
                trimmed_bytes += p.stat().st_size
                p.unlink(missing_ok=True)
            elif p.parent.name.lower() == "qtwebengine_locales" and low.endswith(".pak") and low not in keep_locales:
                trimmed_bytes += p.stat().st_size
                p.unlink(missing_ok=True)
            elif p.parent.name.lower() == "translations" and low.endswith(".qm") and not (
                low.endswith("_zh_cn.qm") or low.endswith("_zh_tw.qm") or low.endswith("_en.qm")
            ):
                trimmed_bytes += p.stat().st_size
                p.unlink(missing_ok=True)
    if trimmed_bytes > 0:
        print(f"[trim] Removed {trimmed_bytes / (1024 * 1024):.1f} MB of unused GL/translation packs")

    if is_macos:
        app_bundle = DIST_DIR / "BirdGalleryStudio.app"
        if not app_bundle.exists():
            raise FileNotFoundError(f"Expected macOS bundle was not created: {app_bundle}")
        # Ad-hoc codesign so macOS Gatekeeper / Apple Silicon allows local execution cleanly
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)], check=False)
        total_bytes = sum(f.stat().st_size for f in app_bundle.rglob("*") if f.is_file() and not f.is_symlink())
        print(f"[done] Built {app_bundle} ({total_bytes / (1024 * 1024):.1f} MB)")
    else:
        bundle_dir = DIST_DIR / "BirdGalleryStudio"
        exe_path = bundle_dir / "BirdGalleryStudio.exe"
        if not exe_path.exists():
            raise FileNotFoundError(f"Expected Windows executable was not created: {exe_path}")
        total_bytes = sum(f.stat().st_size for f in bundle_dir.rglob("*") if f.is_file())
        print(f"[done] Built {exe_path} (folder total: {total_bytes / (1024 * 1024):.1f} MB)")

        # Ask Windows Shell to refresh cached .exe icons immediately after rebuilding in-place
        try:
            import ctypes

            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
        except Exception:
            pass

        old_cn_exe = DIST_DIR / "鸟羽集.exe"
        if old_cn_exe.exists():
            try:
                old_cn_exe.unlink()
                print(f"[clean] Removed redundant {old_cn_exe}")
            except OSError as exc:
                print(f"[warn] Could not remove {old_cn_exe}: {exc}")


if __name__ == "__main__":
    build()
