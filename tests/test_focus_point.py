"""Tests for pure-Python multi-brand EXIF camera AF focus point extraction and Loupe overlay."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from bird_gallery.focus_point import (
    FOCUS_SIZE_LARGE,
    FOCUS_SIZE_MEDIUM,
    FOCUS_SIZE_SMALL,
    FOCUS_STYLE_AUTO,
    FOCUS_STYLE_CANON,
    FOCUS_STYLE_NIKON,
    FOCUS_STYLE_SONY,
    FocusBox,
    _decode_canon_afinfo,
    apply_exif_orientation,
    extract_focus_points,
    resolve_focus_brand_style,
)
from bird_gallery.gui.preview_canvas import LoupePreviewWidget
from bird_gallery.gui.settings_dialog import SettingsDialog


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_exif_orientation_transforms() -> None:
    box = FocusBox(nx=0.25, ny=0.40, nw=0.05, nh=0.08, primary=True)

    b1 = apply_exif_orientation(box, 1)
    assert pytest.approx(b1.nx) == 0.25
    assert pytest.approx(b1.ny) == 0.40

    b3 = apply_exif_orientation(box, 3)
    assert pytest.approx(b3.nx) == 0.75
    assert pytest.approx(b3.ny) == 0.60

    b6 = apply_exif_orientation(box, 6)  # 90 CW portrait
    assert pytest.approx(b6.nx) == 0.60
    assert pytest.approx(b6.ny) == 0.25
    assert pytest.approx(b6.nw) == 0.08
    assert pytest.approx(b6.nh) == 0.05

    b8 = apply_exif_orientation(box, 8)  # 90 CCW portrait
    assert pytest.approx(b8.nx) == 0.40
    assert pytest.approx(b8.ny) == 0.75
    assert pytest.approx(b8.nw) == 0.08
    assert pytest.approx(b8.nh) == 0.05


def test_canon_afinfo3_decoder_synthetic() -> None:
    # Build a synthetic Canon AFInfo3 payload with 2 points, point #1 in focus at (+1000, +500) on 6000x4000
    num_pts = 2
    valid_pts = 2
    af_w, af_h = 6000, 4000
    widths = [240, 300]
    heights = [240, 280]
    xs = [-500, 1000]   # signed
    ys = [0, 500]       # signed (+up)
    in_focus_mask = 0b10  # point index 1 locked
    selected_mask = 0b10
    primary_pt = 1

    raw = struct.pack(
        "<8H2H2H2h2h3H",
        64, 4, num_pts, valid_pts, af_w, af_h, af_w, af_h,
        *widths,
        *heights,
        *xs,
        *ys,
        in_focus_mask,
        selected_mask,
        primary_pt,
    )
    info = _decode_canon_afinfo(raw, "<", "Canon EOS R5", 1, "Canon:AFInfo3")
    assert info is not None
    assert info.brand == "CANON"
    assert len(info.boxes) == 1
    b = info.boxes[0]
    assert b.primary is True
    assert pytest.approx(b.nx, abs=1e-4) == 0.5 + 1000 / 6000.0
    assert pytest.approx(b.ny, abs=1e-4) == 0.5 - 500 / 4000.0
    assert pytest.approx(b.nw, abs=1e-4) == 300 / 6000.0
    assert pytest.approx(b.nh, abs=1e-4) == 280 / 4000.0


def test_sony_real_arw_if_present() -> None:
    arw = Path(r"h:\12360330\DSC08702.ARW")
    if not arw.is_file():
        pytest.skip("Local sample Sony ARW not mounted")
    info = extract_focus_points(arw)
    assert info is not None
    assert info.brand == "SONY"
    assert "6700" in info.model
    assert len(info.boxes) == 1
    b = info.boxes[0]
    assert pytest.approx(b.nx, abs=1e-3) == 3076 / 6192.0
    assert pytest.approx(b.ny, abs=1e-3) == 2064 / 4128.0


def test_settings_dialog_and_loupe_overlay_toggle(qapp) -> None:
    assert resolve_focus_brand_style(FOCUS_STYLE_AUTO, "SONY") == FOCUS_STYLE_SONY
    assert resolve_focus_brand_style(FOCUS_STYLE_AUTO, "NIKON CORPORATION") == FOCUS_STYLE_NIKON
    assert resolve_focus_brand_style(FOCUS_STYLE_AUTO, "Canon") == FOCUS_STYLE_CANON
    assert resolve_focus_brand_style(FOCUS_STYLE_NIKON, "SONY") == FOCUS_STYLE_NIKON

    toggled: list[bool] = []
    styles: list[str] = []
    sizes: list[str] = []
    dlg = SettingsDialog(
        show_focus_point=False,
        focus_point_style=FOCUS_STYLE_AUTO,
        focus_point_size=FOCUS_SIZE_SMALL,
        on_toggle_show_focus_point=lambda v: toggled.append(v),
        on_select_focus_point_style=lambda s: styles.append(s),
        on_select_focus_point_size=lambda z: sizes.append(z),
    )
    assert dlg.btn_show_focus_point.isChecked() is False
    assert dlg.focus_style_buttons[FOCUS_STYLE_SONY].isEnabled() is False
    dlg.btn_show_focus_point.setChecked(True)
    assert toggled == [True]
    assert dlg.focus_style_buttons[FOCUS_STYLE_SONY].isEnabled() is True
    dlg.focus_style_buttons[FOCUS_STYLE_CANON].click()
    dlg.focus_size_buttons[FOCUS_SIZE_MEDIUM].click()
    assert styles == [FOCUS_STYLE_CANON]
    assert sizes == [FOCUS_SIZE_MEDIUM]
    dlg.close()

    loupe = LoupePreviewWidget()
    img = QImage(600, 400, QImage.Format.Format_RGB32)
    img.fill(0xFF334455)
    loupe.canvas.set_full_image(img)
    loupe.set_show_focus_points(True)
    assert loupe.canvas._focus_primary_item.isVisible() is False

    arw = Path(r"h:\12360330\DSC08702.ARW")
    if arw.is_file():
        info = extract_focus_points(arw)
        loupe.canvas.set_focus_point_info(info)
        for st in (FOCUS_STYLE_SONY, FOCUS_STYLE_NIKON, FOCUS_STYLE_CANON):
            loupe.set_focus_point_style(st)
            for sz in (FOCUS_SIZE_SMALL, FOCUS_SIZE_MEDIUM, FOCUS_SIZE_LARGE):
                loupe.set_focus_point_size(sz)
                assert loupe.canvas._focus_primary_item.isVisible() is True
        loupe.set_show_focus_points(False)
        assert loupe.canvas._focus_primary_item.isVisible() is False
    loupe.close()
