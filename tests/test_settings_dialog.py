"""Tests for the dedicated Preferences / Settings module and MainWindow integration."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from bird_gallery.gui.main_window import MainWindow
from bird_gallery.models import ExifMetadata, PhotoRecord
from bird_gallery.stacking import (
    STACK_BURST_GAP_MS_SETTING_KEY,
    STACK_BURST_SETTING_KEY,
)
from bird_gallery.updater import (
    APP_VERSION,
    AUTO_CHECK_UPDATES_KEY,
    UPDATE_SKIPPED_TAG_KEY,
    ReleaseInfo,
    UpdateCheckResult,
)


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_settings_dialog_toggles_stacking_gap_display_theme_and_updates(tmp_path: Path) -> None:
    app = _ensure_qapp()
    photos_dir = tmp_path / "shots"
    photos_dir.mkdir()

    # 2 JPG+RAW frames 600ms apart (Canon without native BurstUUID -> time-gap burst)
    p1_jpg = photos_dir / "IMG_001.jpg"
    p1_raw = photos_dir / "IMG_001.cr3"
    p2_jpg = photos_dir / "IMG_002.jpg"
    Image.new("RGB", (160, 120), (60, 120, 130)).save(p1_jpg, quality=85)
    p1_raw.write_bytes(b"FAKE_RAW")
    Image.new("RGB", (160, 120), (130, 90, 60)).save(p2_jpg, quality=85)

    win = MainWindow(db_path=tmp_path / "settings.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        for p, is_raw, ms in ((p1_jpg, False, 100), (p1_raw, True, 100), (p2_jpg, False, 700)):
            win.db.upsert_photo(
                PhotoRecord(
                    file_path=str(p),
                    folder_path=str(photos_dir),
                    file_name=p.name,
                    file_ext=p.suffix.lower(),
                    file_size=p.stat().st_size,
                    file_mtime=p.stat().st_mtime,
                    is_raw=is_raw,
                    width=160,
                    height=120,
                    taken_date="2026-12-08",
                    thumbnail_path=str(p1_jpg) if is_raw else str(p),
                    exif=ExifMetadata(
                        taken_at="2026-12-08T09:00:00",
                        taken_at_ms=ms,
                        camera_make="CANON",
                        camera_model="EOS R7",
                    ),
                    burst_exif_scanned=True,
                )
            )

        # Pre-seed a skipped update tag to verify clear button
        win.db.set_setting(UPDATE_SKIPPED_TAG_KEY, "v1.2.1")
        win.refresh_all()
        app.processEvents()

        # Removed UI toggles must not exist on MainWindow
        assert hasattr(win, "btn_settings")
        assert win.act_settings in win.toolbox_menu.actions()
        assert not hasattr(win, "act_stack_jpg_raw")
        assert not hasattr(win, "act_stack_bursts")
        assert not hasattr(win, "btn_crop_mode")
        assert not hasattr(win, "btn_caption_mode")

        # Initial: Burst ON (gap=1000ms >= 600ms), JPG+RAW stacking removed -> 1 collapsed JPG burst + 1 standalone RAW = 2 cards
        assert win.grid_list.count() == 2

        dlg = win.create_settings_dialog()
        try:
            # Removed preference toggles must not exist in SettingsDialog
            assert not hasattr(dlg, "btn_stack_jpg_raw")
            assert not hasattr(dlg, "btn_grid_crop_fill")
            assert not hasattr(dlg, "btn_grid_show_filenames")

            # Explicit status text clearly communicates ON/OFF state for burst stacking
            assert dlg.btn_stack_bursts.isChecked() is True
            assert dlg.btn_stack_bursts.text() == "✓ 已开启"
            assert dlg.spin_burst_gap_ms.value() == 1000
            assert dlg.spin_burst_gap_ms.isEnabled() is True
            assert dlg.btn_clear_skipped.isHidden() is False

            # Narrowing burst gap to 400ms (< 600ms) splits the 2 JPG frames into separate cards live (3 total)
            dlg.spin_burst_gap_ms.setValue(400)
            app.processEvents()
            assert win.burst_gap_ms() == 400
            assert win.db.get_setting(STACK_BURST_GAP_MS_SETTING_KEY, "") == "400"
            assert win.grid_list.count() == 3

            # Toggle Burst stacking OFF -> disables spinbox and persists
            dlg.btn_stack_bursts.click()
            app.processEvents()
            assert dlg.btn_stack_bursts.text() == "已关闭"
            assert dlg.spin_burst_gap_ms.isEnabled() is False
            assert win.is_stack_bursts_enabled() is False
            assert win.db.get_setting(STACK_BURST_SETTING_KEY, "") == "0"

            # Switch theme to 宣纸 (nordic, light)
            dlg.theme_buttons[("nordic", "light")].click()
            app.processEvents()
            assert win.ui_theme_name == "宣纸"

            # Toggle auto update check OFF and clear skipped version
            dlg.btn_auto_check_updates.click()
            app.processEvents()
            assert win.should_auto_check_updates() is False
            assert win.db.get_setting(AUTO_CHECK_UPDATES_KEY, "") == "0"

            dlg.btn_clear_skipped.click()
            app.processEvents()
            assert win.db.get_setting(UPDATE_SKIPPED_TAG_KEY, "") == ""
            assert dlg.btn_clear_skipped.isHidden() is True

            # Manual update check feedback: already latest
            dlg.apply_manual_update_result(
                UpdateCheckResult(current_version=APP_VERSION, has_update=False, release=None)
            )
            assert "最新版本" in dlg.lbl_update_status.text()

            # Manual update check feedback: newer release reveals MainWindow update button
            rel = ReleaseInfo(
                tag_name="v1.3.0",
                version="1.3.0",
                title="鸟羽集 v1.3.0",
                body="test",
                html_url="https://example/v1.3.0",
                published_at="2026-12-08",
            )
            with patch.object(win, "_show_update_dialog") as mock_show:
                dlg.apply_manual_update_result(
                    UpdateCheckResult(current_version=APP_VERSION, has_update=True, release=rel)
                )
                assert mock_show.called
                assert "v1.3.0" in dlg.lbl_update_status.text()
                assert win.btn_check_update.isHidden() is False
        finally:
            dlg.close()
            app.processEvents()
    finally:
        win.close()
        app.processEvents()


def test_settings_taxonomy_standard_syncs_ui_and_keeps_platform_exports(tmp_path: Path) -> None:
    import csv

    from bird_gallery.birding_export import (
        export_birding_records_ebird_csv,
        export_birding_records_xls,
    )
    from bird_gallery.taxonomy import (
        TAXONOMY_STANDARD_AVILIST,
        TAXONOMY_STANDARD_SETTING_KEY,
        TAXONOMY_STANDARD_ZHENG4,
    )

    app = _ensure_qapp()
    photos_dir = tmp_path / "birds"
    photos_dir.mkdir()
    p1 = photos_dir / "bittern.jpg"
    p2 = photos_dir / "boobook.jpg"
    Image.new("RGB", (180, 120), (70, 120, 80)).save(p1, quality=85)
    Image.new("RGB", (180, 120), (90, 80, 110)).save(p2, quality=85)

    win = MainWindow(db_path=tmp_path / "tax_sync.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        # Insert photos using AviList names in SQLite
        for p, sp, sci in (
            (p1, "黄苇鳽", "Botaurus sinensis"),
            (p2, "北鹰鸮", "Ninox japonica"),
        ):
            win.db.upsert_photo(
                PhotoRecord(
                    file_path=str(p),
                    folder_path=str(photos_dir),
                    file_name=p.name,
                    file_ext=".jpg",
                    file_size=p.stat().st_size,
                    file_mtime=p.stat().st_mtime,
                    is_raw=False,
                    width=180,
                    height=120,
                    taken_date="2026-12-15",
                    location_name="福州森林公园",
                    location_province="福建",
                    location_city="福州",
                    manual_common_name_cn=sp,
                    manual_scientific_name=sci,
                    thumbnail_path=str(p),
                )
            )

        win.refresh_all()
        win.field_guide_view.refresh()
        app.processEvents()

        # Helper to collect leaf species nodes in left sidebar tree ("按鸟种查看")
        def _sidebar_species_nodes() -> dict[str, object]:
            nodes: dict[str, object] = {}
            tree = win.navigator.tree
            for i in range(tree.topLevelItemCount()):
                sec_item = tree.topLevelItem(i)
                if not sec_item.text(0).startswith("按鸟种查看"):
                    continue
                for o in range(sec_item.childCount()):
                    order_item = sec_item.child(o)
                    for j in range(order_item.childCount()):
                        fam_item = order_item.child(j)
                        for k in range(fam_item.childCount()):
                            sp_item = fam_item.child(k)
                            raw_label = sp_item.text(0).replace("🐦 ", "").strip()
                            sp_name = raw_label.split("  ·  ")[0].strip()
                            nodes[sp_name] = sp_item
            return nodes

        # 1. Default is AviList with 1,508 China species
        assert win.taxonomy.display_standard == TAXONOMY_STANDARD_AVILIST
        assert len(win.taxonomy.all_entries(china_only=True)) == 1508
        assert "AviList" in win.field_guide_view.lbl_title.text()
        assert {"黄苇鳽", "北鹰鸮"}.issubset(set(_sidebar_species_nodes().keys()))

        # Select bittern photo -> inspector shows AviList name
        win.inspector.set_selected_photos([win.db.get_photo_by_path(str(p1))])
        app.processEvents()
        assert "黄苇鳽" in win.inspector.lbl_current_species.text()

        # Verify platform exports in AviList UI mode: BirdReport = Zheng 4th, eBird = AviList
        xls_avi = export_birding_records_xls(
            tmp_path / "avi_br.xls", [("黄苇鳽", 1), ("北鹰鸮", 1)], taxonomy=win.taxonomy
        ).read_bytes()
        assert "黄斑苇鳽".encode("utf-16-le") in xls_avi
        assert "日本鹰鸮".encode("utf-16-le") in xls_avi
        csv_avi = export_birding_records_ebird_csv(
            tmp_path / "avi_eb.csv",
            [("黄苇鳽", 1)],
            taxonomy=win.taxonomy,
            date_str="2026-12-15",
            location_name="福州森林公园",
        )
        rows_avi = list(csv.reader(csv_avi.open(encoding="utf-8")))
        assert rows_avi[0][0] == "黄苇鳽"
        assert (rows_avi[0][1], rows_avi[0][2]) == ("Botaurus", "sinensis")

        # 2. Switch display standard to 郑四版 in Settings dialog
        dlg = win.create_settings_dialog()
        try:
            assert dlg.taxonomy_buttons[TAXONOMY_STANDARD_AVILIST].isChecked() is True
            assert dlg.taxonomy_buttons[TAXONOMY_STANDARD_ZHENG4].isChecked() is False

            dlg.taxonomy_buttons[TAXONOMY_STANDARD_ZHENG4].click()
            app.processEvents()

            assert win.taxonomy.display_standard == TAXONOMY_STANDARD_ZHENG4
            assert win.db.get_setting(TAXONOMY_STANDARD_SETTING_KEY, "") == TAXONOMY_STANDARD_ZHENG4
            assert len(win.taxonomy.all_entries(china_only=True)) == 1508

            # Field guide hero & entries, left sidebar tree, and inspector all updated synchronously
            assert "郑四版" in win.field_guide_view.lbl_title.text()
            fg_overview = win.catalog.get_field_guide(scope="china", status_filter="lit")
            assert fg_overview.total_checklist_count == 1508
            fg_lit_names = {c.common_name_cn for c in fg_overview.cards if c.is_lit}
            assert {"黄斑苇鳽", "日本鹰鸮"}.issubset(fg_lit_names)
            z4_nodes = _sidebar_species_nodes()
            assert {"黄斑苇鳽", "日本鹰鸮"}.issubset(set(z4_nodes.keys()))
            assert "黄斑苇鳽" in win.inspector.lbl_current_species.text()

            # Clicking sidebar leaf under Zheng 4th still finds the SQLite photo tagged as AviList '黄苇鳽'
            found_leaf = z4_nodes["黄斑苇鳽"]
            q, _title = found_leaf.data(0, 0x0100)  # Qt.ItemDataRole.UserRole
            matched = win.db.query_photos(q)
            assert len(matched) == 1 and matched[0].file_path == str(p1)

            # Verify platform exports in Zheng 4th UI mode remain strictly platform-driven
            xls_z4 = export_birding_records_xls(
                tmp_path / "z4_br.xls", [("黄斑苇鳽", 1), ("日本鹰鸮", 1)], taxonomy=win.taxonomy
            ).read_bytes()
            assert "黄斑苇鳽".encode("utf-16-le") in xls_z4
            assert "日本鹰鸮".encode("utf-16-le") in xls_z4
            csv_z4 = export_birding_records_ebird_csv(
                tmp_path / "z4_eb.csv",
                [("黄斑苇鳽", 1)],
                taxonomy=win.taxonomy,
                date_str="2026-12-15",
                location_name="福州森林公园",
            )
            rows_z4 = list(csv.reader(csv_z4.open(encoding="utf-8")))
            assert rows_z4[0][0] == "黄苇鳽"
            assert (rows_z4[0][1], rows_z4[0][2]) == ("Botaurus", "sinensis")
        finally:
            dlg.close()
            app.processEvents()
    finally:
        win.close()
        app.processEvents()


def test_liquid_glass_macos_only_gating_and_bridge(tmp_path: Path, monkeypatch) -> None:
    from PySide6.QtGui import QColor, QPixmap

    import bird_gallery.gui.liquid_glass as lg_mod
    from bird_gallery.gui.liquid_glass import (
        LiquidGlassBackdropFrame,
        fast_frost_pixmap,
        sync_macos_window_glass,
    )
    from bird_gallery.gui.theme import (
        THEME_CYCLE_ORDER,
        build_stylesheet,
        get_active_ui_style,
        get_base_theme,
        set_active_ui_style,
    )
    from bird_gallery.gui.ui_studio import UIStyleStudioWindow
    from bird_gallery.gui.ui_style_profile import (
        CLASSIC_STYLE_PROFILE,
        LIQUID_GLASS_STYLE_PROFILE,
        SOFTO_STYLE_PROFILE,
        UIStyleProfile,
        load_ui_style_profile,
        save_ui_style_profile,
    )

    app = _ensure_qapp()

    # 1. Profile JSON data model
    assert LIQUID_GLASS_STYLE_PROFILE.is_liquid_glass is True
    assert LIQUID_GLASS_STYLE_PROFILE.surface_material == "liquid_glass"
    assert CLASSIC_STYLE_PROFILE.is_liquid_glass is False
    assert UIStyleProfile.from_dict({"preset_id": "classic"}).is_liquid_glass is False
    saved_path = save_ui_style_profile(LIQUID_GLASS_STYLE_PROFILE, data_dir=tmp_path)

    # 2. Windows / non-macOS: Liquid Glass is completely hidden and falls back to Softo
    monkeypatch.setattr(lg_mod, "is_liquid_glass_supported", lambda: False)
    assert load_ui_style_profile(path=saved_path).preset_id == "softo"
    qss_win = build_stylesheet(get_base_theme("nordic", "light"), style_profile=LIQUID_GLASS_STYLE_PROFILE)
    assert "macOS Native Liquid Glass" not in qss_win

    set_active_ui_style(CLASSIC_STYLE_PROFILE)
    win = MainWindow(db_path=tmp_path / "glass.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        win.resize(1200, 760)
        win.show()
        app.processEvents()

        dlg_win = win.create_settings_dialog()
        try:
            assert set(dlg_win.style_preset_buttons.keys()) == {"classic", "softo"}
            assert "liquid_glass" not in dlg_win.style_preset_buttons
        finally:
            dlg_win.close()
            app.processEvents()

        studio_win = UIStyleStudioWindow(win, target_dir=tmp_path)
        try:
            assert studio_win.btn_preset_liquid_glass is None
            assert studio_win.combo_material is None
        finally:
            studio_win.close()
            app.processEvents()

        win.set_ui_style_preset("liquid_glass")
        app.processEvents()
        assert get_active_ui_style().preset_id == "softo"

        # 3. Simulated macOS: full native Liquid Glass QSS, Settings entry, UI Studio entry & safe bridge
        monkeypatch.setattr(lg_mod, "is_liquid_glass_supported", lambda: True)
        saved_path = save_ui_style_profile(LIQUID_GLASS_STYLE_PROFILE, data_dir=tmp_path)
        reloaded_mac = load_ui_style_profile(path=saved_path)
        assert reloaded_mac.preset_id == "liquid_glass"
        assert reloaded_mac.is_liquid_glass is True

        for skin, mode in THEME_CYCLE_ORDER:
            tok = get_base_theme(skin, mode)
            qss = build_stylesheet(tok, style_profile=LIQUID_GLASS_STYLE_PROFILE)
            assert "macOS Native Liquid Glass" in qss
            assert "QWidget#NavSidebarPanel" in qss
            assert "QListView#PhotoGrid" in qss
            assert "QFrame#FloatingToast" in qss

        sample_pm = QPixmap(160, 48)
        sample_pm.fill(QColor("#2F5E51"))
        frosted = fast_frost_pixmap(sample_pm, downscale=8)
        assert not frosted.isNull()
        assert frosted.width() == 160 and frosted.height() == 48

        assert isinstance(win._top_header_bar, LiquidGlassBackdropFrame)
        assert isinstance(win._center_sub_header, LiquidGlassBackdropFrame)
        assert isinstance(win._mode_capsule, LiquidGlassBackdropFrame)

        # In non-Cocoa (Windows/offscreen CI), native AppKit bridge safely no-ops
        monkeypatch.setattr(lg_mod, "macos_native_glass_available", lambda: False)
        assert sync_macos_window_glass(win, enabled=True, is_dark=False, tint_hex="#F4F2ED") == "unsupported"

        studio_mac = UIStyleStudioWindow(win, target_dir=tmp_path)
        try:
            assert studio_mac.btn_preset_liquid_glass is not None
            assert studio_mac.combo_material is not None
        finally:
            studio_mac.close()
            app.processEvents()

        dlg_mac = win.create_settings_dialog()
        try:
            assert set(dlg_mac.style_preset_buttons.keys()) == {"classic", "softo", "liquid_glass"}
            dlg_mac.style_preset_buttons["liquid_glass"].click()
            app.processEvents()

            assert get_active_ui_style().is_liquid_glass is True
            persisted = load_ui_style_profile(data_dir=tmp_path)
            assert persisted.preset_id == "liquid_glass"

            win._center_sub_header._capture_frosted_bleed()
            win._top_header_bar.repaint()
            win._mode_capsule.repaint()
            win._center_sub_header.repaint()
            app.processEvents()

            win.set_ui_theme(skin="studio", mode="light")
            app.processEvents()
            win._center_sub_header._capture_frosted_bleed()
            win._center_sub_header.repaint()
            app.processEvents()

            dlg_mac.style_preset_buttons["classic"].click()
            app.processEvents()
            assert get_active_ui_style().is_liquid_glass is False
            assert load_ui_style_profile(data_dir=tmp_path).preset_id == "classic"
        finally:
            dlg_mac.close()
            app.processEvents()
    finally:
        set_active_ui_style(CLASSIC_STYLE_PROFILE)
        win.close()
        app.processEvents()


def test_loupe_filmstrip_burst_expand_collapse_button(tmp_path: Path) -> None:
    from PIL import Image
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from bird_gallery.models import ExifMetadata, PhotoRecord

    app = _ensure_qapp()
    win = MainWindow(db_path=tmp_path / "burst_film.db", thumbnail_dir=tmp_path / "thumbs")
    try:
        win.set_stack_bursts_enabled(True)
        photos_dir = tmp_path / "burst"
        photos_dir.mkdir(parents=True, exist_ok=True)
        for idx, subsec in enumerate(("100", "250", "400"), start=1):
            p = photos_dir / f"DSC0100{idx}.JPG"
            Image.new("RGB", (64, 48), (40 * idx, 100, 120)).save(p, format="JPEG")
            win.db.upsert_photo(
                PhotoRecord(
                    file_path=str(p),
                    file_name=p.name,
                    folder_path=str(photos_dir),
                    file_ext=".jpg",
                    file_size=p.stat().st_size,
                    file_mtime=p.stat().st_mtime,
                    is_raw=False,
                    width=64,
                    height=48,
                    taken_date="2026-12-16",
                    thumbnail_path=str(p),
                    exif=ExifMetadata(
                        taken_at="2026-12-16T09:00:00",
                        taken_at_ms=int(subsec),
                        camera_model="ILCE-7M4",
                        burst_group_id="BURST-TEST-001",
                        burst_seq=idx,
                    ),
                )
            )

        win.resize(1200, 760)
        win.show()
        win.refresh_all()
        win._switch_center_mode(1)  # Enter Loupe view with bottom filmstrip
        app.processEvents()

        # Collapsed initially: 1 stacked card in filmstrip with clickable "展开 3" button
        assert win.filmstrip.count() == 1
        info_collapsed = win._filmstrip_burst_button_info(0)
        assert info_collapsed == ("展开 3", True, False)

        it0 = win.filmstrip.item(0)
        assert it0 is not None
        rect0 = win.filmstrip.visualItemRect(it0)
        btn_rect = win._filmstrip_delegate.burst_button_rect(rect0, "展开 3", font=win.filmstrip.font())
        click_pt = btn_rect.center()
        assert win._filmstrip_delegate.hit_test_burst_button(rect0, 0, click_pt, font=win.filmstrip.font()) is True

        # Simulate clicking the top-right "展开 3" button directly on the bottom filmstrip viewport
        ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(click_pt),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        handled = win.eventFilter(win.filmstrip.viewport(), ev)
        app.processEvents()
        assert handled is True
        assert win.filmstrip.count() == 3
        assert win._filmstrip_burst_button_info(0) == ("收起 1/3", False, True)
        assert win._filmstrip_burst_button_info(2) == ("收起 3/3", False, True)

        # Clicking "收起 1/3" collapses the stack back into 1 filmstrip card
        it_exp = win.filmstrip.item(0)
        assert it_exp is not None
        rect_exp = win.filmstrip.visualItemRect(it_exp)
        btn_rect2 = win._filmstrip_delegate.burst_button_rect(rect_exp, "收起 1/3", font=win.filmstrip.font())
        ev2 = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(btn_rect2.center()),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        handled2 = win.eventFilter(win.filmstrip.viewport(), ev2)
        app.processEvents()
        assert handled2 is True
        assert win.filmstrip.count() == 1
        assert win._filmstrip_burst_button_info(0) == ("展开 3", True, False)
    finally:
        win.close()
        app.processEvents()
