"""Registry of all 50 High-FPS Motion Studio effects for BirdGalleryStudio."""

from __future__ import annotations

from scripts.motion_studio import (
    cat_cards_panels,
    cat_controls_micro,
    cat_guide_data,
    cat_loupe_view,
    cat_nav_tabs,
    cat_overlays_toasts,
    cat_photo_grid,
)
from scripts.motion_studio.core import EffectSpec

ALL_EFFECTS: list[EffectSpec] = [
    *cat_photo_grid.get_specs(),
    *cat_loupe_view.get_specs(),
    *cat_nav_tabs.get_specs(),
    *cat_cards_panels.get_specs(),
    *cat_controls_micro.get_specs(),
    *cat_overlays_toasts.get_specs(),
    *cat_guide_data.get_specs(),
]

CATEGORIES: list[str] = [
    "全部 (50)",
    "★ 已收藏",
    "照片墙与网格",
    "暗房与大图检视",
    "导航、标签与列表",
    "卡片、面板与抽屉",
    "控件与微交互反馈",
    "浮层、通知与进度",
    "鸟种图鉴与数据",
]
