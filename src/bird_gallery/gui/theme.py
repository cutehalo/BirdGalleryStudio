"""Multi-skin (Studio Obsidian & Nordic Nature) + Dark/Light theme engine, QSS generator, and HiDPI renderers."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.ui_style_profile import (
    CLASSIC_STYLE_PROFILE,
    UIStyleProfile,
    load_ui_style_profile,
)


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Complete semantic color & geometry tokens for a (skin, mode) pair."""

    skin: str  # "studio" | "nordic"
    mode: str  # "dark" | "light"
    display_name: str  # "青瓷" | "宣纸" | "松烟" | "玄墨"

    # Layered surfaces
    stage_bg: str           # L0 Photo grid / Loupe canvas backdrop
    loupe_stage_bg: str     # Deep/neutral photo loupe stage
    chrome_bg: str          # L1 Main window / Sidebar / Top bar
    sub_header_bg: str      # Sub-header & status bar
    card_bg: str            # L2 Inspector cards / GroupBoxes
    card_hero_bg: str       # Highlighted hero card
    list_bg: str            # Lists, tables & trees surface
    list_alt_bg: str        # Alternating table row
    control_bg: str         # L3 Buttons & capsules
    control_hover_bg: str   # Button hover
    control_pressed_bg: str # Button pressed
    input_bg: str           # Text inputs & combos
    input_focus_bg: str     # Focused text input
    popup_bg: str           # Menus & autocomplete popups
    popup_hover_bg: str     # Menu / popup item hover
    disabled_bg: str        # Disabled controls

    # Borders & dividers
    border_subtle: str      # Hairline structural divider
    border_card: str        # Card / panel border
    border_control: str     # Input / button border
    border_strong: str      # Hover / active border

    # Typography
    text_primary: str       # High-emphasis titles & values
    text_secondary: str     # Medium-emphasis labels & body
    text_muted: str         # Hints, captions, section headers
    text_disabled: str      # Disabled foreground

    # Primary & Secondary accents
    primary: str            # Primary brand / action color
    primary_hover: str      # Primary hover
    primary_pressed: str    # Primary pressed
    on_primary: str         # Text on solid primary button
    primary_container: str  # Tonal active container (selected items, pills, checked buttons)
    on_primary_container: str  # Text inside primary_container
    primary_border: str     # Border on tonal primary elements

    secondary: str          # Secondary accent (cyan / sky / slate-blue)
    secondary_container: str
    on_secondary_container: str
    selection_ring: str     # Photo grid active selection border

    # Semantic status colors (Pick / Star / Danger)
    star_fg: str
    star_bg: str
    star_border: str
    danger: str
    danger_container: str
    on_danger_container: str
    danger_border: str

    # Scrollbar
    scrollbar_thumb: str
    scrollbar_hover: str

    # Geometry tokens (Studio crisp vs Material Design 3 rounded & pill)
    radius_card: int
    radius_btn: int
    radius_pill_btn: int
    radius_input: int
    radius_search: int
    radius_capsule: int
    radius_segment: int
    radius_item: int
    radius_grid_card: int
    radius_popup: int
    card_border_px: int

    @property
    def is_dark(self) -> bool:
        return self.mode == "dark"

    @property
    def is_nordic(self) -> bool:
        return self.skin == "nordic"


# ==============================================================================
# 1. Four Curated High-Contrast Themes: 青瓷 / 宣纸 / 松烟 / 玄墨
# ==============================================================================

# 玄墨 (Obsidian Ink — Deep Neutral Dark)
XUANMO_THEME = ThemeTokens(
    skin="studio",
    mode="dark",
    display_name="玄墨",
    stage_bg="#0C0F14",
    loupe_stage_bg="#090B0F",
    chrome_bg="#12161D",
    sub_header_bg="#0F1319",
    card_bg="#181D26",
    card_hero_bg="#1A212C",
    list_bg="#141921",
    list_alt_bg="#181E27",
    control_bg="#1E2530",
    control_hover_bg="#27303F",
    control_pressed_bg="#171D26",
    input_bg="#10141B",
    input_focus_bg="#0C1016",
    popup_bg="#161C25",
    popup_hover_bg="#212B39",
    disabled_bg="#141820",
    border_subtle="#202733",
    border_card="#242C3A",
    border_control="#2E3849",
    border_strong="#44536B",
    text_primary="#F4F7FB",
    text_secondary="#C9D3DF",
    text_muted="#95A3B5",
    text_disabled="#616E80",
    primary="#6BB5D6",
    primary_hover="#84C6E3",
    primary_pressed="#539EC0",
    on_primary="#091D28",
    primary_container="#1A3242",
    on_primary_container="#CBE8F7",
    primary_border="#35627C",
    secondary="#67C2A3",
    secondary_container="#16322B",
    on_secondary_container="#BEEBDB",
    selection_ring="#6BB5D6",
    star_fg="#EBC066",
    star_bg="#2E2513",
    star_border="#C99B3B",
    danger="#EB7588",
    danger_container="#381A23",
    on_danger_container="#FCD0D7",
    danger_border="#B34759",
    scrollbar_thumb="#2B3444",
    scrollbar_hover="#46546B",
    radius_card=10,
    radius_btn=7,
    radius_pill_btn=8,
    radius_input=7,
    radius_search=8,
    radius_capsule=9,
    radius_segment=6,
    radius_item=6,
    radius_grid_card=9,
    radius_popup=8,
    card_border_px=1,
)

# 青瓷 (Celadon Porcelain — Pale Celadon Light)
QINGCI_THEME = ThemeTokens(
    skin="studio",
    mode="light",
    display_name="青瓷",
    stage_bg="#E9F0EC",
    loupe_stage_bg="#DFE8E3",
    chrome_bg="#F3F7F5",
    sub_header_bg="#ECF2EE",
    card_bg="#FFFFFF",
    card_hero_bg="#EEF6F2",
    list_bg="#FFFFFF",
    list_alt_bg="#F4F8F6",
    control_bg="#EDF3EF",
    control_hover_bg="#DFEAE4",
    control_pressed_bg="#D1E0D8",
    input_bg="#E7F0EB",
    input_focus_bg="#FFFFFF",
    popup_bg="#FFFFFF",
    popup_hover_bg="#EDF4F0",
    disabled_bg="#ECF1EE",
    border_subtle="#D4E1DA",
    border_card="#C8D7CF",
    border_control="#96B3A5",
    border_strong="#6F9484",
    text_primary="#182520",
    text_secondary="#354A42",
    text_muted="#4F635B",
    text_disabled="#8B9D95",
    primary="#2B6356",
    primary_hover="#204F44",
    primary_pressed="#183F36",
    on_primary="#F8FCFA",
    primary_container="#D6EAE1",
    on_primary_container="#153B32",
    primary_border="#8BB8A6",
    secondary="#265E73",
    secondary_container="#DCECF2",
    on_secondary_container="#163E4D",
    selection_ring="#2B6356",
    star_fg="#B67C28",
    star_bg="#F9EED7",
    star_border="#D8AE68",
    danger="#B84252",
    danger_container="#F8E2E5",
    on_danger_container="#781F2C",
    danger_border="#DF9BA4",
    scrollbar_thumb="#C0CFC7",
    scrollbar_hover="#96ADA1",
    radius_card=11,
    radius_btn=8,
    radius_pill_btn=9,
    radius_input=8,
    radius_search=9,
    radius_capsule=10,
    radius_segment=7,
    radius_item=7,
    radius_grid_card=10,
    radius_popup=9,
    card_border_px=1,
)

# 松烟 (Pine Soot — Calm Forest Ink Dark)
SONGYAN_THEME = ThemeTokens(
    skin="nordic",
    mode="dark",
    display_name="松烟",
    stage_bg="#141917",
    loupe_stage_bg="#101412",
    chrome_bg="#1A201D",
    sub_header_bg="#161C19",
    card_bg="#212825",
    card_hero_bg="#252F2B",
    list_bg="#1D2320",
    list_alt_bg="#212825",
    control_bg="#27302C",
    control_hover_bg="#313D38",
    control_pressed_bg="#1F2623",
    input_bg="#161C19",
    input_focus_bg="#121715",
    popup_bg="#222A26",
    popup_hover_bg="#2D3833",
    disabled_bg="#191F1C",
    border_subtle="#29322E",
    border_card="#303B36",
    border_control="#3D4B45",
    border_strong="#576A62",
    text_primary="#EDF0EA",
    text_secondary="#C5CCC6",
    text_muted="#9BA7A0",
    text_disabled="#65706A",
    primary="#73B39B",
    primary_hover="#89C6AF",
    primary_pressed="#5D9B84",
    on_primary="#0E2019",
    primary_container="#243C33",
    on_primary_container="#CBE8DC",
    primary_border="#487362",
    secondary="#84AEBF",
    secondary_container="#20323B",
    on_secondary_container="#CFE5EE",
    selection_ring="#73B39B",
    star_fg="#D9B36C",
    star_bg="#362D1D",
    star_border="#A8874A",
    danger="#D97E7A",
    danger_container="#3D2323",
    on_danger_container="#F4C7C5",
    danger_border="#8F4846",
    scrollbar_thumb="#36423D",
    scrollbar_hover="#51625B",
    radius_card=12,
    radius_btn=8,
    radius_pill_btn=10,
    radius_input=8,
    radius_search=10,
    radius_capsule=10,
    radius_segment=7,
    radius_item=8,
    radius_grid_card=11,
    radius_popup=10,
    card_border_px=1,
)

# 宣纸 (Xuan Paper — Warm Rice-Paper Light)
XUANZHI_THEME = ThemeTokens(
    skin="nordic",
    mode="light",
    display_name="宣纸",
    stage_bg="#EAE4D9",
    loupe_stage_bg="#E1DACE",
    chrome_bg="#F5F1E8",
    sub_header_bg="#EFEAE0",
    card_bg="#FCFBF7",
    card_hero_bg="#F5EFE3",
    list_bg="#FCFBF7",
    list_alt_bg="#F6F2EA",
    control_bg="#F2ECE1",
    control_hover_bg="#E6DEC9",
    control_pressed_bg="#DBD0BA",
    input_bg="#EAE2D3",
    input_focus_bg="#FFFFFF",
    popup_bg="#FCFBF7",
    popup_hover_bg="#F0E9DC",
    disabled_bg="#ECE6DA",
    border_subtle="#DDD4C3",
    border_card="#D2C7B4",
    border_control="#B09F84",
    border_strong="#8A795E",
    text_primary="#221F1B",
    text_secondary="#453F37",
    text_muted="#5D554B",
    text_disabled="#968E82",
    primary="#854B2C",
    primary_hover="#6E3C21",
    primary_pressed="#592F19",
    on_primary="#FDFBF7",
    primary_container="#F0DFD3",
    on_primary_container="#4A2512",
    primary_border="#C9A28A",
    secondary="#3A5B50",
    secondary_container="#DCE8E3",
    on_secondary_container="#1E352D",
    selection_ring="#854B2C",
    star_fg="#AD7834",
    star_bg="#F5EAD3",
    star_border="#D4B072",
    danger="#A64646",
    danger_container="#F3DFDD",
    on_danger_container="#6B2424",
    danger_border="#D49894",
    scrollbar_thumb="#CCC3B3",
    scrollbar_hover="#A69C8B",
    radius_card=12,
    radius_btn=8,
    radius_pill_btn=10,
    radius_input=8,
    radius_search=10,
    radius_capsule=10,
    radius_segment=7,
    radius_item=8,
    radius_grid_card=11,
    radius_popup=10,
    card_border_px=1,
)

# Backward-compatible aliases
STUDIO_DARK = XUANMO_THEME
STUDIO_LIGHT = QINGCI_THEME
NORDIC_DARK = SONGYAN_THEME
NORDIC_LIGHT = XUANZHI_THEME

THEMES_REGISTRY: dict[tuple[str, str], ThemeTokens] = {
    ("studio", "light"): QINGCI_THEME,
    ("nordic", "light"): XUANZHI_THEME,
    ("nordic", "dark"): SONGYAN_THEME,
    ("studio", "dark"): XUANMO_THEME,
}

# Single-button cycle order: 青瓷 → 宣纸 → 松烟 → 玄墨
THEME_CYCLE_ORDER: tuple[tuple[str, str], ...] = (
    ("studio", "light"),  # 青瓷
    ("nordic", "light"),  # 宣纸
    ("nordic", "dark"),   # 松烟
    ("studio", "dark"),   # 玄墨
)

_ACTIVE_SKIN: str = "studio"
_ACTIVE_MODE: str = "dark"
_ACTIVE_UI_STYLE: UIStyleProfile = CLASSIC_STYLE_PROFILE


def _blend_hex(hex_a: str, hex_b: str, ratio_b: float) -> str:
    """Linearly blend two `#RRGGBB` hex colors (0.0 = a, 1.0 = b)."""
    try:
        ca = QColor(hex_a)
        cb = QColor(hex_b)
        if not ca.isValid() or not cb.isValid():
            return hex_a
        t = max(0.0, min(1.0, float(ratio_b)))
        r = int(round(ca.red() * (1.0 - t) + cb.red() * t))
        g = int(round(ca.green() * (1.0 - t) + cb.green() * t))
        b = int(round(ca.blue() * (1.0 - t) + cb.blue() * t))
        return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return hex_a


def get_active_ui_style() -> UIStyleProfile:
    return _ACTIVE_UI_STYLE


def set_active_ui_style(profile: UIStyleProfile | None) -> UIStyleProfile:
    global _ACTIVE_UI_STYLE
    _ACTIVE_UI_STYLE = profile if isinstance(profile, UIStyleProfile) else CLASSIC_STYLE_PROFILE
    return _ACTIVE_UI_STYLE


def load_active_ui_style(data_dir: str | Path | None = None) -> UIStyleProfile:
    return set_active_ui_style(load_ui_style_profile(data_dir=data_dir))


def resolve_effective_tokens(
    base: ThemeTokens,
    profile: UIStyleProfile | None = None,
) -> ThemeTokens:
    """Apply a widget-level `UIStyleProfile` cleanly onto one of the 4 original palettes."""
    prof = profile if profile is not None else _ACTIVE_UI_STYLE
    if prof.is_classic_default and not prof.accent_override:
        return base

    updates: dict[str, object] = {
        "radius_card": prof.radius_card,
        "radius_btn": prof.radius_btn,
        "radius_pill_btn": prof.radius_pill_btn,
        "radius_input": prof.radius_input,
        "radius_search": prof.radius_search,
        "radius_capsule": prof.radius_capsule,
        "radius_segment": prof.radius_segment,
        "radius_item": prof.radius_item,
        "radius_grid_card": prof.radius_grid_card,
        "radius_popup": prof.radius_popup,
        "card_border_px": 0 if prof.border_softness == "borderless" else prof.card_border_px,
    }

    if prof.border_softness == "soft":
        updates["border_card"] = _blend_hex(base.border_card, base.chrome_bg, 0.35 if base.is_dark else 0.22)
        updates["border_control"] = _blend_hex(base.border_control, base.chrome_bg, 0.32 if base.is_dark else 0.14)
    elif prof.border_softness == "borderless":
        updates["border_card"] = base.card_bg
        updates["border_control"] = _blend_hex(base.border_subtle, base.chrome_bg, 0.25 if base.is_dark else 0.08)

    if prof.accent_override:
        ac = QColor(prof.accent_override)
        if ac.isValid():
            accent_hex = ac.name().upper()
            luma = 0.299 * ac.red() + 0.587 * ac.green() + 0.114 * ac.blue()
            updates["primary"] = accent_hex
            updates["primary_hover"] = _blend_hex(accent_hex, "#FFFFFF" if base.is_dark else "#000000", 0.14)
            updates["primary_pressed"] = _blend_hex(accent_hex, "#000000", 0.16)
            updates["on_primary"] = "#111615" if luma > 168 else "#FAFBF9"
            updates["selection_ring"] = accent_hex
            updates["primary_container"] = _blend_hex(
                base.card_bg,
                accent_hex,
                0.24 if base.is_dark else 0.16,
            )
            updates["primary_border"] = _blend_hex(
                base.border_control,
                accent_hex,
                0.55 if base.is_dark else 0.45,
            )
            updates["on_primary_container"] = (
                _blend_hex(accent_hex, "#FFFFFF", 0.65)
                if base.is_dark
                else _blend_hex(accent_hex, "#111615", 0.35)
            )

    return replace(base, **updates)


def get_base_theme(skin: str | None = None, mode: str | None = None) -> ThemeTokens:
    s, m = normalize_skin_mode(skin, mode)
    return THEMES_REGISTRY[(s, m)]


def next_theme_pair(skin: str, mode: str) -> tuple[str, str]:
    pair = normalize_skin_mode(skin, mode)
    try:
        idx = THEME_CYCLE_ORDER.index(pair)
    except ValueError:
        return THEME_CYCLE_ORDER[0]
    return THEME_CYCLE_ORDER[(idx + 1) % len(THEME_CYCLE_ORDER)]


def get_theme_display_name(skin: str, mode: str) -> str:
    pair = normalize_skin_mode(skin, mode)
    return THEMES_REGISTRY[pair].display_name


def normalize_skin_mode(skin: str | None = None, mode: str | None = None) -> tuple[str, str]:
    s = (skin or _ACTIVE_SKIN).strip().lower()
    m = (mode or _ACTIVE_MODE).strip().lower()
    # Migrate legacy 'material' setting gracefully to 'nordic'
    if s == "material":
        s = "nordic"
    if s not in ("studio", "nordic"):
        s = "studio"
    if m not in ("dark", "light"):
        m = "dark"
    return s, m


def get_active_theme() -> ThemeTokens:
    return resolve_effective_tokens(THEMES_REGISTRY[(_ACTIVE_SKIN, _ACTIVE_MODE)], _ACTIVE_UI_STYLE)


def set_active_theme(skin: str | None = None, mode: str | None = None) -> ThemeTokens:
    global _ACTIVE_SKIN, _ACTIVE_MODE
    _ACTIVE_SKIN, _ACTIVE_MODE = normalize_skin_mode(skin, mode)
    return get_active_theme()


# ==============================================================================
# 2. Dynamic QSS & QPalette Builder
# ==============================================================================

def _build_ui_style_override_qss(tok: ThemeTokens, prof: UIStyleProfile) -> str:
    """Generate the Softo / custom widget craft overlay QSS without touching layout geometry."""
    if prof.is_classic_default and not prof.accent_override:
        return ""

    density_map = {
        "compact": {"btn": "4px 9px", "pri": "5px 12px", "seg": "4px 10px", "compact": "3px 7px", "inp": "4px 9px", "tree": "4px 10px", "hdr": "5px 18px 5px 10px"},
        "balanced": {"btn": "5px 11px", "pri": "6px 14px", "seg": "5px 12px", "compact": "3px 8px", "inp": "5px 10px", "tree": "6px 12px", "hdr": "7px 20px 7px 12px"},
        "airy": {"btn": "6px 12px", "pri": "7px 15px", "seg": "5px 13px", "compact": "4px 9px", "inp": "6px 11px", "tree": "8px 14px", "hdr": "9px 22px 9px 14px"},
    }
    pad = density_map.get(prof.control_density, density_map["balanced"])
    f_base = prof.font_size_base
    f_small = max(11, f_base - 1)
    f_micro = max(10, f_base - 2)
    t_pad = prof.table_row_padding

    if prof.cta_style == "softo_ink":
        cta_bg = "#F4F4F0" if tok.is_dark else "#1D1B18"
        cta_hover = "#FFFFFF" if tok.is_dark else "#33302B"
        cta_pressed = "#E2E2DC" if tok.is_dark else "#11100E"
        cta_fg = "#161614" if tok.is_dark else "#FAF9F5"
        cta_border = cta_bg
    else:
        cta_bg = tok.primary
        cta_hover = tok.primary_hover
        cta_pressed = tok.primary_pressed
        cta_fg = tok.on_primary
        cta_border = tok.primary

    if prof.nav_active_style == "floating_pill":
        nav_sel_qss = f"""
QTreeWidget::item:selected, QTreeView::item:selected,
QTreeWidget::item:selected:!active, QTreeView::item:selected:!active {{
    background-color: {tok.card_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_card};
    font-weight: 700;
}}
QListWidget::item:selected,
QListWidget::item:selected:!active {{
    background-color: {tok.card_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_card};
    font-weight: 700;
}}
"""
    else:
        nav_sel_qss = ""

    if prof.segment_active_style == "floating_pill":
        seg_sel_qss = f"""
QPushButton#SegmentBtn:checked {{
    background-color: {tok.card_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_card};
    font-weight: 700;
}}
"""
    else:
        seg_sel_qss = ""

    card_border_rule = "none" if prof.border_softness == "borderless" else f"{tok.card_border_px}px solid {tok.border_card}"
    ctrl_border_rule = "none" if prof.border_softness == "borderless" else f"1px solid {tok.border_control}"
    # Keep text inputs & combo boxes clearly legible against light surfaces even in soft/borderless presets
    inp_border_rule = (
        f"1px solid {tok.border_control}"
        if not tok.is_dark or prof.border_softness != "borderless"
        else f"1px solid {tok.border_subtle}"
    )

    # Clamp QSS border-radius to <= half control height so Qt Fusion never snaps rounded corners to 0px
    max_btn_r = 14 if prof.control_density == "airy" else 12
    btn_r = min(tok.radius_btn, max_btn_r)
    pill_r = min(tok.radius_pill_btn, max_btn_r + 1)
    compact_r = min(max(6, tok.radius_btn - 2), 11)
    inp_r = min(tok.radius_input, max_btn_r)
    search_r = min(tok.radius_search, max_btn_r + 1)
    cap_r = min(tok.radius_capsule, max_btn_r + 1)
    seg_r = min(tok.radius_segment, max_btn_r - 1)

    return f"""
/* ---- Custom / Softo Tactile Widget Style Overlay ({prof.display_name}) ---- */
QMainWindow, QDialog, QWidget {{
    font-size: {f_base}px;
}}

QFrame#InspectorCard, QFrame#SelectionHeroCard, QFrame#FieldGuideHero, QGroupBox {{
    border: {card_border_rule};
    border-radius: {tok.radius_card}px;
}}

QFrame#GuideHeroBanner {{
    border: {card_border_rule};
    border-radius: {tok.radius_card + 2}px;
}}

QFrame#ExifPlaque {{
    border: {card_border_rule};
    border-radius: {max(8, tok.radius_card - 4)}px;
}}

QPushButton {{
    border: {ctrl_border_rule};
    border-radius: {btn_r}px;
    padding: {pad["btn"]};
    font-size: {f_small}px;
}}

QPushButton#PrimaryButton {{
    background-color: {cta_bg};
    border: 1px solid {cta_border};
    color: {cta_fg};
    border-radius: {pill_r}px;
    padding: {pad["pri"]};
    font-weight: 700;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {cta_hover};
    border-color: {cta_hover};
    color: {cta_fg};
}}

QPushButton#PrimaryButton:pressed {{
    background-color: {cta_pressed};
    border-color: {cta_pressed};
    color: {cta_fg};
}}

QPushButton#SubtleActionBtn, QPushButton#HeaderMenuBtn, QPushButton#ThemeChoiceBtn {{
    border: {ctrl_border_rule};
    border-radius: {btn_r}px;
    padding: {pad["btn"]};
    font-size: {f_small}px;
}}

QPushButton#CompactActionBtn {{
    border: {ctrl_border_rule};
    border-radius: {compact_r}px;
    padding: {pad["compact"]};
    font-size: {f_micro}px;
}}

QPushButton#CompactIconBtn, QPushButton#HeaderIconBtn, QPushButton#PlusSpeciesBtn {{
    border-radius: {compact_r}px;
    padding: 0px;
}}

QPushButton#MapPickBtn {{
    border-radius: {compact_r}px;
    padding: 3px 9px;
    font-size: {f_micro}px;
}}

QPushButton#ReportItemBtn {{
    border-radius: {compact_r}px;
    padding: 6px 10px;
    font-size: {f_micro}px;
}}

QPushButton#EbirdBadgeBtn {{
    border-radius: {compact_r}px;
    padding: 2px 8px;
    font-size: {f_micro}px;
}}

QPushButton#CardCollapseBtn {{
    border: none;
    padding: 2px 4px 2px 0px;
}}

QPushButton#SubHeaderToggleBtn {{
    border-radius: {compact_r}px;
    padding: 3px 9px;
    font-size: {f_micro}px;
}}

QPushButton#ThemeSwitchBtn {{
    border: {ctrl_border_rule};
    border-radius: {compact_r}px;
    padding: 5px 11px;
    font-size: {f_micro}px;
}}

QPushButton#SettingToggleBtn {{
    border-radius: {pill_r}px;
    padding: 5px 14px;
}}

QPushButton#TagFilterChip, QPushButton#SpeciesTagPill {{
    border-radius: {compact_r}px;
    padding: 4px 11px;
}}

QPushButton#StarPill {{
    border-radius: {compact_r}px;
    padding: 4px 2px;
}}

QFrame#SegmentedCapsule {{
    border: {ctrl_border_rule};
    border-radius: {cap_r}px;
}}

QPushButton#SegmentBtn {{
    border-radius: {seg_r}px;
    padding: {pad["seg"]};
    font-size: {f_small}px;
}}
{seg_sel_qss}

QLineEdit, QComboBox, QDateEdit, QPlainTextEdit, QSpinBox {{
    border: {inp_border_rule};
    border-radius: {inp_r}px;
    padding: {pad["inp"]};
    font-size: {f_small}px;
}}

QLineEdit#SpotlightSearch {{
    border: {inp_border_rule};
    border-radius: {search_r}px;
    padding: {pad["inp"]};
}}

QTreeWidget, QTreeView {{
    background-color: {tok.chrome_bg};
    border: none;
    border-radius: 0px;
    show-decoration-selected: 0;
}}

QTreeWidget#ModernNavTree::item,
QTreeWidget#ModernNavTree::item:hover,
QTreeWidget#ModernNavTree::item:selected,
QTreeWidget#ModernNavTree::item:selected:!active,
QTreeWidget#ModernNavTree::branch,
QTreeWidget#ModernNavTree::branch:hover,
QTreeWidget#ModernNavTree::branch:selected,
QTreeWidget#ModernNavTree::branch:selected:!active {{
    background: transparent;
    background-color: transparent;
    border: none;
    margin: 0px;
    padding: 0px;
}}

QTreeWidget::item, QTreeView::item {{
    padding: {pad["tree"]};
    margin: 2px 4px;
    border: 1px solid transparent;
    border-radius: {tok.radius_item}px;
}}

QListWidget::item {{
    padding: {pad["tree"]};
    margin: 1px 2px;
    border: 1px solid transparent;
    border-radius: {tok.radius_item}px;
}}
{nav_sel_qss}

QTableWidget, QTableView {{
    border: {card_border_rule};
    border-radius: {tok.radius_card}px;
}}

QTableWidget::item, QTableView::item {{
    padding: {t_pad}px 12px;
}}

QHeaderView::section {{
    padding: {pad["hdr"]};
}}

QHeaderView::section:first {{
    border-top-left-radius: {max(0, tok.radius_card - 1)}px;
}}

QHeaderView::section:last {{
    border-top-right-radius: {max(0, tok.radius_card - 1)}px;
}}

QHeaderView::section:only-one {{
    border-top-left-radius: {max(0, tok.radius_card - 1)}px;
    border-top-right-radius: {max(0, tok.radius_card - 1)}px;
}}

QCheckBox::indicator, QListView::indicator {{
    border-radius: {min(8, max(4, tok.radius_btn // 2))}px;
}}

QProgressBar {{
    border-radius: 999px;
}}

QProgressBar::chunk {{
    border-radius: 999px;
}}

QMenu {{
    border-radius: {tok.radius_popup}px;
    padding: 6px;
}}

QMenu::item {{
    border-radius: {max(6, tok.radius_item - 2)}px;
    padding: 6px 14px;
}}
{_build_liquid_glass_qss(tok, prof, btn_r=btn_r, pill_r=pill_r, compact_r=compact_r, inp_r=inp_r, search_r=search_r, cap_r=cap_r, seg_r=seg_r) if _is_liquid_glass_qss_enabled(prof) else ""}
"""


def _is_liquid_glass_qss_enabled(prof: UIStyleProfile) -> bool:
    from bird_gallery.gui.liquid_glass import is_liquid_glass_active

    return is_liquid_glass_active(prof)


def _rgba_from_hex(hex_color: str, alpha: int) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {max(0, min(255, int(alpha)))})"


def _build_liquid_glass_qss(
    tok: ThemeTokens,
    prof: UIStyleProfile,
    *,
    btn_r: int,
    pill_r: int,
    compact_r: int,
    inp_r: int,
    search_r: int,
    cap_r: int,
    seg_r: int,
) -> str:
    """macOS-Exclusive Native Liquid Glass ("琉璃 · 液态玻璃") QSS layer.

    Makes shell chrome (top bar, left sidebar, right inspector shell & floating glass cards)
    translucent so macOS native `NSGlassEffectView` (Tahoe) / `NSVisualEffectView` (Sonoma/Sequoia)
    shines directly through, while keeping PhotoGrid, Filmstrip & LoupeCanvas 100% solid opaque.
    """
    if tok.is_dark:
        sidebar_glass = _rgba_from_hex(tok.chrome_bg, 118)
        inspector_glass = _rgba_from_hex(tok.chrome_bg, 134)
        card_top = _rgba_from_hex(_blend_hex(tok.card_bg, "#FFFFFF", 0.12), 178)
        card_mid = _rgba_from_hex(tok.card_bg, 162)
        card_bot = _rgba_from_hex(_blend_hex(tok.card_bg, "#000000", 0.12), 182)
        hero_top = _rgba_from_hex(_blend_hex(tok.card_hero_bg, tok.primary, 0.18), 188)
        hero_bot = _rgba_from_hex(_blend_hex(tok.card_bg, "#000000", 0.10), 192)

        btn_top = _rgba_from_hex(_blend_hex(tok.control_bg, "#FFFFFF", 0.15), 178)
        btn_bot = _rgba_from_hex(_blend_hex(tok.control_bg, "#000000", 0.10), 186)
        btn_hov_top = _rgba_from_hex(_blend_hex(tok.control_hover_bg, "#FFFFFF", 0.22), 206)
        btn_hov_bot = _rgba_from_hex(_blend_hex(tok.control_hover_bg, tok.primary, 0.10), 210)
        btn_prs_top = _rgba_from_hex(_blend_hex(tok.control_pressed_bg, "#000000", 0.12), 214)
        btn_prs_bot = _rgba_from_hex(tok.control_bg, 198)

        rim_top = "rgba(255, 255, 255, 92)"
        rim_left = "rgba(255, 255, 255, 56)"
        rim_right = _rgba_from_hex(tok.border_card, 165)
        rim_bot = "rgba(0, 0, 0, 120)"

        btn_rim_top = "rgba(255, 255, 255, 102)"
        btn_rim_left = "rgba(255, 255, 255, 60)"
        btn_rim_right = _rgba_from_hex(tok.border_control, 175)
        btn_rim_bot = "rgba(0, 0, 0, 115)"

        seg_track_top = _rgba_from_hex(_blend_hex(tok.stage_bg, "#000000", 0.14), 148)
        seg_track_bot = _rgba_from_hex(_blend_hex(tok.chrome_bg, "#FFFFFF", 0.06), 148)
        seg_act_top = _rgba_from_hex(_blend_hex(tok.card_hero_bg, "#FFFFFF", 0.22), 216)
        seg_act_bot = _rgba_from_hex(_blend_hex(tok.card_bg, tok.primary, 0.14), 212)

        inp_top = _rgba_from_hex(_blend_hex(tok.input_bg, "#000000", 0.12), 182)
        inp_bot = _rgba_from_hex(_blend_hex(tok.input_bg, "#FFFFFF", 0.06), 188)
        popup_top = _rgba_from_hex(_blend_hex(tok.popup_bg, "#FFFFFF", 0.10), 232)
        popup_bot = _rgba_from_hex(_blend_hex(tok.popup_bg, "#000000", 0.08), 238)
    else:
        sidebar_glass = _rgba_from_hex(_blend_hex(tok.chrome_bg, "#FFFFFF", 0.35), 112)
        inspector_glass = _rgba_from_hex(_blend_hex(tok.chrome_bg, "#FFFFFF", 0.30), 128)
        card_top = "rgba(255, 255, 255, 202)"
        card_mid = _rgba_from_hex(_blend_hex(tok.card_bg, "#FFFFFF", 0.55), 178)
        card_bot = _rgba_from_hex(_blend_hex(tok.card_bg, tok.primary, 0.05), 192)
        hero_top = "rgba(255, 255, 255, 214)"
        hero_bot = _rgba_from_hex(_blend_hex(tok.card_hero_bg, tok.primary, 0.08), 196)

        btn_top = "rgba(255, 255, 255, 212)"
        btn_bot = _rgba_from_hex(_blend_hex(tok.control_bg, tok.primary, 0.05), 182)
        btn_hov_top = "rgba(255, 255, 255, 240)"
        btn_hov_bot = _rgba_from_hex(_blend_hex(tok.primary_container, "#FFFFFF", 0.30), 216)
        btn_prs_top = _rgba_from_hex(_blend_hex(tok.control_pressed_bg, tok.primary, 0.08), 212)
        btn_prs_bot = "rgba(255, 255, 255, 198)"

        rim_top = "rgba(255, 255, 255, 248)"
        rim_left = "rgba(255, 255, 255, 215)"
        rim_right = _rgba_from_hex(tok.border_card, 180)
        rim_bot = _rgba_from_hex(_blend_hex(tok.border_control, tok.primary, 0.24), 178)

        btn_rim_top = "rgba(255, 255, 255, 252)"
        btn_rim_left = "rgba(255, 255, 255, 215)"
        btn_rim_right = _rgba_from_hex(tok.border_control, 185)
        btn_rim_bot = _rgba_from_hex(_blend_hex(tok.border_control, tok.primary, 0.30), 196)

        seg_track_top = _rgba_from_hex(_blend_hex(tok.chrome_bg, tok.primary, 0.06), 146)
        seg_track_bot = "rgba(255, 255, 255, 152)"
        seg_act_top = "rgba(255, 255, 255, 244)"
        seg_act_bot = _rgba_from_hex(_blend_hex(tok.card_bg, tok.primary, 0.06), 224)

        inp_top = _rgba_from_hex(_blend_hex(tok.input_bg, "#FFFFFF", 0.28), 205)
        inp_bot = "rgba(255, 255, 255, 222)"
        popup_top = "rgba(255, 255, 255, 238)"
        popup_bot = _rgba_from_hex(_blend_hex(tok.popup_bg, tok.primary, 0.04), 236)

    pri_top = _blend_hex(tok.primary, "#FFFFFF", 0.16 if not tok.is_dark else 0.14)
    pri_bot = _blend_hex(tok.primary, "#000000", 0.12)
    pri_hov_top = _blend_hex(tok.primary_hover, "#FFFFFF", 0.18)
    pri_hov_bot = _blend_hex(tok.primary_hover, "#000000", 0.08)
    pri_rim_top = "rgba(255, 255, 255, 138)"
    pri_rim_bot = _blend_hex(tok.primary, "#000000", 0.26)
    hov_border = _rgba_from_hex(tok.primary_border, 225)
    pill_sel_top = _rgba_from_hex(_blend_hex(tok.primary_container, "#FFFFFF", 0.18 if tok.is_dark else 0.40), 224)
    pill_sel_bot = _rgba_from_hex(tok.primary_container, 206)

    return f"""
/* ---- macOS Native Liquid Glass ("琉璃 · 液态玻璃") Translucent Chrome Layer ---- */
QMainWindow, QWidget#MainRootShell, QSplitter#MainWorkspaceSplitter {{
    background: transparent;
}}

QWidget#NavSidebarPanel {{
    background-color: {sidebar_glass};
    border-right: 1px solid {rim_right};
}}

QWidget#NavSidebarPanel QTabWidget::pane,
QWidget#NavSidebarPanel QTreeWidget,
QWidget#NavSidebarPanel QTreeView {{
    background: transparent;
    background-color: transparent;
}}

QWidget#InspectorSidebarPanel {{
    background-color: {inspector_glass};
    border-left: 1px solid {rim_left};
}}

QWidget#InspectorSidebarPanel QScrollArea,
QWidget#InspectorScrollRoot {{
    background: transparent;
    background-color: transparent;
}}

/* Keep photo curation & field-guide canvas 100% solid and color-accurate! */
QStackedWidget#CenterContentStack,
QListView#PhotoGrid, QListWidget#PhotoGrid {{
    background-color: {tok.stage_bg};
}}

QListView#FilmstripGrid, QListWidget#FilmstripGrid {{
    background-color: {tok.chrome_bg};
}}

QFrame#InspectorCard, QFrame#SelectionHeroCard, QFrame#FieldGuideHero, QGroupBox {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {card_top}, stop:0.55 {card_mid}, stop:1 {card_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
    border-radius: {tok.radius_card}px;
}}

QFrame#GuideHeroBanner {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hero_top}, stop:1 {hero_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
    border-radius: {tok.radius_card + 2}px;
}}

QFrame#ExifPlaque {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {card_top}, stop:1 {card_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
    border-radius: {max(10, tok.radius_card - 4)}px;
}}

QPushButton,
QPushButton#SubtleActionBtn,
QPushButton#HeaderMenuBtn,
QPushButton#ThemeChoiceBtn,
QPushButton#ThemeSwitchBtn,
QPushButton#CompactActionBtn,
QPushButton#SubHeaderToggleBtn,
QPushButton#ReportItemBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_top}, stop:1 {btn_bot});
    border-top: 1px solid {btn_rim_top};
    border-left: 1px solid {btn_rim_left};
    border-right: 1px solid {btn_rim_right};
    border-bottom: 1px solid {btn_rim_bot};
}}

QPushButton:hover,
QPushButton#SubtleActionBtn:hover,
QPushButton#HeaderMenuBtn:hover,
QPushButton#ThemeChoiceBtn:hover,
QPushButton#ThemeSwitchBtn:hover,
QPushButton#CompactActionBtn:hover,
QPushButton#SubHeaderToggleBtn:hover,
QPushButton#ReportItemBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_hov_top}, stop:1 {btn_hov_bot});
    border-color: {hov_border};
    border-top-color: {btn_rim_top};
}}

QPushButton:pressed,
QPushButton#SubtleActionBtn:pressed,
QPushButton#HeaderMenuBtn:pressed,
QPushButton#ThemeChoiceBtn:pressed,
QPushButton#CompactActionBtn:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_prs_top}, stop:1 {btn_prs_bot});
}}

QPushButton#ThemeChoiceBtn:checked,
QPushButton#SubHeaderToggleBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pill_sel_top}, stop:1 {pill_sel_bot});
    border-top: 1px solid {btn_rim_top};
    border-left: 1px solid {hov_border};
    border-right: 1px solid {hov_border};
    border-bottom: 1px solid {hov_border};
    color: {tok.on_primary_container};
    font-weight: 700;
}}

QPushButton#PrimaryButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pri_top}, stop:0.5 {tok.primary}, stop:1 {pri_bot});
    border-top: 1px solid {pri_rim_top};
    border-left: 1px solid {pri_top};
    border-right: 1px solid {pri_bot};
    border-bottom: 1px solid {pri_rim_bot};
    color: {tok.on_primary};
    border-radius: {pill_r}px;
    font-weight: 700;
}}

QPushButton#PrimaryButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pri_hov_top}, stop:1 {pri_hov_bot});
    border-top: 1px solid {pri_rim_top};
    color: {tok.on_primary};
}}

QPushButton#PrimaryButton:pressed {{
    background: {tok.primary_pressed};
    color: {tok.on_primary};
}}

QFrame#SegmentedCapsule {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {seg_track_top}, stop:1 {seg_track_bot});
    border-top: 1px solid {rim_bot if tok.is_dark else rim_right};
    border-left: 1px solid {rim_right};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_top};
    border-radius: {cap_r}px;
}}

QPushButton#SegmentBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {seg_r}px;
}}

QPushButton#SegmentBtn:hover:!checked {{
    background: {"rgba(255, 255, 255, 24)" if tok.is_dark else "rgba(255, 255, 255, 145)"};
}}

QPushButton#SegmentBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {seg_act_top}, stop:1 {seg_act_bot});
    border-top: 1px solid {btn_rim_top};
    border-left: 1px solid {btn_rim_left};
    border-right: 1px solid {btn_rim_right};
    border-bottom: 1px solid {btn_rim_bot};
    color: {tok.text_primary};
    font-weight: 700;
}}

QLineEdit, QComboBox, QDateEdit, QPlainTextEdit, QSpinBox, QLineEdit#SpotlightSearch {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {inp_top}, stop:1 {inp_bot});
    border-top: 1px solid {rim_right};
    border-left: 1px solid {rim_right};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_top if not tok.is_dark else rim_left};
}}

QLineEdit:focus, QComboBox:focus, QLineEdit#SpotlightSearch:focus {{
    background-color: {tok.input_focus_bg};
    border: 1px solid {tok.primary};
}}

QMenu {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {popup_top}, stop:1 {popup_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
    border-radius: {tok.radius_popup}px;
}}

QMenu::item:selected {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pill_sel_top}, stop:1 {pill_sel_bot});
    color: {tok.on_primary_container};
}}

QToolTip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {popup_top}, stop:1 {popup_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
    border-radius: {compact_r}px;
    color: {tok.text_primary};
}}

QLabel#ViewCountPill {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_top}, stop:1 {btn_bot});
    border-top: 1px solid {btn_rim_top};
    border-left: 1px solid {btn_rim_left};
    border-right: 1px solid {btn_rim_right};
    border-bottom: 1px solid {btn_rim_bot};
    border-radius: {compact_r}px;
}}

QFrame#FloatingToast {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {popup_top}, stop:1 {popup_bot});
    border-top: 1px solid {rim_top};
    border-left: 1px solid {rim_left};
    border-right: 1px solid {rim_right};
    border-bottom: 1px solid {rim_bot};
}}
"""


def build_stylesheet(
    t: ThemeTokens | None = None,
    *,
    style_profile: UIStyleProfile | None = None,
) -> str:
    """Generate the full application stylesheet for any (skin, mode) token set + UIStyleProfile."""
    prof = style_profile if style_profile is not None else _ACTIVE_UI_STYLE
    base_tok = t or THEMES_REGISTRY[(_ACTIVE_SKIN, _ACTIVE_MODE)]
    tok = resolve_effective_tokens(base_tok, prof) if style_profile is not None else (t or get_active_theme())

    # Nordic Nature uses calm editorial spacing and subtle organic framing
    btn_pad = "5px 12px" if tok.is_nordic else "5px 10px"
    seg_pad = "5px 15px" if tok.is_nordic else "4px 14px"
    tab_extra = "margin: 0px 3px; border: none; border-bottom: 2px solid transparent;"
    tab_sel_extra = f"color: {tok.text_primary}; border-bottom: 2px solid {tok.primary};"
    grid_card_bg = tok.card_bg if not tok.is_dark else ("#1F2420" if tok.is_nordic else "#141923")
    grid_card_hover = tok.control_hover_bg if not tok.is_dark else ("#29302A" if tok.is_nordic else "#1A212E")
    grid_card_sel_bg = tok.primary_container if tok.is_nordic else (
        "#E0F2FE" if not tok.is_dark else "#162436"
    )
    hover_tint = "rgba(255, 255, 255, 0.05)" if tok.is_dark else "rgba(38, 42, 39, 0.045)"

    return f"""
QMainWindow, QDialog {{
    background-color: {tok.chrome_bg};
    color: {tok.text_primary};
    font-family: "PingFang SC", "Microsoft YaHei UI", "-apple-system", "Segoe UI Variable Display", "Segoe UI", sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {tok.text_primary};
    font-family: "PingFang SC", "Microsoft YaHei UI", "-apple-system", "Segoe UI Variable Display", "Segoe UI", sans-serif;
    font-size: 13px;
}}

QToolTip, QTipLabel {{
    background-color: {"#1E2430" if tok.is_dark else "#FFFFFF"};
    color: {"#F8FAFC" if tok.is_dark else "#0F172A"};
    border: 1px solid {tok.border_strong};
    border-radius: {tok.radius_popup}px;
    padding: 6px 10px;
    font-size: 12px;
}}

QSplitter::handle {{
    background-color: {tok.border_subtle};
    width: 1px;
    height: 1px;
}}

QSplitter::handle:hover {{
    background-color: {tok.selection_ring};
}}

/* ---- Top Command Header & Sub-Headers ---- */
QFrame#TopHeaderBar {{
    background-color: {tok.chrome_bg};
    border-bottom: 1px solid {tok.border_subtle};
}}

QLabel#BrandTitle {{
    font-size: 15px;
    font-weight: 800;
    color: {tok.text_primary};
    letter-spacing: 1px;
    background: transparent;
}}

QFrame#HeaderDivider, QFrame#SectionDivider {{
    background-color: {tok.border_subtle};
}}

QFrame#PrimaryAccentPill {{
    background-color: {tok.primary};
    border: none;
    border-radius: 2px;
}}

QFrame#CenterSubHeader, QWidget#LoupeTopBar {{
    background-color: {tok.sub_header_bg};
    border-bottom: 1px solid {tok.border_subtle};
}}

QFrame#SpeciesTagBar {{
    background-color: {tok.chrome_bg};
    border-bottom: 1px solid {tok.border_subtle};
}}

QPushButton#TagFilterChip {{
    font-size: 11px;
    font-weight: 600;
    padding: 3px 10px;
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    border-radius: 11px;
    color: {tok.text_secondary};
}}

QPushButton#TagFilterChip:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#TagFilterChip:checked {{
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary};
    color: {tok.on_primary_container};
}}

/* ---- Gallery View Controls & Floating Toast ---- */
QPushButton#SubHeaderToggleBtn {{
    font-size: 11px;
    font-weight: 600;
    padding: 3px 9px;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {tok.radius_btn}px;
    color: {tok.text_secondary};
}}

QPushButton#SubHeaderToggleBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_control};
    color: {tok.text_primary};
}}

QPushButton#SubHeaderToggleBtn:checked {{
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    color: {tok.on_primary_container};
}}

QFrame#FloatingToast {{
    background-color: {"rgba(18, 24, 34, 236)" if tok.is_dark else "rgba(26, 36, 48, 234)"};
    border: 1px solid {"rgba(125, 211, 252, 90)" if not tok.is_nordic else "rgba(110, 231, 183, 100)"};
    border-radius: 18px;
}}

QLabel#FloatingToastText {{
    color: #F8FAFC;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}

/* ---- Inspector Optical EXIF Plaque & Collapsible Headers ---- */
QFrame#ExifPlaque {{
    background-color: {tok.sub_header_bg if tok.is_dark else tok.stage_bg};
    border: 1px solid {tok.border_subtle};
    border-radius: {tok.radius_card}px;
}}

QLabel#ExifCameraLine {{
    font-size: 12px;
    font-weight: 700;
    color: {tok.text_primary};
    background: transparent;
}}

QLabel#ExifLensLine {{
    font-size: 11px;
    color: {tok.text_secondary};
    background: transparent;
}}

QLabel#ExifMetricChip {{
    font-family: "Cascadia Mono", "Consolas", "Segoe UI", monospace;
    font-size: 11px;
    font-weight: 700;
    color: {tok.on_primary_container};
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    border-radius: 6px;
    padding: 3px 6px;
}}

QPushButton#CardCollapseBtn {{
    font-size: 12px;
    font-weight: 700;
    color: {tok.text_primary};
    background: transparent;
    border: none;
    text-align: left;
    padding: 1px 0px;
}}

QPushButton#CardCollapseBtn:hover {{
    color: {tok.primary};
}}

/* ---- Song-Aesthetic Field Guide Hero Header ---- */
QFrame#FieldGuideHero {{
    background-color: {tok.card_bg};
    border: 1px solid {tok.border_subtle};
    border-radius: {tok.radius_card + 2}px;
}}

QLabel#GuideHeroTitle {{
    font-family: "PingFang SC", "Microsoft YaHei UI", "-apple-system", "Segoe UI Variable Display", "Segoe UI", sans-serif;
    font-size: 18px;
    font-weight: 700;
    color: {tok.text_primary};
    letter-spacing: 0.5px;
    background: transparent;
}}

QLabel#GuideKpiPill {{
    font-size: 11px;
    font-weight: 700;
    color: {tok.on_primary_container};
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    border-radius: 11px;
    padding: 3px 10px;
}}

QLabel#ViewHeaderTitle {{
    font-size: 13px;
    font-weight: 700;
    color: {tok.text_primary};
    border: none;
    background: transparent;
}}

QLabel#ViewCountPill {{
    color: {tok.text_secondary};
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#LoupeInfoLabel {{
    color: {tok.text_primary};
    font-size: 12px;
    font-weight: 600;
    padding-left: 8px;
    border: none;
    background: transparent;
}}

QLabel#LoupeZoomBadge {{
    color: {tok.on_primary_container};
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    border-radius: {tok.radius_btn}px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 700;
}}

QFrame#SegmentedCapsule {{
    background-color: {tok.stage_bg if tok.is_dark else tok.control_bg};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_capsule}px;
}}

QPushButton#SegmentBtn {{
    background-color: transparent;
    color: {tok.text_muted};
    border: 1px solid transparent;
    border-radius: {tok.radius_segment}px;
    padding: {seg_pad};
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#SegmentBtn:hover:!checked {{
    color: {tok.text_primary};
    background-color: {hover_tint};
}}

QPushButton#SegmentBtn:checked {{
    background-color: {tok.primary_container if tok.is_nordic else tok.card_bg};
    color: {tok.on_primary_container if tok.is_nordic else tok.text_primary};
    border: 1px solid {tok.primary_border if tok.is_nordic else tok.border_strong};
    font-weight: 700;
}}

QPushButton#SegmentBtn:focus {{
    outline: none;
    border: 1px solid {tok.primary};
}}

QPushButton#ThemeSwitchBtn {{
    background-color: {tok.control_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_pill_btn}px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 700;
}}

QPushButton#ThemeSwitchBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.primary};
    color: {tok.text_primary};
}}

QPushButton#ThemeSwitchBtn:focus {{
    outline: none;
    background-color: {tok.control_bg};
    border: 1.5px solid {tok.primary};
    color: {tok.text_primary};
}}

QPushButton#ThemeSwitchBtn:pressed {{
    background-color: {tok.control_pressed_bg};
    color: {tok.text_primary};
}}

QPushButton#ThemeSwitchBtn[activeSkin="true"] {{
    background-color: {tok.primary_container};
    border-color: {tok.primary_border};
    color: {tok.on_primary_container};
}}

QPushButton#ThemeSwitchBtn[activeSkin="true"]:hover,
QPushButton#ThemeSwitchBtn[activeSkin="true"]:focus {{
    outline: none;
    background-color: {tok.primary_container};
    border: 1.5px solid {tok.primary};
    color: {tok.on_primary_container};
}}

QPushButton#UpdateNowBtn {{
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    border-radius: {tok.radius_btn}px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 700;
}}

QPushButton#UpdateNowBtn:hover {{
    background-color: #1D4ED8;
    border-color: #1E40AF;
    color: #FFFFFF;
}}

QPushButton#UpdateNowBtn:pressed {{
    background-color: #1E40AF;
    border-color: #1E3A8A;
    color: #FFFFFF;
}}

QPushButton#UpdateNowBtn:focus {{
    outline: none;
    background-color: #2563EB;
    border: 1.5px solid #93C5FD;
    color: #FFFFFF;
}}

/* ---- Status Bar ---- */
QStatusBar {{
    background-color: {tok.sub_header_bg};
    color: {tok.text_muted};
    border-top: 1px solid {tok.border_subtle};
    font-size: 12px;
}}

QStatusBar::item {{
    border: none;
}}

/* ---- Sidebar & Dialog Tabs ---- */
QTabWidget::pane {{
    border: none;
    background-color: {tok.chrome_bg};
}}

QTabBar {{
    background-color: {tok.chrome_bg};
}}

QTabBar::tab {{
    background-color: transparent;
    color: {tok.text_muted};
    padding: 8px 16px;
    font-size: 12px;
    font-weight: 600;
    {tab_extra}
}}

QTabBar::tab:selected {{
    font-weight: 700;
    {tab_sel_extra}
}}

QTabBar::tab:hover:!selected {{
    color: {tok.text_primary};
    background-color: {hover_tint};
}}

/* ---- Trees, Lists & Tables ---- */
QTreeWidget, QTreeView {{
    background-color: {tok.chrome_bg};
    border: none;
    outline: 0;
    padding: 4px;
    show-decoration-selected: 0;
    selection-background-color: transparent;
}}

QTreeWidget::item, QTreeView::item {{
    padding: 5px 10px;
    margin: 1px 3px;
    border-radius: {tok.radius_item}px;
    color: {tok.text_secondary};
}}

QTreeWidget::item:hover, QTreeView::item:hover {{
    background-color: {tok.control_hover_bg};
    color: {tok.text_primary};
}}

QTreeWidget::item:selected, QTreeView::item:selected,
QTreeWidget::item:selected:!active, QTreeView::item:selected:!active {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
    font-weight: 700;
}}

/* Custom-delegated sidebar tree: delegate paints the full pill & drawBranches paints chevrons (zero gutter box!) */
QTreeWidget#ModernNavTree::item,
QTreeWidget#ModernNavTree::item:hover,
QTreeWidget#ModernNavTree::item:selected,
QTreeWidget#ModernNavTree::item:selected:!active,
QTreeWidget#ModernNavTree::branch,
QTreeWidget#ModernNavTree::branch:hover,
QTreeWidget#ModernNavTree::branch:selected,
QTreeWidget#ModernNavTree::branch:selected:!active {{
    background: transparent;
    background-color: transparent;
    border: none;
    margin: 0px;
    padding: 0px;
}}

QListWidget {{
    background-color: {tok.list_bg};
    border: 1px solid {tok.border_card};
    border-radius: {tok.radius_card}px;
    outline: 0;
    padding: 4px;
    color: {tok.text_primary};
}}

QListWidget::item {{
    border-radius: {tok.radius_item}px;
    padding: 5px 8px;
    color: {tok.text_primary};
}}

QListWidget::item:hover {{
    background-color: {tok.control_hover_bg};
}}

QListWidget::item:selected,
QListWidget::item:selected:!active {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
}}

/* Autocomplete Popups */
QAbstractItemView, QListView {{
    background-color: {tok.popup_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_strong};
    border-radius: {tok.radius_popup}px;
    padding: 4px;
    outline: 0;
    selection-background-color: {tok.primary_container};
    selection-color: {tok.on_primary_container};
}}

QListView::item {{
    background-color: {tok.popup_bg};
    color: {tok.text_primary};
    padding: 6px 10px;
    border-radius: {tok.radius_item}px;
}}

QListView::item:hover {{
    background-color: {tok.popup_hover_bg};
    color: {tok.text_primary};
}}

QListView::item:selected {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
    font-weight: 700;
}}

/* ---- Center Photo Stage, Filmstrip & Field Guide Grids ---- */
QListView#PhotoGrid, QListView#FieldGuideGrid {{
    background-color: {tok.stage_bg};
    border: none;
    border-radius: 0px;
    padding: 12px;
}}

QListView#FilmstripGrid {{
    background-color: {tok.sub_header_bg};
    border: none;
    border-top: 1px solid {tok.border_subtle};
    border-radius: 0px;
    padding: 4px 8px 4px 8px;
}}

QListView#PhotoGrid::item {{
    background-color: {grid_card_bg};
    border: 1px solid {tok.border_card};
    border-radius: {tok.radius_grid_card}px;
    margin: 5px;
    padding: 5px;
    color: {tok.text_secondary};
}}

QListView#PhotoGrid::item:hover {{
    background-color: {grid_card_hover};
    border: 1px solid {tok.border_strong};
    color: {tok.text_primary};
}}

QListView#PhotoGrid::item:selected {{
    background-color: {grid_card_sel_bg};
    border: 2px solid {tok.selection_ring};
    padding: 4px;
    color: {tok.text_primary};
}}

/* Field Guide cards are self-contained Scheme B Museum Specimen cards painted by RippleGridDelegate:
   keep ::item completely transparent with zero margin/padding to eliminate double-box & top/bottom drift. */
QListView#FieldGuideGrid::item,
QListView#FieldGuideGrid::item:hover,
QListView#FieldGuideGrid::item:selected {{
    background-color: transparent;
    border: none;
    margin: 0px;
    padding: 0px;
}}

/* ---- Session-only Focus Detection Filter Bar (Grid view) ---- */
QFrame#FocusFilterBar {{
    background-color: {tok.sub_header_bg};
    border-bottom: 1px solid {tok.border_subtle};
}}

QPushButton#FocusFilterAll,
QPushButton#FocusFilterSharp,
QPushButton#FocusFilterMarginal,
QPushButton#FocusFilterOof,
QPushButton#FocusFilterNoBird {{
    background-color: {tok.control_bg};
    color: {tok.text_secondary};
    border: 1px solid {tok.border_control};
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}

QPushButton#FocusFilterAll:hover,
QPushButton#FocusFilterSharp:hover,
QPushButton#FocusFilterMarginal:hover,
QPushButton#FocusFilterOof:hover,
QPushButton#FocusFilterNoBird:hover {{
    background-color: {tok.control_hover_bg};
    color: {tok.text_primary};
}}

QPushButton#FocusFilterAll:checked {{
    background-color: {tok.primary_container};
    border-color: {tok.primary};
    color: {tok.on_primary_container};
}}

QPushButton#FocusFilterSharp:checked {{
    background-color: rgba(34, 197, 94, 0.22);
    border-color: #22C55E;
    color: {'#86EFAC' if tok.is_dark else '#15803D'};
}}

QPushButton#FocusFilterMarginal:checked {{
    background-color: rgba(245, 158, 11, 0.22);
    border-color: #F59E0B;
    color: {'#FDE68A' if tok.is_dark else '#B45309'};
}}

QPushButton#FocusFilterOof:checked {{
    background-color: rgba(239, 68, 68, 0.22);
    border-color: #EF4444;
    color: {'#FCA5A5' if tok.is_dark else '#B91C1C'};
}}

QPushButton#FocusFilterNoBird:checked {{
    background-color: rgba(148, 163, 184, 0.22);
    border-color: #94A3B8;
    color: {tok.text_primary};
}}

QListView#FilmstripGrid::item {{
    background-color: transparent;
    border: 2px solid transparent;
    border-radius: 6px;
    margin: 1px 3px;
    padding: 3px 3px 2px 3px;
    color: {tok.text_secondary};
    font-size: 9px;
}}

QListView#FilmstripGrid::item:hover {{
    background-color: {tok.control_hover_bg};
    color: {tok.text_primary};
}}

QListView#FilmstripGrid::item:selected,
QListView#FilmstripGrid::item:selected:!active {{
    background-color: {tok.primary_container};
    border: 2px solid {tok.selection_ring};
    color: {tok.on_primary_container};
    font-weight: 700;
}}

QTableWidget, QTableView {{
    background-color: {tok.list_bg};
    alternate-background-color: {tok.list_alt_bg};
    border: 1px solid {tok.border_card};
    border-radius: {tok.radius_card}px;
    padding: 0px;
    gridline-color: {tok.border_subtle};
    color: {tok.text_primary};
    outline: 0;
    selection-background-color: {tok.primary_container};
    selection-color: {tok.on_primary_container};
}}

QTableWidget::item, QTableView::item {{
    padding: 5px 10px;
    border: none;
    color: {tok.text_primary};
}}

QTableWidget::item:hover, QTableView::item:hover {{
    background-color: {tok.control_hover_bg};
}}

QTableWidget::item:selected,
QTableWidget::item:selected:!active,
QTableView::item:selected,
QTableView::item:selected:!active {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
}}

/* Override QAbstractItemView popup frame on QHeaderView: zero outer border ring & pixel-aligned columns */
QHeaderView {{
    background-color: {tok.sub_header_bg};
    border: none;
    border-radius: 0px;
    padding: 0px;
    margin: 0px;
}}

QHeaderView::section {{
    background-color: {tok.sub_header_bg};
    color: {tok.text_secondary};
    border: none;
    border-bottom: 1px solid {tok.border_card};
    border-right: 1px solid {tok.border_subtle};
    padding: 6px 20px 6px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QHeaderView::section:hover {{
    background-color: {tok.control_hover_bg};
    color: {tok.text_primary};
}}

QHeaderView::section:pressed {{
    background-color: {tok.control_pressed_bg};
}}

QHeaderView::section:first {{
    border-top-left-radius: {max(0, tok.radius_card - 1)}px;
}}

QHeaderView::section:last,
QHeaderView::section:only-one {{
    border-right: none;
    border-top-right-radius: {max(0, tok.radius_card - 1)}px;
}}

QHeaderView::section:only-one {{
    border-top-left-radius: {max(0, tok.radius_card - 1)}px;
}}

QTableCornerButton::section {{
    background-color: {tok.sub_header_bg};
    border: none;
    border-bottom: 1px solid {tok.border_card};
}}

/* ---- Buttons ---- */
QPushButton {{
    background-color: {tok.control_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_btn}px;
    padding: {btn_pad};
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton:focus {{
    outline: none;
    background-color: {tok.control_bg};
    border: 1.5px solid {tok.primary};
    color: {tok.text_primary};
}}

QPushButton:pressed {{
    background-color: {tok.control_pressed_bg};
    color: {tok.text_primary};
}}

QPushButton:disabled {{
    background-color: {tok.disabled_bg};
    border-color: {tok.border_subtle};
    color: {tok.text_disabled};
}}

QPushButton:checked {{
    background-color: {tok.primary_container};
    border-color: {tok.primary};
    color: {tok.on_primary_container};
    font-weight: 700;
}}

QPushButton#PrimaryButton {{
    background-color: {tok.primary};
    border: 1px solid {tok.primary};
    color: {tok.on_primary};
    font-weight: 700;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {tok.primary_hover};
    border-color: {tok.primary_hover};
    color: {tok.on_primary};
}}

QPushButton#PrimaryButton:focus {{
    outline: none;
    background-color: {tok.primary};
    border: 1.5px solid {tok.selection_ring};
    color: {tok.on_primary};
}}

QPushButton#PrimaryButton:pressed {{
    background-color: {tok.primary_pressed};
    color: {tok.on_primary};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {tok.disabled_bg};
    border-color: {tok.border_subtle};
    color: {tok.text_disabled};
}}

QPushButton#GhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {tok.text_secondary};
    border-radius: {tok.radius_btn}px;
    padding: 5px 10px;
}}

QPushButton#GhostButton:hover,
QPushButton#GhostButton:focus {{
    outline: none;
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_control};
    color: {tok.text_primary};
}}

QPushButton#SubtleActionBtn {{
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    color: {tok.text_primary};
    border-radius: {tok.radius_btn}px;
    padding: 4px 10px;
    font-size: 12px;
}}

QPushButton#SubtleActionBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#SubtleActionBtn:focus {{
    outline: none;
    background-color: {tok.control_bg};
    border: 1.5px solid {tok.primary};
    color: {tok.text_primary};
}}

QPushButton#SubtleActionBtn:pressed {{
    background-color: {tok.control_pressed_bg};
    color: {tok.text_primary};
}}

QPushButton#HeaderMenuBtn {{
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    color: {tok.text_primary};
    border-radius: {tok.radius_btn}px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#HeaderMenuBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#HeaderMenuBtn:pressed,
QPushButton#HeaderMenuBtn:open {{
    background-color: {tok.primary_container};
    border-color: {tok.primary_border};
    color: {tok.on_primary_container};
}}

QPushButton#HeaderMenuBtn::menu-indicator {{
    image: none;
    width: 0px;
}}

QPushButton#CompactActionBtn {{
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    color: {tok.text_primary};
    border-radius: {tok.radius_btn}px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 500;
}}

QPushButton#CompactActionBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#CompactActionBtn:focus {{
    outline: none;
    background-color: {tok.control_bg};
    border: 1.5px solid {tok.primary};
    color: {tok.text_primary};
}}

QPushButton#CompactActionBtn:pressed {{
    background-color: {tok.control_pressed_bg};
    color: {tok.text_primary};
}}

QPushButton#CompactIconBtn, QPushButton#HeaderIconBtn {{
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_control};
    color: {tok.text_primary};
    border-radius: {tok.radius_btn}px;
    padding: 0px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#CompactIconBtn:hover, QPushButton#HeaderIconBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#CompactIconBtn:pressed, QPushButton#HeaderIconBtn:pressed {{
    background-color: {tok.control_pressed_bg};
    color: {tok.text_primary};
}}

QPushButton#CompactIconBtn:checked, QPushButton#HeaderIconBtn:checked {{
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    color: {tok.on_primary_container};
}}

QWidget#LoupeTopBar QPushButton#SubtleActionBtn,
QWidget#LoupeTopBar QPushButton#SubHeaderToggleBtn {{
    padding: 3px 7px;
}}

QPushButton#PlusSpeciesBtn {{
    font-size: 15px;
    font-weight: 800;
    padding: 0px;
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary};
    color: {tok.on_primary_container};
    border-radius: {tok.radius_btn}px;
}}

QPushButton#PlusSpeciesBtn:hover {{
    background-color: {tok.primary};
    border-color: {tok.primary_hover};
    color: {tok.on_primary};
}}

QPushButton#SpeciesTagPill {{
    font-size: 11px;
    font-weight: 600;
    padding: 3px 10px;
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    border-radius: 12px;
    color: {tok.on_primary_container};
}}

QPushButton#SpeciesTagPill:hover {{
    background-color: {tok.danger_container};
    border-color: {tok.danger};
    color: {tok.on_danger_container};
}}

QPushButton#ReportItemBtn {{
    font-size: 11px;
    font-weight: 600;
    padding: 6px 10px;
    text-align: left;
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    color: {tok.on_primary_container};
    border-radius: {tok.radius_btn}px;
}}

QPushButton#ReportItemBtn:hover {{
    background-color: {tok.primary};
    border-color: {tok.primary_hover};
    color: {tok.on_primary};
    font-weight: 700;
}}

QPushButton#ReportItemBtn:focus {{
    outline: none;
    background-color: {tok.primary_container};
    border: 1.5px solid {tok.primary};
    color: {tok.on_primary_container};
}}

QPushButton#ReportItemBtn:pressed {{
    background-color: {tok.primary_pressed};
    border-color: {tok.primary_pressed};
    color: {tok.on_primary};
}}

QPushButton#EbirdBadgeBtn {{
    font-size: 11px;
    padding: 2px 8px;
    color: {tok.on_primary_container};
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary_border};
    border-radius: {tok.radius_btn}px;
}}

QPushButton#EbirdBadgeBtn:hover,
QPushButton#EbirdBadgeBtn:focus {{
    outline: none;
    background-color: {tok.primary};
    border-color: {tok.primary_hover};
    color: {tok.on_primary};
}}

QPushButton#MapPickBtn {{
    font-size: 11px;
    padding: 2px 9px;
    color: {tok.on_secondary_container};
    background-color: {tok.secondary_container};
    border: 1px solid {tok.secondary};
    border-radius: {tok.radius_btn}px;
    font-weight: 600;
}}

QPushButton#MapPickBtn:hover,
QPushButton#MapPickBtn:pressed {{
    background-color: {tok.secondary};
    color: {"#0F172A" if tok.is_dark else "#FFFFFF"};
}}

QPushButton#MapPickBtn:focus {{
    outline: none;
    background-color: {tok.secondary_container};
    border: 1.5px solid {tok.secondary};
    color: {tok.on_secondary_container};
}}

QPushButton#DangerSubtleBtn {{
    color: {tok.on_danger_container};
    background-color: {tok.danger_container};
    border: 1px solid {tok.danger_border};
}}

QPushButton#DangerSubtleBtn:hover {{
    background-color: {tok.danger};
    border-color: {tok.danger};
    color: #FFFFFF;
}}

QPushButton#DangerPrimaryBtn {{
    color: {tok.on_danger_container};
    background-color: {tok.danger_container};
    border: 1px solid {tok.danger};
    font-weight: 700;
}}

QPushButton#DangerPrimaryBtn:hover {{
    background-color: {tok.danger};
    color: #FFFFFF;
}}

/* Rating & Flag Pills in Inspector */
QPushButton#StarPill {{
    background-color: {tok.list_bg};
    border: 1px solid {tok.border_card};
    border-radius: {tok.radius_btn}px;
    padding: 4px 0px;
    color: {tok.text_muted};
    font-size: 12px;
    font-weight: 700;
}}

QPushButton#StarPill:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.star_border};
    color: {tok.star_fg};
}}

QPushButton#StarPill:checked {{
    background-color: {tok.star_bg};
    border-color: {tok.star_border};
    color: {tok.star_fg};
}}

QPushButton#FlagPickBtn:checked {{
    background-color: {tok.primary_container};
    border-color: {tok.primary};
    color: {tok.on_primary_container};
}}

QPushButton#FlagNeutralBtn:checked {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#FlagRejectBtn:checked {{
    background-color: {tok.danger_container};
    border-color: {tok.danger};
    color: {tok.on_danger_container};
}}

/* ---- Inputs, ComboBoxes, DateEdits & Text Editors ---- */
QLineEdit, QComboBox, QDateEdit, QPlainTextEdit {{
    background-color: {tok.input_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_input}px;
    padding: 5px 10px;
    selection-background-color: {tok.secondary};
    selection-color: #FFFFFF;
}}

QLineEdit:hover, QComboBox:hover, QDateEdit:hover, QPlainTextEdit:hover {{
    border-color: {tok.border_strong};
}}

QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QPlainTextEdit:focus {{
    border: 1.5px solid {tok.primary};
    background-color: {tok.input_focus_bg};
}}

QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled, QPlainTextEdit:disabled {{
    background-color: {tok.disabled_bg};
    border-color: {tok.border_subtle};
    color: {tok.text_disabled};
}}

QLineEdit#SpotlightSearch {{
    background-color: {tok.input_bg};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_search}px;
    padding: 5px 13px;
    color: {tok.text_primary};
}}

QLineEdit#SpotlightSearch:focus {{
    border: 1.5px solid {tok.selection_ring};
    background-color: {tok.input_focus_bg};
}}

QComboBox::drop-down, QDateEdit::drop-down {{
    border: none;
    width: 24px;
    subcontrol-origin: padding;
    subcontrol-position: top right;
}}

QCalendarWidget QWidget {{
    background-color: {tok.popup_bg};
    color: {tok.text_primary};
}}

QCalendarWidget QToolButton {{
    background-color: transparent;
    color: {tok.text_primary};
    border: 1px solid transparent;
    border-radius: {tok.radius_btn}px;
    padding: 4px 8px;
    font-weight: 600;
}}

QCalendarWidget QToolButton:hover {{
    background-color: {tok.popup_hover_bg};
    border-color: {tok.border_control};
}}

QCalendarWidget QAbstractItemView:enabled {{
    background-color: {tok.popup_bg};
    color: {tok.text_primary};
    selection-background-color: {tok.primary};
    selection-color: {tok.on_primary};
    outline: 0;
}}

QCalendarWidget QAbstractItemView:disabled {{
    color: {tok.text_disabled};
}}

QComboBox QAbstractItemView {{
    background-color: {tok.popup_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_strong};
    border-radius: {tok.radius_popup}px;
    padding: 4px;
    selection-background-color: {tok.primary_container};
    selection-color: {tok.on_primary_container};
    outline: 0;
}}

/* ---- Inspector Studio Cards, Field Guide Banner & Semantic Labels ---- */
QFrame#InspectorScrollRoot {{
    background-color: {tok.chrome_bg};
}}

QWidget#TransparentContainer, QWidget#ClReportArea {{
    background-color: transparent;
    border: none;
}}

QFrame#InspectorCard {{
    background-color: {tok.card_bg};
    border: {tok.card_border_px}px solid {tok.border_card};
    border-radius: {tok.radius_card}px;
}}

QFrame#SelectionHeroCard {{
    background-color: {tok.card_hero_bg};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_card}px;
}}

QFrame#GuideHeroBanner {{
    background-color: {tok.card_hero_bg};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_card + 2}px;
}}

QLabel#CardSectionTitle {{
    color: {tok.text_primary};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
}}

QLabel#CardSectionHint, QLabel#MutedHintLabel {{
    color: {tok.text_muted};
    font-size: 11px;
    background: transparent;
}}

QLabel#SecondaryBodyLabel {{
    color: {tok.text_secondary};
    font-size: 12px;
    background: transparent;
}}

QLabel#SelectionTitleLabel {{
    font-size: 12px;
    font-weight: 700;
    color: {tok.text_primary};
    background: transparent;
}}

QLabel#FeedbackBanner, QLabel#StatusBannerBox {{
    color: {tok.on_primary_container};
    background-color: {tok.primary_container};
    border: 1px solid {tok.primary};
    padding: 6px 10px;
    border-radius: {tok.radius_input}px;
    font-weight: 600;
    font-size: 12px;
}}

QLabel#SpeciesStatusLabel, QLabel#AccentPrimaryLabel {{
    color: {tok.primary if not tok.is_dark else tok.on_primary_container};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}

QLabel#AccentSecondaryLabel, QLabel#ExifAccentValue {{
    color: {tok.secondary};
    font-weight: 600;
    background: transparent;
}}

QLabel#GuideHeroTitle {{
    font-size: 16px;
    font-weight: 800;
    color: {tok.text_primary};
    background: transparent;
}}

QLabel#GuideKpiPrimary {{
    font-size: 20px;
    font-weight: 800;
    color: {tok.primary};
    background: transparent;
}}

QLabel#GuideKpiSecondary {{
    font-size: 20px;
    font-weight: 800;
    color: {tok.secondary};
    background: transparent;
}}

QLabel#GuideKpiNeutral {{
    font-size: 20px;
    font-weight: 800;
    color: {tok.text_primary};
    background: transparent;
}}

QGroupBox {{
    background-color: {tok.card_bg};
    border: 1px solid {tok.border_card};
    border-radius: {tok.radius_card}px;
    margin-top: 10px;
    padding: 14px 10px 10px 10px;
    font-weight: 700;
    color: {tok.text_secondary};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: {tok.text_muted};
}}

/* ---- CheckBoxes ---- */
QCheckBox {{
    spacing: 7px;
    color: {tok.text_secondary};
    background: transparent;
}}

QCheckBox:hover {{
    color: {tok.text_primary};
}}

QCheckBox::indicator, QListView::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1.5px solid {tok.border_strong};
    background-color: {tok.input_bg};
}}

QCheckBox::indicator:hover, QListView::indicator:hover {{
    border-color: {tok.primary};
}}

QCheckBox::indicator:checked, QListView::indicator:checked {{
    background-color: {tok.primary};
    border-color: {tok.primary};
}}

QCheckBox::indicator:indeterminate {{
    background-color: {tok.secondary};
    border-color: {tok.secondary};
}}

/* ---- SpinBoxes & Settings Controls ---- */
QSpinBox {{
    background-color: {tok.input_bg};
    color: {tok.text_primary};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_input}px;
    padding: 4px 10px;
    min-height: 22px;
    font-weight: 600;
}}

QSpinBox:hover {{
    border-color: {tok.border_strong};
}}

QSpinBox:focus {{
    border-color: {tok.primary};
    background-color: {tok.input_focus_bg};
}}

QSpinBox:disabled {{
    color: {tok.text_disabled};
    background-color: {tok.disabled_bg};
    border-color: {tok.border_subtle};
}}

QFrame#SettingRowDivider {{
    background-color: {tok.border_subtle};
    max-height: 1px;
    min-height: 1px;
}}

QPushButton#SettingToggleBtn {{
    background-color: {tok.control_bg};
    color: {tok.text_muted};
    border: 1px solid {tok.border_control};
    border-radius: 14px;
    padding: 4px 14px;
    min-width: 86px;
    min-height: 24px;
    font-size: 12px;
    font-weight: 700;
}}

QPushButton#SettingToggleBtn:hover {{
    border-color: {tok.border_strong};
    color: {tok.text_primary};
    background-color: {tok.control_hover_bg};
}}

QPushButton#SettingToggleBtn:checked {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
    border: 1px solid {tok.primary_border};
}}

QPushButton#SettingToggleBtn:checked:hover {{
    border-color: {tok.primary};
}}

QPushButton#ThemeChoiceBtn {{
    background-color: {tok.control_bg};
    color: {tok.text_secondary};
    border: 1px solid {tok.border_control};
    border-radius: {tok.radius_btn}px;
    padding: 5px 12px;
    min-height: 24px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#ThemeChoiceBtn:hover {{
    background-color: {tok.control_hover_bg};
    border-color: {tok.border_strong};
    color: {tok.text_primary};
}}

QPushButton#ThemeChoiceBtn:checked {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
    border: 1.5px solid {tok.primary};
    font-weight: 700;
}}

/* ---- Sliders & Progress Bars ---- */
QSlider::groove:horizontal {{
    height: 4px;
    background: {tok.border_card};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {tok.primary};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {tok.card_bg if not tok.is_dark else tok.text_primary};
    border: 2px solid {tok.primary};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}}

QSlider::handle:horizontal:hover {{
    border-color: {tok.primary_hover};
}}

QProgressBar {{
    background-color: {tok.control_bg};
    border: 1px solid {tok.border_card};
    border-radius: 5px;
    text-align: center;
    color: {tok.text_secondary};
    font-size: 11px;
    font-weight: 600;
    height: 10px;
}}

QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {tok.primary}, stop:1 {tok.secondary});
    border-radius: 4px;
}}

/* ---- Menus ---- */
QMenu {{
    background-color: {tok.popup_bg};
    border: 1px solid {tok.border_strong};
    border-radius: {tok.radius_popup}px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: {tok.radius_item}px;
    color: {tok.text_primary};
}}

QMenu::item:selected {{
    background-color: {tok.primary_container};
    color: {tok.on_primary_container};
}}

QMenu::item:disabled {{
    color: {tok.text_muted};
    background-color: transparent;
}}

QMenu::separator {{
    height: 1px;
    background: {tok.border_subtle};
    margin: 4px 6px;
}}

/* ---- Minimalist Floating ScrollBars ---- */
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}

QScrollBar::handle:vertical {{
    background: {tok.scrollbar_thumb};
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: {tok.scrollbar_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    height: 0px;
    background: transparent;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background: {tok.scrollbar_thumb};
    min-width: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {tok.scrollbar_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    width: 0px;
    background: transparent;
}}
""" + _build_ui_style_override_qss(tok, prof) + """
/* ---- Spring Sliding Segmented Capsule (let sprung pill paint underneath checked button) ---- */
QFrame#SegmentedCapsule[springCapsule="true"] QPushButton#SegmentBtn:checked {
    background: transparent;
    background-color: transparent;
    border: 1px solid transparent;
}
"""


# Backward-compatible default stylesheet constant
DARK_STYLESHEET: str = build_stylesheet(STUDIO_DARK)


def build_qpalette(t: ThemeTokens | None = None) -> QPalette:
    """Build a synchronized QPalette so native Qt popups, dialogs, and item views match the active theme."""
    tok = t or get_active_theme()
    pal = QPalette()
    win_bg = QColor(tok.chrome_bg)
    base_bg = QColor(tok.list_bg)
    alt_bg = QColor(tok.list_alt_bg)
    ctrl_bg = QColor(tok.control_bg)
    fg = QColor(tok.text_primary)
    hl_bg = QColor(tok.primary_container)
    hl_fg = QColor(tok.on_primary_container)

    pal.setColor(QPalette.ColorRole.Window, win_bg)
    pal.setColor(QPalette.ColorRole.Base, base_bg)
    pal.setColor(QPalette.ColorRole.AlternateBase, alt_bg)
    pal.setColor(QPalette.ColorRole.Button, ctrl_bg)
    pal.setColor(QPalette.ColorRole.WindowText, fg)
    pal.setColor(QPalette.ColorRole.Text, fg)
    pal.setColor(QPalette.ColorRole.ButtonText, fg)
    tip_bg = QColor("#1E2430" if tok.is_dark else "#FFFFFF")
    tip_fg = QColor("#F8FAFC" if tok.is_dark else "#0F172A")
    pal.setColor(QPalette.ColorRole.ToolTipBase, tip_bg)
    pal.setColor(QPalette.ColorRole.ToolTipText, tip_fg)
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(tok.text_muted))
    for grp in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(grp, QPalette.ColorRole.Highlight, hl_bg)
        pal.setColor(grp, QPalette.ColorRole.HighlightedText, hl_fg)
        pal.setColor(grp, QPalette.ColorRole.ToolTipBase, tip_bg)
        pal.setColor(grp, QPalette.ColorRole.ToolTipText, tip_fg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(tok.text_disabled))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(tok.text_disabled))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(tok.text_disabled))
    return pal


class _ClickableCursorFilter(QObject):
    """Automatically applies PointingHandCursor to clickable buttons and tab bars (never photo grids)."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Polish and isinstance(watched, (QAbstractButton, QTabBar)):
            if watched.cursor().shape() == Qt.CursorShape.ArrowCursor:
                watched.setCursor(Qt.CursorShape.PointingHandCursor)
        return False


class _GlobalComboWheelGuard(QObject):
    """Block accidental mouse-wheel value changes on ALL closed QComboBox widgets across the entire app,
    while forwarding the wheel event seamlessly to the nearest scrollable ancestor so page scrolling never stalls."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._forwarding = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if self._forwarding or event.type() != QEvent.Type.Wheel:
            return False
        combo: QComboBox | None = None
        if isinstance(watched, QComboBox):
            combo = watched
        elif isinstance(watched, QLineEdit) and isinstance(watched.parent(), QComboBox):
            combo = watched.parent()  # type: ignore[assignment]
        if combo is None:
            return False
        # Keep normal wheel scrolling inside an actually open dropdown popup
        try:
            popup = combo.view()
            if popup is not None and popup.isVisible():
                return False
        except RuntimeError:
            return False

        ancestor = combo.parentWidget()
        target_vp: QWidget | None = None
        while ancestor is not None:
            if isinstance(ancestor, QAbstractScrollArea):
                sb = ancestor.verticalScrollBar()
                if sb is not None and sb.maximum() > sb.minimum():
                    target_vp = ancestor.viewport()
                    break
            ancestor = ancestor.parentWidget()

        if target_vp is not None:
            self._forwarding = True
            try:
                QApplication.sendEvent(target_vp, event)
            finally:
                self._forwarding = False
        else:
            event.ignore()
        return True


def install_global_combo_wheel_guard(app: QApplication | None = None) -> None:
    """Ensure the app-wide QComboBox wheel guard is installed once on *app*."""
    qapp = app or QApplication.instance()
    if isinstance(qapp, QApplication) and not getattr(qapp, "_combo_wheel_guard_installed", False):
        guard = _GlobalComboWheelGuard(qapp)
        qapp.installEventFilter(guard)
        setattr(qapp, "_combo_wheel_guard_ref", guard)
        setattr(qapp, "_combo_wheel_guard_installed", True)


def apply_theme_to_app(
    app: QApplication | None = None,
    *,
    skin: str | None = None,
    mode: str | None = None,
    style_profile: UIStyleProfile | None = None,
) -> ThemeTokens:
    """Activate `(skin, mode)` + optional `UIStyleProfile` globally on `QApplication`."""
    if style_profile is not None:
        set_active_ui_style(style_profile)
    tok = set_active_theme(skin, mode)
    qapp = app or QApplication.instance()
    if isinstance(qapp, QApplication):
        # Force Fusion style once so Windows 11 native style never overrides QToolTip / button hover/focus colors
        if not getattr(qapp, "_fusion_applied", False):
            qapp.setStyle("Fusion")
            setattr(qapp, "_fusion_applied", True)
        if not getattr(qapp, "_cursor_filter_installed", False):
            filt = _ClickableCursorFilter(qapp)
            qapp.installEventFilter(filt)
            setattr(qapp, "_cursor_filter_ref", filt)
            setattr(qapp, "_cursor_filter_installed", True)
        install_global_combo_wheel_guard(qapp)
        from bird_gallery.gui.motion_preview_18 import (
            install_global_animated_checkmarks,
            install_global_dialog_spring_pop,
            install_global_fluid_progress,
        )

        install_global_dialog_spring_pop(qapp)
        install_global_animated_checkmarks(qapp)
        install_global_fluid_progress(qapp)
        # Sync Qt 6.5+ color scheme hint so native popups & tooltips never clash with app light/dark mode
        try:
            hints = qapp.styleHints()
            if hasattr(hints, "setColorScheme") and hasattr(Qt, "ColorScheme"):
                hints.setColorScheme(Qt.ColorScheme.Dark if tok.is_dark else Qt.ColorScheme.Light)
        except Exception:
            pass
        pal = build_qpalette(tok)
        qapp.setPalette(pal)
        QToolTip.setPalette(pal)
        qapp.setStyleSheet(build_stylesheet(tok))
    return tok


def render_calendar_icon(size: int = 16, color_hex: str | None = None) -> QIcon:
    """Render a crisp minimalist vector calendar glyph for inline date-picker fields."""
    tok = get_active_theme()
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen_color = QColor(color_hex or tok.text_secondary)
    pen = QPen(pen_color, 1.5 * dpr)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    # Outer rounded frame
    m = 2.0 * dpr
    top = 3.5 * dpr
    w = px - 2 * m
    h = px - top - m
    p.drawRoundedRect(QRectF(m, top, w, h), 2.5 * dpr, 2.5 * dpr)
    # Top header divider
    header_y = top + 3.6 * dpr
    p.drawLine(QPointF(m, header_y), QPointF(m + w, header_y))
    # Two top calendar rings
    p.drawLine(QPointF(px * 0.34, 1.6 * dpr), QPointF(px * 0.34, top + 1.2 * dpr))
    p.drawLine(QPointF(px * 0.66, 1.6 * dpr), QPointF(px * 0.66, top + 1.2 * dpr))
    # Tiny dot representing selected day
    p.setBrush(QColor(tok.primary))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(px * 0.5, header_y + (px - m - header_y) * 0.52), 1.6 * dpr, 1.6 * dpr)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return QIcon(pm)


class MinimalCalendarPopup(QDialog):
    """Clean, minimalist, theme-aware popup calendar (no week numbers or heavy grid lines)."""

    def __init__(self, anchor: QWidget, initial_date: QDate, on_picked) -> None:
        super().__init__(anchor, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._on_picked = on_picked
        self._selected = initial_date if initial_date.isValid() else QDate.currentDate()
        self._view_year = self._selected.year()
        self._view_month = self._selected.month()
        self._today = QDate.currentDate()

        tok = get_active_theme()
        self.setObjectName("MinimalCalendarPopup")
        self.setFixedWidth(274)
        self.setStyleSheet(
            f"QDialog#MinimalCalendarPopup {{ background-color: {tok.popup_bg}; "
            f"border: 1px solid {tok.border_strong}; border-radius: {tok.radius_popup}px; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        # Compact header: <  [2026年 v] [12月 v]  >  今天
        hdr = QHBoxLayout()
        hdr.setSpacing(4)

        btn_prev = QPushButton("‹")
        btn_prev.setFixedSize(24, 26)
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; "
            f"color: {tok.text_primary}; font-size: 16px; font-weight: 700; padding: 0; }}"
            f"QPushButton:hover {{ background: {tok.popup_hover_bg}; }}"
        )
        btn_prev.clicked.connect(lambda: self._shift_month(-1))
        hdr.addWidget(btn_prev)

        combo_qss = (
            f"QComboBox {{ background: {tok.input_bg}; color: {tok.text_primary}; "
            f"border: 1px solid {tok.border_control}; border-radius: 6px; "
            f"padding: 2px 6px; font-size: 12px; font-weight: 700; }}"
            f"QComboBox:hover {{ border-color: {tok.primary}; }}"
            f"QComboBox::drop-down {{ border: none; width: 14px; }}"
            f"QComboBox QAbstractItemView {{ background: {tok.popup_bg}; color: {tok.text_primary}; "
            f"border: 1px solid {tok.border_strong}; selection-background-color: {tok.primary_container}; "
            f"selection-color: {tok.on_primary_container}; outline: 0; }}"
        )

        self._syncing_ym = False
        self._combo_year = QComboBox(self)
        self._combo_year.setFixedHeight(26)
        self._combo_year.setFixedWidth(78)
        self._combo_year.setStyleSheet(combo_qss)
        max_yr = max(self._today.year() + 2, self._view_year + 2)
        min_yr = min(2000, self._view_year - 2)
        for yr in range(max_yr, min_yr - 1, -1):
            self._combo_year.addItem(f"{yr}年", yr)
        self._combo_year.currentIndexChanged.connect(self._on_ym_combo_changed)
        hdr.addWidget(self._combo_year)

        self._combo_month = QComboBox(self)
        self._combo_month.setFixedHeight(26)
        self._combo_month.setFixedWidth(56)
        self._combo_month.setStyleSheet(combo_qss)
        for mo in range(1, 13):
            self._combo_month.addItem(f"{mo}月", mo)
        self._combo_month.currentIndexChanged.connect(self._on_ym_combo_changed)
        hdr.addWidget(self._combo_month)

        btn_next = QPushButton("›")
        btn_next.setFixedSize(24, 26)
        btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_next.setStyleSheet(btn_prev.styleSheet())
        btn_next.clicked.connect(lambda: self._shift_month(1))
        hdr.addWidget(btn_next)

        btn_today = QPushButton("今天")
        btn_today.setFixedHeight(26)
        btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_today.setStyleSheet(
            f"QPushButton {{ background: {tok.primary_container}; color: {tok.on_primary_container}; "
            f"border: 1px solid {tok.primary_border}; border-radius: 6px; padding: 0 7px; "
            f"font-size: 11px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {tok.primary}; color: {tok.on_primary}; }}"
        )
        btn_today.clicked.connect(lambda: self._pick(QDate.currentDate()))
        hdr.addWidget(btn_today)
        root.addLayout(hdr)

        # Weekday header row (Mon..Sun)
        wk_grid = QGridLayout()
        wk_grid.setContentsMargins(0, 2, 0, 0)
        wk_grid.setHorizontalSpacing(2)
        for col, name in enumerate(("一", "二", "三", "四", "五", "六", "日")):
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedHeight(20)
            lbl.setStyleSheet(
                f"color: {tok.text_muted}; font-size: 11px; font-weight: 600; background: transparent;"
            )
            wk_grid.addWidget(lbl, 0, col)
        root.addLayout(wk_grid)

        # 7x6 flat day buttons
        self._days_grid = QGridLayout()
        self._days_grid.setContentsMargins(0, 0, 0, 0)
        self._days_grid.setHorizontalSpacing(2)
        self._days_grid.setVerticalSpacing(2)
        self._day_btns: list[QPushButton] = []
        self._day_dates: list[QDate] = [QDate.currentDate()] * 42
        for idx in range(42):
            b = QPushButton("")
            b.setFixedSize(32, 28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, i=idx: self._pick(self._day_dates[i]))
            self._days_grid.addWidget(b, idx // 7, idx % 7)
            self._day_btns.append(b)
        root.addLayout(self._days_grid)

        self._render_month()
        self.adjustSize()

        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 3))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = min(max(pos.x(), avail.left() + 4), avail.right() - self.width() - 4)
            y = pos.y()
            if y + self.height() > avail.bottom() - 4:
                y = max(avail.top() + 4, anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 3)
            pos = QPoint(x, y)
        self.move(pos)

    def _on_ym_combo_changed(self, _idx: int) -> None:
        if self._syncing_ym:
            return
        yr = self._combo_year.currentData()
        mo = self._combo_month.currentData()
        if isinstance(yr, int) and isinstance(mo, int):
            self._view_year = yr
            self._view_month = mo
            self._render_month()

    def _shift_month(self, delta: int) -> None:
        d = QDate(self._view_year, self._view_month, 1).addMonths(delta)
        self._view_year = d.year()
        self._view_month = d.month()
        self._render_month()

    def _pick(self, qd: QDate) -> None:
        self.accept()
        self._on_picked(qd)

    def _render_month(self) -> None:
        tok = get_active_theme()
        self._syncing_ym = True
        try:
            y_idx = self._combo_year.findData(self._view_year)
            if y_idx < 0:
                self._combo_year.addItem(f"{self._view_year}年", self._view_year)
                y_idx = self._combo_year.count() - 1
            self._combo_year.setCurrentIndex(y_idx)
            m_idx = self._combo_month.findData(self._view_month)
            if m_idx >= 0:
                self._combo_month.setCurrentIndex(m_idx)
        finally:
            self._syncing_ym = False

        first = QDate(self._view_year, self._view_month, 1)
        # Qt dayOfWeek(): Mon=1 .. Sun=7 -> offset 0..6
        start = first.addDays(-(first.dayOfWeek() - 1))

        for idx, btn in enumerate(self._day_btns):
            d = start.addDays(idx)
            in_month = d.month() == self._view_month and d.year() == self._view_year
            is_sel = d == self._selected
            is_today = d == self._today

            self._day_dates[idx] = d
            btn.setText(str(d.day()))

            if is_sel:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {tok.primary}; color: {tok.on_primary}; "
                    f"border: none; border-radius: 7px; font-size: 12px; font-weight: 700; padding: 0; }}"
                )
            elif is_today:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {tok.primary}; "
                    f"border: 1px solid {tok.primary}; border-radius: 7px; font-size: 12px; font-weight: 700; padding: 0; }}"
                    f"QPushButton:hover {{ background: {tok.primary_container}; color: {tok.on_primary_container}; }}"
                )
            elif in_month:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {tok.text_primary}; "
                    f"border: none; border-radius: 7px; font-size: 12px; font-weight: 500; padding: 0; }}"
                    f"QPushButton:hover {{ background: {tok.popup_hover_bg}; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {tok.text_disabled}; "
                    f"border: none; border-radius: 7px; font-size: 11px; padding: 0; }}"
                    f"QPushButton:hover {{ background: {tok.popup_hover_bg}; color: {tok.text_secondary}; }}"
                )


class DatePickerLineEdit(QLineEdit):
    """Unified date input box with an integrated minimalist calendar icon inside the trailing edge."""

    date_picked = Signal(str)  # Emits YYYY-MM-DD when user picks a day from the popup calendar

    def __init__(self, initial_date: str = "", parent: QWidget | None = None) -> None:
        super().__init__(initial_date, parent)
        self.setPlaceholderText("YYYY-MM-DD")
        self._cal_popup: MinimalCalendarPopup | None = None
        self._cal_action = QAction(render_calendar_icon(15), "选择日期", self)
        self._cal_action.setToolTip("点击打开简洁日历选择日期")
        self._cal_action.triggered.connect(self.open_calendar_popup)
        self.addAction(self._cal_action, QLineEdit.ActionPosition.TrailingPosition)

    def refresh_icon(self) -> None:
        self._cal_action.setIcon(render_calendar_icon(15))

    def open_calendar_popup(self) -> None:
        if not self.isEnabled():
            return
        qd = QDate.fromString(self.text().strip()[:10], "yyyy-MM-dd")

        def _on_picked(picked: QDate) -> None:
            iso = picked.toString("yyyy-MM-dd")
            self.setText(iso)
            self.date_picked.emit(iso)

        self._cal_popup = MinimalCalendarPopup(self, qd, _on_picked)
        self._cal_popup.show()


def show_calendar_popup(
    anchor: QWidget,
    initial_date_str: str,
    on_picked,
) -> MinimalCalendarPopup:
    """Open the minimalist popup calendar anchored below `anchor`."""
    qd = QDate.fromString((initial_date_str or "").strip()[:10], "yyyy-MM-dd")
    popup = MinimalCalendarPopup(anchor, qd, on_picked)
    popup.show()
    return popup


def style_completer_popup(completer: QCompleter | None) -> None:
    """Apply high-contrast active-theme background & text to QCompleter's top-level popup."""
    if completer is None:
        return
    popup = completer.popup()
    if popup is None:
        return

    tok = get_active_theme()
    pal = popup.palette()
    bg = QColor(tok.popup_bg)
    fg = QColor(tok.text_primary)
    hl_bg = QColor(tok.primary_container)
    hl_fg = QColor(tok.on_primary_container)
    for role in (QPalette.ColorRole.Base, QPalette.ColorRole.Window, QPalette.ColorRole.AlternateBase):
        pal.setColor(role, bg)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText):
        pal.setColor(role, fg)
    pal.setColor(QPalette.ColorRole.Highlight, hl_bg)
    pal.setColor(QPalette.ColorRole.HighlightedText, hl_fg)
    popup.setPalette(pal)
    if popup.viewport() is not None:
        popup.viewport().setPalette(pal)

    popup.setStyleSheet(
        f"QAbstractItemView {{ "
        f"background-color: {tok.popup_bg}; color: {tok.text_primary}; border: 1px solid {tok.border_strong}; "
        f"border-radius: {tok.radius_popup}px; padding: 4px; outline: 0; font-size: 12px; "
        f"selection-background-color: {tok.primary_container}; selection-color: {tok.on_primary_container}; }} "
        f"QAbstractItemView::item {{ "
        f"background-color: {tok.popup_bg}; color: {tok.text_primary}; padding: 6px 10px; border-radius: {tok.radius_item}px; }} "
        f"QAbstractItemView::item:hover {{ background-color: {tok.popup_hover_bg}; color: {tok.text_primary}; }} "
        f"QAbstractItemView::item:selected {{ "
        f"background-color: {tok.primary_container}; color: {tok.on_primary_container}; font-weight: 700; }}"
    )


def _hex_to_win32_colorref(hex_color: str) -> int:
    c = QColor(hex_color)
    return (c.blue() << 16) | (c.green() << 8) | c.red()


def apply_window_theme_chrome(widget: QWidget) -> None:
    """Sync native window chrome: Windows DWM dark/light titlebar & macOS-exclusive native Liquid Glass."""
    if os.name == "nt":
        try:
            tok = get_active_theme()
            hwnd = int(widget.winId())
            dwmapi = ctypes.windll.dwmapi
            dark_flag = ctypes.c_int(1 if tok.is_dark else 0)
            res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag))
            if res != 0:
                dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag))
            caption_color = ctypes.c_uint32(_hex_to_win32_colorref(tok.chrome_bg))
            dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
        except Exception:
            pass
        return

    from PySide6.QtWidgets import QMainWindow

    if isinstance(widget, QMainWindow):
        from bird_gallery.gui.liquid_glass import is_liquid_glass_active, sync_macos_window_glass

        tok = get_active_theme()
        sync_macos_window_glass(
            widget,
            enabled=is_liquid_glass_active(),
            is_dark=tok.is_dark,
            tint_hex=tok.chrome_bg,
        )


def enable_windows_dark_titlebar(widget: QWidget) -> None:
    """Backward-compatible alias that syncs window titlebar chrome with the active theme."""
    apply_window_theme_chrome(widget)


# ==============================================================================
# 3. Theme-Aware Vector Logo & HiDPI Card Renderers
# ==============================================================================

_BRAND_ICON_MASTER_PIXMAP: QPixmap | None = None
_BRAND_ICON_CHECKED = False


def _load_brand_icon_master() -> QPixmap | None:
    """Load and cache the bundled B5 optical-feather `data/app_icon.png` master pixmap."""
    global _BRAND_ICON_MASTER_PIXMAP, _BRAND_ICON_CHECKED
    if _BRAND_ICON_CHECKED:
        return _BRAND_ICON_MASTER_PIXMAP
    _BRAND_ICON_CHECKED = True

    import sys
    from pathlib import Path

    search_dirs: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(Path(meipass) / "data")
    here = Path(__file__).resolve()
    search_dirs.append(here.parents[3] / "data")
    search_dirs.append(here.parents[2] / "data")
    for data_dir in search_dirs:
        candidate = data_dir / "app_icon.png"
        if candidate.exists():
            pm = QPixmap(str(candidate))
            if not pm.isNull():
                _BRAND_ICON_MASTER_PIXMAP = pm
                return pm
    return None


def render_brand_logo_pixmap(size: int = 28) -> QPixmap:
    """Render a crisp HiDPI brand emblem from the B5 optical-feather icon (with vector fallback)."""
    master = _load_brand_icon_master()
    if master is not None and not master.isNull():
        dpr = 2.0
        target_px = max(16, int(round(size * dpr)))
        scaled = master.scaled(
            target_px,
            target_px,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        return scaled

    tok = get_active_theme()
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    if tok.is_dark:
        grad.setColorAt(0.0, QColor("#1F2F28" if tok.is_nordic else "#0F2926"))
        grad.setColorAt(1.0, QColor("#25302B" if tok.is_nordic else "#152432"))
    else:
        grad.setColorAt(0.0, QColor(tok.primary_container))
        grad.setColorAt(1.0, QColor(tok.secondary_container))

    radius = size * (0.30 if tok.is_nordic else 0.28)
    bg_path = QPainterPath()
    bg_path.addRoundedRect(QRectF(1.0, 1.0, size - 2.0, size - 2.0), radius, radius)
    painter.fillPath(bg_path, grad)
    painter.setPen(QPen(QColor(tok.primary), 1.2))
    painter.drawPath(bg_path)

    s = float(size)
    wing = QPainterPath()
    wing.moveTo(s * 0.24, s * 0.62)
    wing.quadTo(s * 0.42, s * 0.24, s * 0.76, s * 0.34)
    wing.quadTo(s * 0.58, s * 0.56, s * 0.24, s * 0.62)
    wing_col = tok.primary if tok.is_nordic else ("#10B981" if not tok.is_dark else "#34D399")
    painter.fillPath(wing, QColor(wing_col))

    body = QPainterPath()
    body.moveTo(s * 0.22, s * 0.70)
    body.quadTo(s * 0.52, s * 0.48, s * 0.80, s * 0.56)
    body.quadTo(s * 0.50, s * 0.76, s * 0.22, s * 0.70)
    body_col = tok.secondary if tok.is_nordic else ("#0284C7" if not tok.is_dark else "#38BDF8")
    painter.fillPath(body, QColor(body_col))

    painter.end()
    return pix


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    """Convert an RGB PIL Image into a QPixmap without disk round-trip."""
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


def render_photo_card_from_qimage(
    scaled_qimg: QImage | None,
    *,
    box_size: int = 180,
    is_raw: bool = False,
    species_cn: str = "",
    species_list: list[str] | None = None,
    rating: int = 0,
    pick_flag: int = 0,
    pair_badge: str = "",
    burst_badge: str = "",
    burst_collapsed: bool = False,
    burst_expanded: bool = False,
    burst_total: int = 0,
    scrub_index: int = -1,
    scrub_total: int = 0,
    crop_fill: bool = False,
    placeholder_text: str = "加载中…",
    focus_verdict: str = "",
    focus_badge: str = "",
    is_edited: bool = False,
) -> QPixmap:
    """Render a rounded gallery card supporting both borderless Cover-fill and Full-frame modes."""
    tok = get_active_theme()
    canvas = QPixmap(box_size, box_size)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    is_scrubbing = burst_collapsed and scrub_index >= 0 and scrub_total > 1
    is_mega_burst = burst_collapsed and max(burst_total, scrub_total) > 12
    top_inset = (9.0 if is_mega_burst else 8.0) if burst_collapsed else 2.0
    if burst_collapsed:
        # Strict flush-height inset stacked ledges (100% same outer height as single photo cards)
        border_c = QColor(tok.border_card)
        border_c.setAlpha(150 if tok.is_dark else 185)
        prim_c = QColor(tok.primary)
        base_c = QColor(tok.card_bg)
        ledges = (
            ((3, 18.0, 2.0, 95), (2, 13.0, 4.5, 140), (1, 8.0, 7.0, 190))
            if is_mega_burst
            else ((2, 14.0, 2.0, 125), (1, 8.0, 5.0, 185))
        )
        for ledge_i, inset_x, top_y, alpha in ledges:
            mix = 0.12 + 0.05 * ledge_i
            lc = QColor(
                int(base_c.red() * (1.0 - mix) + prim_c.red() * mix),
                int(base_c.green() * (1.0 - mix) + prim_c.green() * mix),
                int(base_c.blue() * (1.0 - mix) + prim_c.blue() * mix),
                alpha,
            )
            painter.setBrush(lc)
            painter.setPen(QPen(border_c, 1.0))
            painter.drawRoundedRect(QRectF(inset_x, top_y, box_size - inset_x * 2.0, 10.0), 4.5, 4.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    card_rect = QRectF(2.0, top_inset, box_size - 4.0, box_size - top_inset - 2.0)
    radius = 10.0 if tok.is_nordic else 8.0
    card_path = QPainterPath()
    card_path.addRoundedRect(card_rect, radius, radius)

    letterbox_bg = QColor(tok.sub_header_bg if tok.is_dark else tok.stage_bg)
    painter.fillPath(card_path, letterbox_bg)

    if species_list is not None:
        tags = [s.strip() for s in species_list if s and s.strip() and s.strip() != "未知鸟种"]
    elif species_cn and species_cn.strip() and species_cn.strip() != "未知鸟种":
        tags = [species_cn.strip()]
    else:
        tags = []

    font_pt = 8 if box_size >= 132 else 7
    font_badge = QFont("Microsoft YaHei UI", font_pt, QFont.Weight.DemiBold)
    painter.setFont(font_badge)
    metrics = painter.fontMetrics()
    pill_h = metrics.height() + 5
    max_row_w = max(48, box_size - 14)

    tag_rows: list[list[tuple[str, int]]] = []
    if tags:
        cur_row: list[tuple[str, int]] = []
        cur_w = 0
        for sp_name in tags:
            max_txt_w = max(24, max_row_w - 23)
            disp_name = metrics.elidedText(sp_name, Qt.TextElideMode.ElideRight, max_txt_w)
            pw = metrics.horizontalAdvance(disp_name) + 23
            if cur_row and (cur_w + 4 + pw > max_row_w):
                tag_rows.append(cur_row)
                cur_row = [(disp_name, pw)]
                cur_w = pw
            else:
                cur_row.append((disp_name, pw))
                cur_w = pw if not cur_w else (cur_w + 4 + pw)
        if cur_row:
            tag_rows.append(cur_row)

        max_rows = max(1, int(box_size * 0.72) // (pill_h + 3))
        tag_rows = tag_rows[:max_rows]

    avail_w = max(8, int(round(card_rect.width())))
    avail_h = max(8, int(round(card_rect.height())))
    if scaled_qimg is not None and not scaled_qimg.isNull():
        painter.save()
        painter.setClipPath(card_path)
        if crop_fill:
            draw_img = scaled_qimg.scaled(
                avail_w,
                avail_h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (draw_img.width() - avail_w) // 2)
            sy = max(0, (draw_img.height() - avail_h) // 2)
            painter.drawImage(
                QRectF(card_rect.x(), card_rect.y(), float(avail_w), float(avail_h)),
                draw_img,
                QRectF(float(sx), float(sy), float(avail_w), float(avail_h)),
            )
        else:
            if scaled_qimg.width() > avail_w or scaled_qimg.height() > avail_h:
                draw_img = scaled_qimg.scaled(
                    avail_w,
                    avail_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            else:
                draw_img = scaled_qimg
            x = int(round(card_rect.x())) + (avail_w - draw_img.width()) // 2
            y = int(round(card_rect.y())) + (avail_h - draw_img.height()) // 2
            painter.drawImage(x, y, draw_img)
        painter.setOpacity(1.0)

        if tag_rows:
            total_tags_h = len(tag_rows) * pill_h + max(0, len(tag_rows) - 1) * 3
            scrim_h = min(float(box_size - 8), float(total_tags_h + 22))
            grad = QLinearGradient(0, box_size - scrim_h, 0, box_size)
            grad.setColorAt(0.0, QColor(8, 11, 16, 0))
            grad.setColorAt(1.0, QColor(8, 11, 16, 195 if not tok.is_dark else 212))
            painter.fillRect(QRectF(2.0, box_size - scrim_h, box_size - 4.0, scrim_h), grad)
        if is_scrubbing:
            # Hover-scrub indicator: discrete segments for <=12 frames, continuous rail + amber knob for >12 frames
            scrim_bar = QLinearGradient(0.0, card_rect.bottom() - 18.0, 0.0, card_rect.bottom())
            scrim_bar.setColorAt(0.0, QColor(8, 11, 16, 0))
            scrim_bar.setColorAt(1.0, QColor(8, 11, 16, 170))
            painter.fillRect(QRectF(card_rect.left(), card_rect.bottom() - 18.0, card_rect.width(), 18.0), scrim_bar)
            painter.setPen(Qt.PenStyle.NoPen)
            if is_mega_burst:
                rail_pad = 10.0
                rail_x = card_rect.left() + rail_pad
                rail_w = max(12.0, card_rect.width() - rail_pad * 2.0)
                rail_y = card_rect.bottom() - 7.5
                painter.setBrush(QColor(255, 255, 255, 95))
                painter.drawRoundedRect(QRectF(rail_x, rail_y, rail_w, 2.8), 1.4, 1.4)
                frac = max(0.0, min(1.0, float(scrub_index) / max(1.0, float(scrub_total - 1))))
                painter.setBrush(QColor("#FDE68A"))
                painter.drawRoundedRect(QRectF(rail_x, rail_y, max(3.0, rail_w * frac), 2.8), 1.4, 1.4)
                painter.drawEllipse(QPointF(rail_x + rail_w * frac, rail_y + 1.4), 3.6, 3.6)
            else:
                bar_pad = 8.0
                bar_y = card_rect.bottom() - 6.5
                seg_gap = 2.0
                seg_w = max(3.0, (card_rect.width() - bar_pad * 2.0 - seg_gap * (scrub_total - 1)) / scrub_total)
                for s_i in range(scrub_total):
                    sx = card_rect.left() + bar_pad + s_i * (seg_w + seg_gap)
                    painter.setBrush(QColor("#FDE68A") if s_i == scrub_index else QColor(255, 255, 255, 115))
                    painter.drawRoundedRect(QRectF(sx, bar_y, seg_w, 3.0), 1.5, 1.5)
        painter.restore()
    else:
        painter.setPen(QPen(QColor(tok.text_muted)))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.drawText(QRect(0, 0, box_size, box_size), Qt.AlignmentFlag.AlignCenter, placeholder_text)
        painter.setFont(font_badge)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    if focus_verdict in ("sharp", "marginal", "out_of_focus", "no_bird"):
        if focus_verdict == "sharp":
            f_rim = QColor("#34D399" if tok.is_dark else "#16A34A")
            f_w = 2.8
        elif focus_verdict == "marginal":
            f_rim = QColor("#FBBF24" if tok.is_dark else "#D97706")
            f_w = 2.8
        elif focus_verdict == "out_of_focus":
            f_rim = QColor("#F87171" if tok.is_dark else "#DC2626")
            f_w = 2.8
        else:
            f_rim = QColor("#94A3B8")
            f_w = 1.8
        painter.setPen(QPen(f_rim, f_w))
        painter.drawPath(card_path)
    elif burst_expanded:
        exp_col = QColor("#38BDF8") if tok.is_dark else QColor("#0284C7")
        exp_col.setAlpha(195)
        painter.setPen(QPen(exp_col, 2.0))
        painter.drawPath(card_path)
    elif is_scrubbing:
        scrub_rim = QColor(tok.primary)
        scrub_rim.setAlpha(205)
        painter.setPen(QPen(scrub_rim, 1.5))
        painter.drawPath(card_path)
    else:
        rim_col = QColor(255, 255, 255, 20) if tok.is_dark else QColor(15, 23, 42, 26)
        painter.setPen(QPen(rim_col, 1.0))
        painter.drawPath(card_path)

    # Top-left: Optional session Focus Detection verdict & edited derivative pills
    top_pad_y = int(top_inset) + 5
    top_left_y = top_pad_y

    if focus_badge:
        if focus_verdict == "sharp":
            f_bg, f_fg, f_bd, f_dot = (
                QColor(10, 42, 30, 234),
                QColor("#86EFAC"),
                QColor(34, 197, 94, 185),
                QColor("#22C55E"),
            )
        elif focus_verdict == "marginal":
            f_bg, f_fg, f_bd, f_dot = (
                QColor(52, 34, 8, 234),
                QColor("#FDE68A"),
                QColor(245, 158, 11, 185),
                QColor("#F59E0B"),
            )
        elif focus_verdict == "out_of_focus":
            f_bg, f_fg, f_bd, f_dot = (
                QColor(58, 16, 22, 236),
                QColor("#FCA5A5"),
                QColor(239, 68, 68, 195),
                QColor("#EF4444"),
            )
        else:
            f_bg, f_fg, f_bd, f_dot = (
                QColor(24, 32, 42, 222),
                QColor("#CBD5E1"),
                QColor(148, 163, 184, 150),
                QColor("#94A3B8"),
            )
        _draw_frosted_pill(
            painter,
            7,
            top_left_y,
            focus_badge,
            bg=f_bg,
            fg=f_fg,
            border=f_bd,
            dot_color=f_dot,
        )
        top_left_y += pill_h + 3

    if is_edited:
        _draw_frosted_pill(
            painter,
            7,
            top_left_y,
            "精修",
            bg=QColor(16, 44, 52, 224),
            fg=QColor("#7DD3FC"),
            border=QColor(56, 189, 248, 165),
            dot_color=QColor("#38BDF8"),
        )

    # Top-right: Burst stack count/index & RAW/JPG+RAW badge
    top_right_y = top_pad_y
    if burst_badge:
        bb_w = metrics.horizontalAdvance(burst_badge) + 12
        if burst_collapsed:
            _draw_frosted_pill(
                painter,
                max(7, box_size - bb_w - 7),
                top_right_y,
                burst_badge,
                bg=QColor(38, 28, 12, 232),
                fg=QColor("#FDE68A"),
                border=QColor(245, 158, 11, 175),
            )
        else:
            _draw_frosted_pill(
                painter,
                max(7, box_size - bb_w - 7),
                top_right_y,
                burst_badge,
                bg=QColor(12, 34, 48, 224),
                fg=QColor("#BAE6FD"),
                border=QColor(56, 189, 248, 165),
            )
        top_right_y += pill_h + 3

    if pair_badge:
        pb_w = metrics.horizontalAdvance(pair_badge) + 12
        _draw_frosted_pill(
            painter,
            max(7, box_size - pb_w - 7),
            top_right_y,
            pair_badge,
            bg=QColor(15, 28, 36, 224),
            fg=QColor("#7DD3FC"),
            border=QColor(56, 189, 248, 125),
        )
    elif is_raw:
        raw_w = metrics.horizontalAdvance("RAW") + 12
        _draw_frosted_pill(
            painter,
            max(7, box_size - raw_w - 7),
            top_right_y,
            "RAW",
            bg=QColor(15, 20, 29, 215),
            fg=QColor("#FBBF24"),
            border=QColor(251, 191, 36, 95),
        )

    # Bottom: Render every co-occurring species tag as its own distinct pill
    if tag_rows:
        num_rows = len(tag_rows)
        for r_idx, row_items in enumerate(tag_rows):
            rows_below = num_rows - 1 - r_idx
            row_y = box_size - 7 - pill_h - rows_below * (pill_h + 3)
            cur_x = 7
            for disp_name, pw in row_items:
                _draw_frosted_pill(
                    painter,
                    cur_x,
                    row_y,
                    disp_name,
                    bg=QColor(13, 38, 31, 232),
                    fg=QColor("#A7F3D0"),
                    border=QColor(52, 211, 153, 135),
                    dot_color=QColor("#34D399"),
                )
                cur_x += pw + 4

    painter.end()
    return canvas


def render_photo_card_pixmap(
    thumb_source: str | Path | None,
    *,
    box_size: int = 180,
    is_raw: bool = False,
    species_cn: str = "",
    rating: int = 0,
    pick_flag: int = 0,
) -> QPixmap:
    """Render a square thumbnail card from a small cached thumbnail file path."""
    qimg: QImage | None = None
    if thumb_source and Path(thumb_source).exists():
        loaded = QImage(str(thumb_source))
        if not loaded.isNull():
            avail = box_size - 6
            qimg = loaded.scaled(
                avail,
                avail,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
    return render_photo_card_from_qimage(
        qimg,
        box_size=box_size,
        is_raw=is_raw,
        species_cn=species_cn,
        rating=rating,
        pick_flag=pick_flag,
        placeholder_text="无预览",
    )


def _load_cover_pixmap(
    cover_source: str | Path,
    width: int,
    height: int,
    *,
    crop_norm: tuple[float, float, float, float] | None = None,
) -> QPixmap:
    """Load a cover image with EXIF auto-rotation, fast DCT downscaling, optional crop, and RAW preview fallback."""
    src_path = Path(cover_source)
    if not src_path.exists():
        return QPixmap()

    valid_crop: tuple[float, float, float, float] | None = None
    if crop_norm is not None and len(crop_norm) == 4:
        cx, cy, cw, ch = (float(crop_norm[0]), float(crop_norm[1]), float(crop_norm[2]), float(crop_norm[3]))
        if 0.0 <= cx < 1.0 and 0.0 <= cy < 1.0 and cw >= 0.01 and ch >= 0.01:
            cw = min(cw, 1.0 - cx)
            ch = min(ch, 1.0 - cy)
            if not (cx <= 0.002 and cy <= 0.002 and cw >= 0.996 and ch >= 0.996):
                valid_crop = (cx, cy, cw, ch)

    def _apply_crop_qimg(img: QImage) -> QImage:
        if valid_crop is None or img.isNull():
            return img
        cx, cy, cw, ch = valid_crop
        iw, ih = img.width(), img.height()
        px = max(0, min(iw - 1, int(round(cx * iw))))
        py = max(0, min(ih - 1, int(round(cy * ih))))
        pw = max(1, min(iw - px, int(round(cw * iw))))
        ph = max(1, min(ih - py, int(round(ch * ih))))
        return img.copy(px, py, pw, ph)

    reader = QImageReader(str(src_path))
    reader.setAutoTransform(True)
    raw_sz = reader.size()
    if raw_sz.isValid() and raw_sz.width() > 0 and raw_sz.height() > 0:
        if valid_crop is not None:
            _cx, _cy, cw, ch = valid_crop
            target_w = min(raw_sz.width(), max(width * 2, int(round(max(width * 2, 420) / max(cw, 0.05))) + 4))
            target_h = min(raw_sz.height(), max(height * 2, int(round(max(height * 2, 332) / max(ch, 0.05))) + 4))
        else:
            target_w = max(width * 2, 320)
            target_h = max(height * 2, 240)
        if raw_sz.width() > target_w or raw_sz.height() > target_h:
            scaled_sz = raw_sz.scaled(target_w, target_h, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            if scaled_sz.width() > 0 and scaled_sz.height() > 0:
                reader.setScaledSize(scaled_sz)
    qimg = reader.read()
    if not qimg.isNull():
        return QPixmap.fromImage(_apply_crop_qimg(qimg))

    # Fallback for camera RAW files (.ARW / .CR3 / .NEF / .RAF / .DNG / etc.) without cached JPEG thumbs
    try:
        from bird_gallery.image_io import load_preview_image

        max_edge = 1800 if valid_crop is not None else max(width, height) * 2
        pil_img = load_preview_image(src_path, max_edge=max_edge)
        rgb = pil_img.convert("RGB")
        raw_bytes = rgb.tobytes("raw", "RGB")
        fallback_qimg = QImage(
            raw_bytes,
            rgb.width,
            rgb.height,
            rgb.width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        if not fallback_qimg.isNull():
            return QPixmap.fromImage(_apply_crop_qimg(fallback_qimg))
    except Exception:
        pass

    return QPixmap()


def render_species_guide_pixmap(
    cover_source: str | Path | None,
    *,
    width: int = 208,
    height: int = 196,
    is_lit: bool = False,
    photo_count: int = 0,
    species_cn: str = "",
    scientific_name: str = "",
    family_cn: str = "",
    cover_crop: tuple[float, float, float, float] | None = None,
) -> QPixmap:
    """Render Scheme B Museum Specimen Field Guide card (flush 4:3 top photo + separate nameplate).

    Uses 2x internal oversampling (`devicePixelRatio = 2.0`) so text, borders, and bird feathers stay
    razor-sharp on 125%–200% Windows/macOS HiDPI screens while preserving exact logical card geometry.
    """
    _ = family_cn  # Intentionally omitted per clean museum nameplate design
    tok = get_active_theme()
    dpr = 2.0
    canvas = QPixmap(int(round(width * dpr)), int(round(height * dpr)))
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    card_rect = QRectF(0.75, 0.75, float(width) - 1.5, float(height) - 1.5)
    radius = 11.0 if tok.is_nordic else 9.0
    card_clip = QPainterPath()
    card_clip.addRoundedRect(card_rect, radius, radius)

    # 1. Clean single-layer card surface (Scheme B Museum Specimen plate)
    if tok.is_dark:
        if is_lit:
            plate_bg = QColor("#212925" if tok.is_nordic else "#182130")
        else:
            plate_bg = QColor("#1B211E" if tok.is_nordic else "#121824")
        recess_bg = QColor("#26302B" if tok.is_nordic else "#1C2434")
        divider_c = QColor(255, 255, 255, 22)
        border_c = QColor("#36463E" if tok.is_nordic else "#2D3B52") if is_lit else QColor("#2A332E" if tok.is_nordic else "#202A3B")
    else:
        plate_bg = QColor("#FFFFFF") if is_lit else QColor("#F7F4EE" if tok.is_nordic else "#F5F7FA")
        recess_bg = QColor("#ECE7DE" if tok.is_nordic else "#E7ECF2")
        divider_c = QColor("#EBE6DC" if tok.is_nordic else "#E2E8F0")
        border_c = QColor("#D5CEC0" if tok.is_nordic else "#CBD5E1") if is_lit else QColor("#DFD9CD" if tok.is_nordic else "#DCE3EC")

    painter.fillPath(card_clip, plate_bg)

    # Separate top photo stage vs bottom nameplate (when species_cn is provided)
    has_nameplate = bool(species_cn)
    nameplate_h = max(46.0, min(54.0, float(height) * 0.285)) if has_nameplate else 0.0
    photo_h = max(40.0, float(height) - nameplate_h)
    photo_rect = QRectF(0.75, 0.75, float(width) - 1.5, photo_h - 0.75)

    # Top-rounded clip for the photo window (rounded on all 4 corners if cover-only picker card)
    photo_clip = QPainterPath()
    if has_nameplate:
        x, y, w, h = photo_rect.x(), photo_rect.y(), photo_rect.width(), photo_rect.height()
        r = radius
        photo_clip.moveTo(x + r, y)
        photo_clip.lineTo(x + w - r, y)
        photo_clip.quadTo(x + w, y, x + w, y + r)
        photo_clip.lineTo(x + w, y + h)
        photo_clip.lineTo(x, y + h)
        photo_clip.lineTo(x, y + r)
        photo_clip.quadTo(x, y, x + r, y)
        photo_clip.closeSubpath()
    else:
        photo_clip.addRoundedRect(card_rect, radius, radius)

    # 2. Top photo stage (100% unobstructed bird composition!)
    loaded = False
    if is_lit and cover_source:
        req_w = int(round(photo_rect.width() * dpr))
        req_h = int(round(photo_rect.height() * dpr))
        pix = _load_cover_pixmap(cover_source, req_w, req_h, crop_norm=cover_crop)
        if not pix.isNull():
            scaled = pix.scaled(
                req_w,
                req_h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - req_w) // 2)
            sy = max(0, (scaled.height() - req_h) // 2)
            painter.save()
            painter.setClipPath(photo_clip)
            painter.drawPixmap(photo_rect, scaled, QRectF(sx, sy, req_w, req_h))
            painter.restore()
            loaded = True

    if not loaded:
        # Clean inset matte frame for unlit cards (same bottom horizon as lit photos!)
        if has_nameplate:
            inset_r = QRectF(7.0, 7.0, float(width) - 14.0, max(24.0, photo_h - 11.0))
            inset_path = QPainterPath()
            inset_path.addRoundedRect(inset_r, 6.5, 6.5)
            painter.fillPath(inset_path, recess_bg)
            cx = inset_r.center().x()
            cy = inset_r.center().y()
        else:
            painter.fillPath(photo_clip, recess_bg)
            cx = width * 0.5
            cy = height * 0.48

        bird = QPainterPath()
        bird.moveTo(cx - 19, cy + 8)
        bird.quadTo(cx - 5, cy - 19, cx + 19, cy - 8)
        bird.quadTo(cx + 7, cy + 5, cx - 19, cy + 8)
        tail = QPainterPath()
        tail.moveTo(cx - 21, cy + 13)
        tail.quadTo(cx + 3, cy, cx + 23, cy + 5)
        tail.quadTo(cx + 2, cy + 17, cx - 21, cy + 13)

        if is_lit:
            painter.fillPath(bird, QColor(16, 185, 129, 175))
            painter.fillPath(tail, QColor(14, 165, 233, 145))
        else:
            sil_alpha = 68 if tok.is_dark else 46
            painter.fillPath(bird, QColor(115, 128, 122, sil_alpha))
            painter.fillPath(tail, QColor(88, 100, 96, sil_alpha))

    # Crisp 1px horizon divider between top photo & bottom nameplate (lit cards)
    if has_nameplate and loaded:
        painter.save()
        painter.setPen(QPen(divider_c, 1.0))
        painter.drawLine(QPointF(1.0, photo_h), QPointF(float(width) - 1.0, photo_h))
        painter.restore()

    app_inst = QApplication.instance()
    ui_font_family = app_inst.font().family() if app_inst is not None and app_inst.font().family() else "Microsoft YaHei UI"

    # 3. Minimalist top-right count badge (lit cards only — keeps unlit cards ultra-serene!)
    if is_lit:
        badge_font = QFont(ui_font_family)
        badge_font.setPixelSize(11)
        badge_font.setWeight(QFont.Weight.DemiBold)
        badge_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        painter.setFont(badge_font)
        seal_txt = f"{photo_count} 张" if photo_count > 0 else "已点亮"
        fm_p = painter.fontMetrics()
        pill_w = fm_p.horizontalAdvance(seal_txt) + 12
        px = max(8, int(round(width - pill_w - 8)))
        _draw_frosted_pill(
            painter,
            px,
            8,
            seal_txt,
            bg=QColor(14, 24, 20, 188),
            fg=QColor("#F4FAF7"),
            border=QColor(255, 255, 255, 38),
        )

    # 4. Crisp bottom Museum Specimen nameplate (fixed height, razor-aligned baseline!)
    if has_nameplate:
        pad_x = 11
        dot_reserve = 16
        max_w = max(40, width - pad_x * 2 - dot_reserve)
        top_y = photo_h + max(5.0, (nameplate_h - 38.0) * 0.5)

        cn_font = QFont(ui_font_family)
        cn_font.setPixelSize(13)
        cn_font.setWeight(QFont.Weight.Bold)
        cn_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        painter.setFont(cn_font)
        fm_cn = painter.fontMetrics()
        cn_disp = fm_cn.elidedText(species_cn, Qt.TextElideMode.ElideRight, max_w)
        cn_col = QColor(tok.text_primary if is_lit else tok.text_secondary)
        painter.setPen(cn_col)
        painter.drawText(
            QRectF(pad_x, top_y, max_w, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            cn_disp,
        )

        # Right status dot aligned with Chinese name (solid emerald = lit, subtle hollow ring = unlit)
        dot_cx = float(width) - 14.0
        dot_cy = top_y + 10.0
        painter.save()
        if is_lit:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#34D399" if tok.is_dark else "#2B8A6E"))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 3.4, 3.4)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tok.text_muted), 1.1))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 3.0, 3.0)
        painter.restore()

        if scientific_name:
            sci_font = QFont(ui_font_family)
            sci_font.setPixelSize(11)
            sci_font.setItalic(True)
            sci_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
            painter.setFont(sci_font)
            fm_sci = painter.fontMetrics()
            sci_max_w = max(40, width - pad_x * 2)
            sci_disp = fm_sci.elidedText(scientific_name, Qt.TextElideMode.ElideRight, sci_max_w)
            painter.setPen(QColor(tok.text_muted))
            painter.drawText(
                QRectF(pad_x, top_y + 20.5, sci_max_w, 16.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                sci_disp,
            )

    # 5. Single crisp outer hairline border
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(border_c, 1.0))
    painter.drawPath(card_clip)
    painter.restore()

    painter.end()
    return canvas


def _draw_frosted_pill(
    painter: QPainter,
    x: int,
    y: int,
    text: str,
    *,
    bg: QColor,
    fg: QColor,
    border: QColor | None = None,
    dot_color: QColor | None = None,
) -> None:
    painter.save()
    metrics = painter.fontMetrics()
    dot_space = 11 if dot_color is not None else 0
    w = metrics.horizontalAdvance(text) + 12 + dot_space
    h = metrics.height() + 5
    rect = QRectF(float(x), float(y), float(w), float(h))

    path = QPainterPath()
    path.addRoundedRect(rect, h / 2.0, h / 2.0)
    painter.fillPath(path, bg)

    if border is not None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border, 1.0))
        painter.drawPath(path)

    if dot_color is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(QPointF(x + 8.5, y + h / 2.0), 3.0, 3.0)
        text_rect = QRectF(x + dot_space + 3, y, w - dot_space - 6, h)
    else:
        text_rect = rect

    painter.setPen(fg)
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()
