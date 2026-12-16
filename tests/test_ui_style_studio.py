"""Tests for UIStyleProfile (Classic vs Softo controls), QSS generation, and UIStyleStudioWindow."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

from bird_gallery.gui.theme import (
    THEME_CYCLE_ORDER,
    apply_theme_to_app,
    build_stylesheet,
    get_active_theme,
    get_base_theme,
    resolve_effective_tokens,
    set_active_ui_style,
)
from bird_gallery.gui.ui_studio import UIStyleStudioWindow
from bird_gallery.gui.ui_style_profile import (
    CLASSIC_STYLE_PROFILE,
    SOFTO_STYLE_PROFILE,
    UIStyleProfile,
    load_ui_style_profile,
    reset_ui_style_profile,
    save_ui_style_profile,
)


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_ui_style_profile_save_load_reset(tmp_path: Path) -> None:
    # Default when file absent -> classic
    assert load_ui_style_profile(data_dir=tmp_path) == CLASSIC_STYLE_PROFILE

    saved = save_ui_style_profile(SOFTO_STYLE_PROFILE, data_dir=tmp_path)
    assert saved.exists()
    loaded = load_ui_style_profile(data_dir=tmp_path)
    assert loaded.preset_id == "softo"
    assert loaded.radius_card == 18
    assert loaded.nav_active_style == "floating_pill"

    assert reset_ui_style_profile(data_dir=tmp_path) is True
    assert load_ui_style_profile(data_dir=tmp_path) == CLASSIC_STYLE_PROFILE


def test_softo_profile_preserves_all_4_original_palettes_and_generates_overlay_qss() -> None:
    _ensure_qapp()
    for skin, mode in THEME_CYCLE_ORDER:
        base = get_base_theme(skin, mode)
        eff = resolve_effective_tokens(base, SOFTO_STYLE_PROFILE)
        # Original palette identity & primary/stage/card colors remain intact
        assert eff.display_name == base.display_name
        assert eff.stage_bg == base.stage_bg
        assert eff.chrome_bg == base.chrome_bg
        assert eff.card_bg == base.card_bg
        assert eff.primary == base.primary
        # Softo geometry tokens applied
        assert eff.radius_card == SOFTO_STYLE_PROFILE.radius_card
        assert eff.radius_btn == SOFTO_STYLE_PROFILE.radius_btn
        assert eff.radius_item == SOFTO_STYLE_PROFILE.radius_item

        qss = build_stylesheet(base, style_profile=SOFTO_STYLE_PROFILE)
        assert f"border-radius: {SOFTO_STYLE_PROFILE.radius_card}px;" in qss
        assert "Softo" in qss

    # Reset global active style back to classic so later tests aren't affected
    set_active_ui_style(CLASSIC_STYLE_PROFILE)


def test_ui_studio_window_live_tuner_and_apply_to_target(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    # Suppress modal QMessageBox during headless test
    monkeypatch.setattr("bird_gallery.gui.ui_studio.QMessageBox.information", lambda *a, **kw: None)

    applied_calls: list[tuple[UIStyleProfile, str, str]] = []
    win = UIStyleStudioWindow(
        None,
        target_dir=tmp_path,
        initial_skin="nordic",
        initial_mode="light",
        on_applied=lambda p, s, m: applied_calls.append((p, s, m)),
    )
    try:
        # Opens on Softo preset by default when no override file exists
        assert win._profile.preset_id == "softo"
        assert win.showcase_tabs.count() == 5

        # Adjust card radius & switch to Softo ink CTA
        win.sl_card.slider.setValue(22)
        idx_ink = win.combo_cta.findData("softo_ink")
        assert idx_ink >= 0
        win.combo_cta.setCurrentIndex(idx_ink)
        assert get_active_theme().radius_card == 22

        # Save & apply directly to target directory
        win._on_apply_to_app()
        override_file = tmp_path / "ui_style_override.json"
        assert override_file.exists()
        reloaded = load_ui_style_profile(data_dir=tmp_path)
        assert reloaded.radius_card == 22
        assert reloaded.cta_style == "softo_ink"
        assert len(applied_calls) == 1

        # Reset restores classic and deletes override file
        win._on_reset_classic()
        assert not override_file.exists()
    finally:
        win.close()
        set_active_ui_style(CLASSIC_STYLE_PROFILE)
        apply_theme_to_app(QApplication.instance(), skin="studio", mode="dark", style_profile=CLASSIC_STYLE_PROFILE)
