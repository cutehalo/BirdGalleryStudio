"""Unified 1.5px minimalist vector SVG icon system that adapts dynamically to all 4 Song themes."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from bird_gallery.gui.theme import get_active_theme

_ICON_PATHS: dict[str, str] = {
    "import_folder": (
        '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/>'
        '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>'
    ),
    "toolbox": (
        '<rect x="3" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="3" width="7" height="7" rx="1.5"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1.5"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1.5"/>'
    ),
    "undo": (
        '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'
    ),
    "grid": (
        '<rect x="3" y="3" width="7.5" height="7.5" rx="1.5"/>'
        '<rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5"/>'
        '<rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5"/>'
        '<rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5"/>'
    ),
    "loupe": (
        '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/>'
        '<path d="M11 8v6"/><path d="M8 11h6"/>'
    ),
    "book": (
        '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>'
        '<path d="M8 7h8"/><path d="M8 11h6"/>'
    ),
    "theme": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor" opacity="0.22"/>'
        '<path d="M12 3v18"/>'
    ),
    "sidebar_toggle": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/><path d="M15 4v16"/>'
    ),
    "crop_fill": (
        '<rect x="3" y="3" width="18" height="18" rx="2.5"/>'
        '<path d="m4 17 5-5 4 4 3-3 4 4"/>'
        '<circle cx="9" cy="8.5" r="1.4"/>'
    ),
    "crop_fit": (
        '<rect x="3" y="3" width="18" height="18" rx="2.5"/>'
        '<rect x="6.5" y="7.5" width="11" height="9" rx="1"/>'
    ),
    "caption_toggle": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M7 15h10"/><path d="M7 11h6"/>'
    ),
    "map_pin": (
        '<path d="M12 21s-6-5.3-6-10a6 6 0 1 1 12 0c0 4.7-6 10-6 10z"/>'
        '<circle cx="12" cy="11" r="2.2"/>'
    ),
    "checklist": (
        '<rect x="4" y="3" width="16" height="18" rx="2"/>'
        '<path d="M8 9h8"/><path d="M8 13h8"/><path d="M8 17h5"/>'
    ),
    "compare": (
        '<rect x="3" y="4" width="7.5" height="16" rx="1.5"/>'
        '<rect x="13.5" y="4" width="7.5" height="16" rx="1.5"/>'
    ),
    "layers": (
        '<polygon points="12 3 3 8 12 13 21 8 12 3"/>'
        '<polyline points="3 12.5 12 17.5 21 12.5"/>'
        '<polyline points="3 17 12 22 21 17"/>'
    ),
    "burst": (
        '<rect x="7" y="7" width="13" height="13" rx="2"/>'
        '<path d="M5 15H4a1.5 1.5 0 0 1-1.5-1.5V4A1.5 1.5 0 0 1 4 2.5h9.5A1.5 1.5 0 0 1 15 4v1"/>'
    ),
    "refresh": (
        '<path d="M21 12a9 9 0 1 1-2.64-6.36"/>'
        '<polyline points="21 3 21 9 15 9"/>'
    ),
    "tag": (
        '<path d="M20.59 13.41 13.42 20.58a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/>'
        '<circle cx="7.5" cy="7.5" r="1.3"/>'
    ),
    "palette": (
        '<circle cx="12" cy="12" r="9"/>'
        '<circle cx="8.5" cy="10" r="1"/><circle cx="12" cy="7.8" r="1"/>'
        '<circle cx="15.5" cy="10" r="1"/><circle cx="15" cy="14.5" r="1"/>'
    ),
    "footprint": (
        '<polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"/>'
        '<path d="M9 3v15"/><path d="M15 6v15"/>'
    ),
    "frame": (
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<rect x="6.5" y="6.5" width="11" height="8" rx="1"/>'
        '<path d="M7 18h10"/>'
    ),
    "archive": (
        '<rect x="3" y="4" width="18" height="4" rx="1"/>'
        '<path d="M5 8v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8"/>'
        '<path d="M10 12h4"/>'
    ),
    "export": (
        '<path d="M12 3v12"/>'
        '<path d="m7 8 5-5 5 5"/>'
        '<path d="M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>'
    ),
    "guide": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M12 16v-4"/><circle cx="12" cy="8.5" r="0.7" fill="currentColor"/>'
    ),
    "folder": (
        '<path d="M3 6.5A2 2 0 0 1 5 4.5h4.2l2 2.2H19a2 2 0 0 1 2 2v8.8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    ),
    "folder_open": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1H5.5a2 2 0 0 0-1.9 1.4L2.5 16V7z"/>'
        '<path d="M3.6 19.5h15.2a2 2 0 0 0 1.94-1.52l1.2-5A1.5 1.5 0 0 0 20.48 11H5.5a2 2 0 0 0-1.94 1.52l-1.1 4.6A1.8 1.8 0 0 0 3.6 19.5z"/>'
    ),
    "drive": (
        '<rect x="3" y="5" width="18" height="14" rx="2.5"/>'
        '<path d="M3 14h18"/>'
        '<circle cx="17" cy="16.5" r="0.8" fill="currentColor"/>'
        '<circle cx="13.5" cy="16.5" r="0.8" fill="currentColor"/>'
    ),
    "desktop": (
        '<rect x="3" y="4" width="18" height="12" rx="2"/>'
        '<path d="M8 20h8"/><path d="M12 16v4"/>'
    ),
    "pictures": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<circle cx="8.5" cy="9" r="1.5"/>'
        '<path d="m21 15-4.5-4.5-5 5-2.5-2.5L3 19"/>'
    ),
    "download": (
        '<path d="M12 3v12"/>'
        '<path d="m7 10 5 5 5-5"/>'
        '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>'
    ),
    "album": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="m7 15 3.5-3.5 2.5 2.5 3-3L19 14"/>'
        '<circle cx="8.5" cy="8.5" r="1.2"/>'
    ),
    "calendar": (
        '<rect x="3" y="5" width="18" height="16" rx="2"/>'
        '<path d="M3 10h18"/><path d="M8 3v4"/><path d="M16 3v4"/>'
    ),
    "sparkles": (
        '<path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>'
    ),
    "bird": (
        '<path d="M16 7h.01"/><path d="M3.4 18H12a8 8 0 0 0 8-8V7a4 4 0 0 0-7.28-2.3L2 20"/>'
        '<path d="m20 7 2 .5-2 .5"/><path d="M10 18v3"/><path d="M14 17.75V21"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/>'
    ),
    "chevron_down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron_right": '<polyline points="9 6 15 12 9 18"/>',
    "check": '<polyline points="5 12.5 9.5 17 19 7.5"/>',
    "close": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "trash": (
        '<polyline points="3 6 5 6 21 6"/>'
        '<path d="M8 6V4a1.5 1.5 0 0 1 1.5-1.5h5A1.5 1.5 0 0 1 16 4v2"/>'
        '<path d="M19 6v13a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>'
    ),
    "sliders": (
        '<path d="M4 7h16"/><path d="M4 17h16"/>'
        '<circle cx="9" cy="7" r="2" fill="currentColor"/>'
        '<circle cx="15" cy="17" r="2" fill="currentColor"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
        'a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09'
        'A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06'
        'a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09'
        'A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06'
        'a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09'
        'a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06'
        'a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09'
        'a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "back": '<path d="M19 12H5"/><polyline points="11 6 5 12 11 18"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "star": (
        '<polygon points="12 3 14.9 8.8 21.2 9.7 16.6 14.2 17.7 20.5 12 17.5 6.3 20.5 7.4 14.2 2.8 9.7 9.1 8.8 12 3"/>'
    ),
    "focus": (
        '<circle cx="12" cy="12" r="7"/>'
        '<circle cx="12" cy="12" r="2.2"/>'
        '<path d="M12 2v3"/><path d="M12 19v3"/>'
        '<path d="M2 12h3"/><path d="M19 12h3"/>'
    ),
    "command": (
        '<path d="M18 3a3 3 0 0 0-3 3v12a3 3 0 0 0 3 3 3 3 0 0 0 3-3 3 3 0 0 0-3-3H6a3 3 0 0 0-3 3 3 3 0 0 0 3 3 3 3 0 0 0 3-3V6a3 3 0 0 0-3-3 3 3 0 0 0-3 3 3 3 0 0 0 3 3h12a3 3 0 0 0 3-3 3 3 0 0 0-3-3z"/>'
    ),
    "shield": (
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<path d="m9 12 2 2 4-4"/>'
    ),
    "external_edit": (
        '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>'
        '<path d="M18.375 2.625a2.121 2.121 0 1 1 3 3L12 15l-4 1 1-4Z"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2.5"/><path d="M12 19.5V22"/>'
        '<path d="m4.93 4.93 1.77 1.77"/><path d="m17.3 17.3 1.77 1.77"/>'
        '<path d="M2 12h2.5"/><path d="M19.5 12H22"/>'
        '<path d="m4.93 19.07 1.77-1.77"/><path d="m17.3 6.7 1.77-1.77"/>'
    ),
}

_ICON_CACHE: dict[tuple[str, str, int, float], QIcon] = {}


def clear_icon_cache() -> None:
    _ICON_CACHE.clear()


def render_svg_pixmap(
    name: str,
    *,
    color: str | None = None,
    size: int = 16,
    stroke_width: float = 1.65,
) -> QPixmap:
    """Render a crisp 2x HiDPI linear SVG icon colored for the active Song theme."""
    body = _ICON_PATHS.get(name, _ICON_PATHS["sparkles"])
    col = color or get_active_theme().text_primary
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{col}" stroke-width="{stroke_width}" '
        f'stroke-linecap="round" stroke-linejoin="round" color="{col}">'
        f"{body}</svg>"
    )
    dpr = 2
    phys = max(16, int(size * dpr))
    pix = QPixmap(phys, phys)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0.0, 0.0, float(phys), float(phys)))
    painter.end()
    pix.setDevicePixelRatio(float(dpr))
    return pix


def get_svg_icon(
    name: str,
    *,
    color: str | None = None,
    size: int = 16,
    stroke_width: float = 1.65,
) -> QIcon:
    """Return a cached HiDPI QIcon for the named linear vector icon."""
    col = color or get_active_theme().text_primary
    key = (name, col, int(size), round(stroke_width, 2))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    icon = QIcon(render_svg_pixmap(name, color=col, size=size, stroke_width=stroke_width))
    _ICON_CACHE[key] = icon
    return icon
