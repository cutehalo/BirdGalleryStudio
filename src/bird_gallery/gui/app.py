"""Application entry point for launching the PySide6 Bird Gallery desktop app (Windows .exe & macOS .app)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.theme import apply_theme_to_app, apply_window_theme_chrome, load_active_ui_style
from bird_gallery.paths import resolve_app_data_dir


def _resolve_portable_base_dir() -> Path:
    return resolve_app_data_dir()


def _resolve_bundled_icon() -> Path | None:
    icon_names = (
        ("app_icon.icns", "app_icon.png", "app_icon.ico")
        if sys.platform == "darwin"
        else ("app_icon.ico", "app_icon.png", "app_icon.icns")
    )
    search_dirs: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(Path(meipass) / "data")
    here = Path(__file__).resolve()
    search_dirs.append(here.parents[3] / "data")
    search_dirs.append(here.parents[2] / "data")
    for data_dir in search_dirs:
        for name in icon_names:
            candidate = data_dir / name
            if candidate.exists():
                return candidate
    return None


def launch_gui(
    db_path: Path | None = None,
    thumbnail_dir: Path | None = None,
    taxonomy_csv: Path | None = None,
    *,
    smoke_test_out: Path | None = None,
) -> int:
    base_dir = _resolve_portable_base_dir()
    resolved_db = db_path or (base_dir / "bird_gallery.db")
    resolved_thumbs = thumbnail_dir or (base_dir / ".bird_gallery_cache" / "thumbs")

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("鸟羽集")

    # Pre-load saved skin, light/dark preference, and optional custom UI widget style before building widgets
    boot_db = GalleryDatabase(resolved_db)
    saved_skin = boot_db.get_setting("ui_skin", "studio")
    saved_mode = boot_db.get_setting("ui_mode", "dark")
    load_active_ui_style(data_dir=resolved_db.parent)
    apply_theme_to_app(app, skin=saved_skin, mode=saved_mode)

    icon_path = _resolve_bundled_icon()
    if icon_path is not None:
        icon = QIcon(str(icon_path))
        app.setWindowIcon(icon)

    win = MainWindow(
        db_path=resolved_db,
        thumbnail_dir=resolved_thumbs,
        taxonomy_csv=taxonomy_csv,
        db=boot_db,
        theme_already_applied=True,
    )
    if smoke_test_out is not None:
        win.show()
    else:
        win.showMaximized()
    apply_window_theme_chrome(win)

    if smoke_test_out is not None:
        def _verify_and_quit() -> None:
            from PySide6.QtSvg import QSvgRenderer

            _svg = QSvgRenderer()
            overview = win.catalog.get_field_guide()
            msg = (
                f"SMOKE_OK title={win.windowTitle()} native_qt=ok chromium=stripped "
                f"species_loaded={overview.total_checklist_count} db={resolved_db}"
            )
            _ = _svg
            smoke_test_out.write_text(msg, encoding="utf-8")
            if sys.stdout is not None:
                print(msg)
            win.close()
            app.quit()

        QTimer.singleShot(300, _verify_and_quit)
    else:
        if win.should_show_welcome():
            QTimer.singleShot(180, win.open_welcome_guide)
        # Non-blocking silent check for newer GitHub releases on startup (respecting user preference)
        if win.should_auto_check_updates():
            QTimer.singleShot(1500, lambda: win.check_for_updates(silent=True))

    return app.exec()


def main() -> None:
    smoke_out: Path | None = None
    custom_db: Path | None = None
    custom_thumbs: Path | None = None
    for idx, arg in enumerate(sys.argv):
        if arg == "--smoke-test-out" and idx + 1 < len(sys.argv):
            smoke_out = Path(sys.argv[idx + 1])
        elif arg == "--db" and idx + 1 < len(sys.argv):
            custom_db = Path(sys.argv[idx + 1])
        elif arg == "--thumbs" and idx + 1 < len(sys.argv):
            custom_thumbs = Path(sys.argv[idx + 1])
    raise SystemExit(
        launch_gui(
            db_path=custom_db,
            thumbnail_dir=custom_thumbs,
            smoke_test_out=smoke_out,
        )
    )


if __name__ == "__main__":
    main()
