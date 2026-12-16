"""Customizable UI widget style profile (Classic vs Softo Floating-Pill) & JSON persistence.

Keeps BirdGalleryStudio's exact existing layout and 4 curated palettes (青瓷 / 宣纸 / 松烟 / 玄墨),
while allowing independent control-level styling (radii, floating pill selection, button pills,
border softness, density, typography, and table padding) to be tuned in UI Studio and applied
directly to the main app via `ui_style_override.json`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from bird_gallery.paths import resolve_app_data_dir

UI_STYLE_OVERRIDE_FILENAME = "ui_style_override.json"


@dataclass(frozen=True, slots=True)
class UIStyleProfile:
    """Widget-level visual craft profile overlaid onto any of the 4 base palettes."""

    preset_id: str = "classic"  # "classic" | "softo" | "liquid_glass" | "custom"
    display_name: str = "原版经典控件"

    # Per-widget radii (px)
    radius_card: int = 12
    radius_btn: int = 8
    radius_pill_btn: int = 10
    radius_input: int = 8
    radius_search: int = 10
    radius_capsule: int = 10
    radius_segment: int = 7
    radius_item: int = 8
    radius_grid_card: int = 10
    radius_popup: int = 10

    # Tactile craft options
    card_border_px: int = 1
    border_softness: str = "crisp"  # "crisp" | "soft" | "borderless"
    surface_material: str = "solid"  # "solid" | "liquid_glass"
    nav_active_style: str = "tonal"  # "tonal" | "floating_pill"
    segment_active_style: str = "standard"  # "standard" | "floating_pill"
    cta_style: str = "primary"  # "primary" | "softo_ink"
    control_density: str = "balanced"  # "compact" | "balanced" | "airy"
    font_size_base: int = 13  # 12..15
    table_row_padding: int = 6  # 4..12

    # Optional primary accent override ("" = keep base theme's exact primary color)
    accent_override: str = ""

    @property
    def is_classic_default(self) -> bool:
        return self.preset_id == "classic" and self.surface_material == "solid"

    @property
    def is_liquid_glass(self) -> bool:
        return self.surface_material == "liquid_glass" or self.preset_id == "liquid_glass"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["schema"] = "bird_gallery_ui_style_v1"
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "UIStyleProfile":
        raw_preset = str(raw.get("preset_id") or "").strip().lower()
        if raw_preset == "liquid_glass":
            base = LIQUID_GLASS_STYLE_PROFILE
        elif raw_preset == "softo":
            base = SOFTO_STYLE_PROFILE
        else:
            base = CLASSIC_STYLE_PROFILE

        def _clamp_int(key: str, lo: int, hi: int, default: int) -> int:
            try:
                return max(lo, min(hi, int(raw.get(key, default))))
            except (TypeError, ValueError):
                return default

        def _enum(key: str, allowed: tuple[str, ...], default: str) -> str:
            val = str(raw.get(key, default) or default).strip().lower()
            return val if val in allowed else default

        accent = str(raw.get("accent_override") or "").strip()
        if accent and (not accent.startswith("#") or len(accent) not in (4, 7)):
            accent = ""

        preset_id = _enum("preset_id", ("classic", "softo", "liquid_glass", "custom"), base.preset_id)
        default_name = {
            "classic": "原版经典控件",
            "softo": "Softo 柔浮岛控件",
            "liquid_glass": "琉璃 · 液态玻璃",
            "custom": "自定义控件方案",
        }[preset_id]
        display_name = str(raw.get("display_name") or default_name).strip() or default_name
        surface_mat = _enum("surface_material", ("solid", "liquid_glass"), base.surface_material)
        if preset_id == "liquid_glass":
            surface_mat = "liquid_glass"

        return cls(
            preset_id=preset_id,
            display_name=display_name,
            radius_card=_clamp_int("radius_card", 4, 24, base.radius_card),
            radius_btn=_clamp_int("radius_btn", 2, 20, base.radius_btn),
            radius_pill_btn=_clamp_int("radius_pill_btn", 4, 22, base.radius_pill_btn),
            radius_input=_clamp_int("radius_input", 2, 20, base.radius_input),
            radius_search=_clamp_int("radius_search", 4, 22, base.radius_search),
            radius_capsule=_clamp_int("radius_capsule", 4, 22, base.radius_capsule),
            radius_segment=_clamp_int("radius_segment", 2, 20, base.radius_segment),
            radius_item=_clamp_int("radius_item", 2, 18, base.radius_item),
            radius_grid_card=_clamp_int("radius_grid_card", 0, 22, base.radius_grid_card),
            radius_popup=_clamp_int("radius_popup", 4, 22, base.radius_popup),
            card_border_px=_clamp_int("card_border_px", 0, 2, base.card_border_px),
            border_softness=_enum("border_softness", ("crisp", "soft", "borderless"), base.border_softness),
            surface_material=surface_mat,
            nav_active_style=_enum("nav_active_style", ("tonal", "floating_pill"), base.nav_active_style),
            segment_active_style=_enum("segment_active_style", ("standard", "floating_pill"), base.segment_active_style),
            cta_style=_enum("cta_style", ("primary", "softo_ink"), base.cta_style),
            control_density=_enum("control_density", ("compact", "balanced", "airy"), base.control_density),
            font_size_base=_clamp_int("font_size_base", 11, 16, base.font_size_base),
            table_row_padding=_clamp_int("table_row_padding", 3, 14, base.table_row_padding),
            accent_override=accent,
        )


# 100% original classic profile (matches existing theme.py defaults when no override exists)
CLASSIC_STYLE_PROFILE = UIStyleProfile(
    preset_id="classic",
    display_name="原版经典控件",
    radius_card=12,
    radius_btn=8,
    radius_pill_btn=10,
    radius_input=8,
    radius_search=10,
    radius_capsule=10,
    radius_segment=7,
    radius_item=8,
    radius_grid_card=10,
    radius_popup=10,
    card_border_px=1,
    border_softness="crisp",
    nav_active_style="tonal",
    segment_active_style="standard",
    cta_style="primary",
    control_density="balanced",
    font_size_base=13,
    table_row_padding=6,
    accent_override="",
)

# Softo-inspired tactile rounded-pill & soft-floating card profile (layout unchanged, original 4 palettes preserved!)
SOFTO_STYLE_PROFILE = UIStyleProfile(
    preset_id="softo",
    display_name="Softo 柔浮岛控件",
    radius_card=18,
    radius_btn=14,
    radius_pill_btn=16,
    radius_input=14,
    radius_search=16,
    radius_capsule=16,
    radius_segment=13,
    radius_item=13,
    radius_grid_card=14,
    radius_popup=14,
    card_border_px=1,
    border_softness="soft",
    surface_material="solid",
    nav_active_style="floating_pill",
    segment_active_style="floating_pill",
    cta_style="primary",
    control_density="airy",
    font_size_base=13,
    table_row_padding=8,
    accent_override="",
)

# In-App Liquid Glass ("琉璃 · 液态玻璃") — pure cross-platform (Windows & macOS) frosted glass,
# directional specular rim highlights, and subtle internal content blur while keeping photo stages 100% color-accurate!
LIQUID_GLASS_STYLE_PROFILE = UIStyleProfile(
    preset_id="liquid_glass",
    display_name="琉璃 · 液态玻璃",
    radius_card=18,
    radius_btn=13,
    radius_pill_btn=15,
    radius_input=13,
    radius_search=15,
    radius_capsule=17,
    radius_segment=12,
    radius_item=12,
    radius_grid_card=13,
    radius_popup=15,
    card_border_px=1,
    border_softness="soft",
    surface_material="liquid_glass",
    nav_active_style="floating_pill",
    segment_active_style="floating_pill",
    cta_style="primary",
    control_density="balanced",
    font_size_base=13,
    table_row_padding=7,
    accent_override="",
)

UI_STYLE_PRESETS: dict[str, UIStyleProfile] = {
    "liquid_glass": LIQUID_GLASS_STYLE_PROFILE,
    "softo": SOFTO_STYLE_PROFILE,
    "classic": CLASSIC_STYLE_PROFILE,
}


def resolve_ui_style_override_path(data_dir: str | Path | None = None) -> Path:
    base = Path(data_dir).resolve() if data_dir is not None else resolve_app_data_dir()
    return base / UI_STYLE_OVERRIDE_FILENAME


def load_ui_style_profile(path: str | Path | None = None, *, data_dir: str | Path | None = None) -> UIStyleProfile:
    from bird_gallery.gui.liquid_glass import is_liquid_glass_supported

    target = Path(path) if path is not None else resolve_ui_style_override_path(data_dir)
    if not target.exists():
        return CLASSIC_STYLE_PROFILE
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            prof = UIStyleProfile.from_dict(raw)
            if prof.is_liquid_glass and not is_liquid_glass_supported():
                # Liquid Glass is macOS-exclusive; fall back cleanly to Softo on Windows/Linux
                return SOFTO_STYLE_PROFILE
            return prof
    except (OSError, ValueError, TypeError):
        pass
    return CLASSIC_STYLE_PROFILE


def save_ui_style_profile(
    profile: UIStyleProfile,
    path: str | Path | None = None,
    *,
    data_dir: str | Path | None = None,
) -> Path:
    target = Path(path) if path is not None else resolve_ui_style_override_path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(profile.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def reset_ui_style_profile(path: str | Path | None = None, *, data_dir: str | Path | None = None) -> bool:
    target = Path(path) if path is not None else resolve_ui_style_override_path(data_dir)
    if target.exists():
        try:
            target.unlink()
            return True
        except OSError:
            return False
    return False
