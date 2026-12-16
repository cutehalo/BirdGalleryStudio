"""Automated unit & GUI tests for Studio Obsidian / Nordic Nature skins and Dark / Light modes."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.theme import (
    NORDIC_DARK,
    NORDIC_LIGHT,
    STUDIO_DARK,
    STUDIO_LIGHT,
    apply_theme_to_app,
    build_stylesheet,
    get_active_theme,
    normalize_skin_mode,
)


def test_four_theme_tokens_and_qss_geometry() -> None:
    for tok in (STUDIO_DARK, STUDIO_LIGHT, NORDIC_DARK, NORDIC_LIGHT):
        qss = build_stylesheet(tok)
        assert f"background-color: {tok.chrome_bg};" in qss
        assert f"color: {tok.text_primary};" in qss
        assert f"border-radius: {tok.radius_card}px;" in qss

        # Verify WCAG AA >= 4.5:1 contrast across key foreground/background token pairs!
        def _rel_lum(hex_c: str) -> float:
            h = hex_c.lstrip("#")
            rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def _cr(c1: str, c2: str) -> float:
            l1, l2 = _rel_lum(c1), _rel_lum(c2)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        for label, fg, bg in (
            ("text_primary/chrome_bg", tok.text_primary, tok.chrome_bg),
            ("text_primary/card_bg", tok.text_primary, tok.card_bg),
            ("text_secondary/card_bg", tok.text_secondary, tok.card_bg),
            ("text_muted/card_bg", tok.text_muted, tok.card_bg),
            ("on_primary/primary", tok.on_primary, tok.primary),
            ("on_primary/primary_hover", tok.on_primary, tok.primary_hover),
            ("on_primary_container/primary_container", tok.on_primary_container, tok.primary_container),
            ("on_secondary_container/secondary_container", tok.on_secondary_container, tok.secondary_container),
            ("on_danger_container/danger_container", tok.on_danger_container, tok.danger_container),
            ("primary/card_bg", tok.primary, tok.card_bg),
            ("secondary/card_bg", tok.secondary, tok.card_bg),
        ):
            assert _cr(fg, bg) >= 4.5, f"{tok.skin}/{tok.mode} {label} contrast too low: {_cr(fg, bg):.2f}:1"

    # Legacy 'material' setting gracefully migrates to 'nordic'
    assert normalize_skin_mode("material", "light") == ("nordic", "light")
    assert STUDIO_LIGHT.display_name == "青瓷"
    assert NORDIC_LIGHT.display_name == "宣纸"
    assert NORDIC_DARK.display_name == "松烟"
    assert STUDIO_DARK.display_name == "玄墨"
    assert NORDIC_LIGHT.chrome_bg == "#F5F1E8"
    assert STUDIO_LIGHT.primary == "#2B6356"


def test_independent_skin_and_light_mode_switching_and_persistence(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])

    photos_dir = tmp_path / "theme_photos"
    photos_dir.mkdir()
    arr = np.full((160, 220, 3), (60, 140, 110), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(photos_dir / "KINGFISHER_01.jpg")

    db_file = tmp_path / "theme_persist.db"
    thumbs_dir = tmp_path / "thumbs"

    win = MainWindow(db_path=db_file, thumbnail_dir=thumbs_dir)
    win.show()
    win.catalog.import_folder(photos_dir)
    win.refresh_all()
    app.processEvents()

    # 1. Default must be 玄墨 (studio/dark) with single theme cycle button and high-contrast QToolTip palette
    from PySide6.QtWidgets import QToolTip

    assert not hasattr(win, "btn_skin_switch")
    assert not hasattr(win, "btn_mode_switch")
    assert win.ui_skin == "studio"
    assert win.ui_mode == "dark"
    assert win.ui_theme_name == "玄墨"
    assert "玄墨" in win.btn_theme_switch.text()
    assert get_active_theme() == STUDIO_DARK
    assert getattr(app, "_fusion_applied", False) is True
    assert QToolTip.palette().toolTipBase().color().lightness() < 60
    assert QToolTip.palette().toolTipText().color().lightness() > 210

    # 2. Single-button click #1: 玄墨 -> 青瓷 (light)
    win.btn_theme_switch.click()
    app.processEvents()
    assert win.ui_theme_name == "青瓷"
    assert "青瓷" in win.btn_theme_switch.text()
    assert get_active_theme() == STUDIO_LIGHT
    assert QToolTip.palette().toolTipBase().color().lightness() > 230
    assert QToolTip.palette().toolTipText().color().lightness() < 50

    # 3. Single-button click #2: 青瓷 -> 宣纸 (warm light)
    win.btn_theme_switch.click()
    app.processEvents()
    assert win.ui_theme_name == "宣纸"
    assert "宣纸" in win.btn_theme_switch.text()
    assert get_active_theme() == NORDIC_LIGHT
    light_popup_l = win.inspector._species_completer.popup().palette().base().color().lightness()
    light_text_l = win.inspector._species_completer.popup().palette().text().color().lightness()
    assert light_popup_l > 220
    assert light_text_l < 60
    for container in (
        win.inspector.current_species_tags_box,
        win.inspector.recent_species_box,
        win.inspector.cl_priority_box,
        win.inspector.cl_report_area,
        win.inspector.fav_spots_box,
        win.inspector.album_checks_container,
    ):
        assert container.styleSheet() == ""

    # 4. Single-button click #3: 宣纸 -> 松烟 (dark)
    win.btn_theme_switch.click()
    app.processEvents()
    assert win.ui_theme_name == "松烟"
    assert "松烟" in win.btn_theme_switch.text()
    assert get_active_theme() == NORDIC_DARK
    dark_popup_l = win.inspector._species_completer.popup().palette().base().color().lightness()
    assert dark_popup_l < 65

    # 5. Single-button click #4: 松烟 -> 玄墨 (completes 4-theme cycle!)
    win.btn_theme_switch.click()
    app.processEvents()
    assert win.ui_theme_name == "玄墨"
    assert get_active_theme() == STUDIO_DARK

    # Switch to 宣纸 before closing to verify DB persistence across restarts
    win.set_ui_theme(skin="nordic", mode="light")
    win.close()
    app.processEvents()

    # 6. Reopen MainWindow on same DB -> must automatically restore 宣纸!
    win2 = MainWindow(db_path=db_file, thumbnail_dir=thumbs_dir)
    win2.show()
    app.processEvents()
    assert win2.ui_theme_name == "宣纸"
    assert "宣纸" in win2.btn_theme_switch.text()
    assert get_active_theme() == NORDIC_LIGHT
    win2.close()
    app.processEvents()

    # Reset global app theme back to Studio Dark for subsequent tests in the process
    apply_theme_to_app(app, skin="studio", mode="dark")
