"""Tests for UX Preview Branch (#2 Ctrl+K Command Palette, #3 Multi-Select Floating Dock, #5 Hero Morph)."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.command_palette import CommandPaletteDialog, build_command_palette_entries
from bird_gallery.gui.theme import apply_theme_to_app
from bird_gallery.models import PhotoRecord


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    apply_theme_to_app(app, skin="studio", mode="dark")
    return app


def test_ux_preview_command_palette_floating_dock_and_hero_morph(tmp_path: Path) -> None:
    app = _ensure_qapp()
    from bird_gallery.gui.main_window import MainWindow

    db_path = tmp_path / "ux_preview.db"
    thumb_dir = tmp_path / "thumbs"
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    db = GalleryDatabase(db_path)
    photos: list[Path] = []
    colors = [(38, 128, 118), (185, 112, 54), (72, 108, 165)]
    for idx, rgb in enumerate(colors, start=1):
        p = img_dir / f"DSC010{idx}.JPG"
        Image.new("RGB", (480, 320), rgb).save(p, format="JPEG", quality=92)
        photos.append(p)
        db.upsert_photo(
            PhotoRecord(
                file_path=str(p),
                folder_path=str(img_dir),
                file_name=p.name,
                file_ext=".jpg",
                file_size=p.stat().st_size,
                file_mtime=p.stat().st_mtime,
                is_raw=False,
                width=480,
                height=320,
                taken_date="2026-12-26",
                location_name="深圳湾公园",
                location_province="广东",
                location_city="深圳市",
                manual_common_name_cn="普通翠鸟" if idx == 1 else "",
                manual_scientific_name="Alcedo atthis" if idx == 1 else "",
                thumbnail_path=str(p),
                burst_exif_scanned=True,
            )
        )

    win = MainWindow(db_path=db_path, thumbnail_dir=thumb_dir)
    try:
        win.resize(1320, 820)
        win.show()
        app.processEvents()

        # --- #3 Contextual Multi-Select Floating Dock ---
        assert len(win._current_photos) == 3
        assert not win.selection_dock.isVisible()

        # Selecting 1 photo keeps dock hidden
        win.grid_list.select_rows_batch([0], clear_first=True)
        app.processEvents()
        assert not win.selection_dock._target_visible

        # Selecting 2 photos glides dock in and highlights Dual Compare (no star rater or pick button)
        assert not hasattr(win.selection_dock, "star_rater")
        assert not hasattr(win.selection_dock, "btn_pick")
        win.grid_list.select_rows_batch([0, 1], clear_first=True)
        app.processEvents()
        assert win.selection_dock.isVisible()
        assert win.selection_dock._target_visible is True
        assert "2" in win.selection_dock.lbl_count.text()
        assert win.selection_dock.btn_compare.property("highlighted") is True
        assert not win.selection_dock.btn_clear.icon().isNull()
        assert win.selection_dock.btn_clear.width() >= 24
        assert win.selection_dock.btn_clear.height() >= 24

        # Selecting 3 photos keeps dock open and turns off pair-only compare highlight
        win.grid_list.select_rows_batch([0, 1, 2], clear_first=True)
        app.processEvents()
        assert "3" in win.selection_dock.lbl_count.text()
        assert win.selection_dock.btn_compare.property("highlighted") is False

        # Clear button clears selection and dismisses dock
        win.selection_dock.clear_selection_requested.emit()
        app.processEvents()
        assert win.selection_dock._target_visible is False
        win.grid_list.select_rows_batch([0, 1, 2], clear_first=True)
        app.processEvents()

        # --- #2 Ctrl+K Global Command Palette ---
        entries, dyn = build_command_palette_entries(win)
        pal = CommandPaletteDialog(win, static_entries=entries, dynamic_species_provider=dyn, selected_count=3)
        pal.show()
        app.processEvents()

        # Search by rare-kanji pinyin initials 'ptcn' -> finds 普通翠鸟 (photographed + quick assign)
        pal.input_edit.setText("ptcn")
        app.processEvents()
        assert pal._model.rowCount() >= 1
        top_entry = pal._model.entry_at(0)
        assert top_entry is not None
        assert "普通翠鸟" in top_entry.title

        # Search by pinyin 'xz' -> finds 宣纸 theme and switches cleanly
        pal.input_edit.setText("xz")
        app.processEvents()
        matched_titles = [pal._model.entry_at(i).title for i in range(pal._model.rowCount())]  # type: ignore[union-attr]
        assert any("宣纸" in t for t in matched_titles)

        # Scope tab cycling works cleanly
        pal.set_scope("location")
        pal.input_edit.setText("szw")
        app.processEvents()
        assert pal._model.rowCount() >= 1
        assert "深圳湾公园" in pal._model.entry_at(0).title  # type: ignore[union-attr]

        # Shift+Enter on photographed species assigns species directly to selected photos!
        pal.set_scope("species")
        pal.input_edit.setText("ptcn")
        app.processEvents()
        triggered = pal.trigger_current(alt=True)
        assert triggered is True
        app.processEvents()
        # Allow QTimer.singleShot(0, fn) action to run
        for _ in range(5):
            app.processEvents()
        r2 = win.db.get_photo_by_path(str(photos[2]))
        assert r2 is not None and "普通翠鸟" in r2.all_species_cn

        # --- #5 Hero Shared-Element Morph Transition ---
        win.grid_list.select_rows_batch([0], clear_first=True)
        app.processEvents()
        assert win._hero_transition_enabled is True
        assert not win.selection_dock._target_visible

        # Grid -> Loupe launches single-pixmap hero morph cleanly
        win._switch_center_mode(1)
        app.processEvents()
        assert win.center_stack.currentIndex() == 1
        assert win._hero_overlay.is_animating is True

        # Loupe -> Grid cancels prior and launches return morph cleanly
        win._switch_center_mode(0)
        app.processEvents()
        assert win.center_stack.currentIndex() == 0

        # Disabling hero transition keeps mode switch instant without activating overlay
        win.set_hero_transition_enabled(False)
        win._hero_overlay.cancel()
        win._switch_center_mode(1)
        app.processEvents()
        assert win._hero_overlay.is_animating is False

        # Verify dock theme refresh across light/dark switch
        win.set_ui_theme(skin="nordic", mode="light")
        app.processEvents()
        assert win.ui_theme_name == "宣纸"
    finally:
        win.close()
        app.processEvents()
