"""macOS-Exclusive Native Liquid Glass ("琉璃 · 液态玻璃") Bridge & Optical Chrome Primitives.

Architecture (macOS-only — completely disabled & zero-overhead on Windows/Linux):
1. Native AppKit Compositor Layer (via zero-dependency ARM64-safe ctypes ObjC bridge):
   - macOS 26 (Tahoe)+: dynamically instantiates `NSGlassEffectView` (system Liquid Glass) behind the
     transparent Qt backing view (`QNSView`), synced to Song-dynasty dark/light `NSAppearance` & subtle tint.
   - macOS 13–15 (Ventura / Sonoma / Sequoia): gracefully falls back to `NSVisualEffectView`
     (`NSVisualEffectMaterialSidebar`, `BehindWindow`, `Active`) for authentic translucent vibrant glass.
   - Offscreen / headless CI (`QT_QPA_PLATFORM=offscreen`) & non-macOS: cleanly no-ops with zero side effects.
2. Selective Translucency for Photography Color Accuracy:
   - Top header, floating mode capsule, left sidebar, right inspector shell & cards let real desktop
     vibrancy/glass shine through with curved specular caustic highlights & directional optical rims.
   - Center photo grid, Loupe single-photo canvas, filmstrip & field guide stage stay 100% solid opaque
     so bird plumage colors & exposure are never polluted by desktop wallpaper.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QFrame, QWidget


def is_liquid_glass_supported() -> bool:
    """Liquid Glass is a macOS-exclusive feature; Windows keeps Classic & Softo crisp and native."""
    return sys.platform == "darwin"


def is_liquid_glass_active(profile: Any | None = None) -> bool:
    """Return True ONLY on macOS when the active (or supplied) UIStyleProfile enables Liquid Glass."""
    if not is_liquid_glass_supported():
        return False
    if profile is None:
        from bird_gallery.gui.theme import get_active_ui_style

        profile = get_active_ui_style()
    return bool(getattr(profile, "is_liquid_glass", False))


# ==============================================================================
# 1. Zero-Dependency ARM64-Safe ctypes Objective-C / AppKit Bridge (macOS only)
# ==============================================================================

class _NSPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _NSSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _NSRect(ctypes.Structure):
    _fields_ = [("origin", _NSPoint), ("size", _NSSize)]


_OBJC_BRIDGE: "_MacOSObjCBridge | None" = None


class _MacOSObjCBridge:
    """Typed objc_msgSend wrappers safe for Apple Silicon (arm64) & Intel (x86_64) ABIs."""

    # AppKit enum constants
    NSWindowBelow = -1
    NSViewWidthSizable = 2
    NSViewHeightSizable = 16
    NSVisualEffectMaterialSidebar = 7
    NSVisualEffectBlendingModeBehindWindow = 0
    NSVisualEffectStateActive = 1

    def __init__(self) -> None:
        # Ensure AppKit symbols (NSGlassEffectView, NSVisualEffectView, NSColor, NSAppearance) are loaded
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        self.lib = ctypes.CDLL("/usr/lib/libobjc.A.dylib")

        self.lib.objc_getClass.argtypes = [ctypes.c_char_p]
        self.lib.objc_getClass.restype = ctypes.c_void_p

        self.lib.sel_registerName.argtypes = [ctypes.c_char_p]
        self.lib.sel_registerName.restype = ctypes.c_void_p

        msg_addr = ctypes.cast(self.lib.objc_msgSend, ctypes.c_void_p).value
        if not msg_addr:
            raise RuntimeError("objc_msgSend symbol not found")

        # Explicit per-signature CFUNCTYPEs so arm64 routes integer/pointer vs float/HFA args into x0-x7 / d0-d3
        self.send_ptr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
        self.send_ptr_ptr = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(msg_addr)
        self.send_ptr_cstr = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p
        )(msg_addr)
        self.send_ptr_rect = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, _NSRect
        )(msg_addr)
        self.send_ptr_4double = ctypes.CFUNCTYPE(
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_double,
        )(msg_addr)
        self.send_void = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
        self.send_void_bool = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool
        )(msg_addr)
        self.send_void_ptr = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(msg_addr)
        self.send_void_long = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long
        )(msg_addr)
        self.send_void_double = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double
        )(msg_addr)
        self.send_void_rect = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, _NSRect
        )(msg_addr)
        self.send_void_ptr_long_ptr = ctypes.CFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.c_void_p,
        )(msg_addr)
        self.send_bool_ptr = ctypes.CFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(msg_addr)

        self._sels: dict[bytes, ctypes.c_void_p] = {}

    def sel(self, name: bytes) -> ctypes.c_void_p:
        s = self._sels.get(name)
        if s is None:
            s = self.lib.sel_registerName(name)
            self._sels[name] = s
        return s

    def cls(self, name: bytes) -> ctypes.c_void_p:
        return self.lib.objc_getClass(name)

    def responds(self, obj: ctypes.c_void_p, sel_name: bytes) -> bool:
        if not obj:
            return False
        return bool(self.send_bool_ptr(obj, self.sel(b"respondsToSelector:"), self.sel(sel_name)))

    def nsstring(self, text: str) -> ctypes.c_void_p:
        ns_cls = self.cls(b"NSString")
        return self.send_ptr_cstr(ns_cls, self.sel(b"stringWithUTF8String:"), text.encode("utf-8"))

    def nscolor_srgb(self, hex_color: str, alpha: float) -> ctypes.c_void_p:
        c = QColor(hex_color)
        cls_color = self.cls(b"NSColor")
        return self.send_ptr_4double(
            cls_color,
            self.sel(b"colorWithSRGBRed:green:blue:alpha:"),
            c.red() / 255.0,
            c.green() / 255.0,
            c.blue() / 255.0,
            max(0.0, min(1.0, float(alpha))),
        )


def _get_objc_bridge() -> _MacOSObjCBridge | None:
    global _OBJC_BRIDGE
    if not is_liquid_glass_supported():
        return None
    if _OBJC_BRIDGE is None:
        try:
            _OBJC_BRIDGE = _MacOSObjCBridge()
        except Exception:
            return None
    return _OBJC_BRIDGE


def macos_native_glass_available() -> bool:
    """Return True when running inside a real Cocoa GUI session on macOS (not offscreen CI)."""
    if not is_liquid_glass_supported():
        return False
    app = QApplication.instance()
    if app is None:
        return False
    return (app.platformName() or "").lower() == "cocoa"


def sync_macos_window_glass(
    widget: QWidget,
    *,
    enabled: bool,
    is_dark: bool,
    tint_hex: str,
) -> str:
    """Attach, update, or cleanly remove native macOS Liquid Glass / Vibrancy on a top-level QWidget.

    Returns a diagnostic mode string:
      - ``"ns_glass_effect"``: macOS 26 Tahoe native NSGlassEffectView attached
      - ``"ns_visual_effect"``: macOS 13-15 native NSVisualEffectView attached
      - ``"disabled"``: native glass removed & window restored opaque
      - ``"unsupported"``: non-macOS or headless/offscreen Qt platform
      - ``"error"``: defensive catch — app continues cleanly without crashing
    """
    if not macos_native_glass_available():
        return "unsupported"

    bridge = _get_objc_bridge()
    if bridge is None:
        return "unsupported"

    try:
        raw_id = int(widget.winId())
        if not raw_id:
            return "unsupported"
        handle = ctypes.c_void_p(raw_id)

        # Qt6 Cocoa QPA winId() returns QNSView*; resolve its enclosing NSWindow*
        if bridge.responds(handle, b"contentView"):
            ns_window = handle
            qt_view = bridge.send_ptr(ns_window, bridge.sel(b"contentView"))
        elif bridge.responds(handle, b"window"):
            qt_view = handle
            ns_window = bridge.send_ptr(qt_view, bridge.sel(b"window"))
        else:
            return "unsupported"

        if not ns_window or not qt_view:
            return "unsupported"

        content_view = bridge.send_ptr(ns_window, bridge.sel(b"contentView"))
        if not content_view:
            return "unsupported"

        prev_state: dict[str, Any] | None = getattr(widget, "_macos_glass_state", None)

        # ---- Disable / restore crisp opaque macOS window ----
        if not enabled:
            if prev_state and prev_state.get("view_ptr"):
                old_v = ctypes.c_void_p(prev_state["view_ptr"])
                bridge.send_void(old_v, bridge.sel(b"removeFromSuperview"))
                bridge.send_void(old_v, bridge.sel(b"release"))
                setattr(widget, "_macos_glass_state", None)

            ns_color_cls = bridge.cls(b"NSColor")
            win_bg = bridge.send_ptr(ns_color_cls, bridge.sel(b"windowBackgroundColor"))
            bridge.send_void_bool(ns_window, bridge.sel(b"setOpaque:"), True)
            if win_bg:
                bridge.send_void_ptr(ns_window, bridge.sel(b"setBackgroundColor:"), win_bg)
            if bridge.responds(ns_window, b"setTitlebarAppearsTransparent:"):
                bridge.send_void_bool(ns_window, bridge.sel(b"setTitlebarAppearsTransparent:"), False)
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
            widget.update()
            return "disabled"

        # ---- Enable native macOS Liquid Glass / Vibrancy ----
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        ns_color_cls = bridge.cls(b"NSColor")
        clear_color = bridge.send_ptr(ns_color_cls, bridge.sel(b"clearColor"))
        bridge.send_void_bool(ns_window, bridge.sel(b"setOpaque:"), False)
        if clear_color:
            bridge.send_void_ptr(ns_window, bridge.sel(b"setBackgroundColor:"), clear_color)
        if bridge.responds(ns_window, b"setTitlebarAppearsTransparent:"):
            bridge.send_void_bool(ns_window, bridge.sel(b"setTitlebarAppearsTransparent:"), True)

        # Sync macOS NSAppearance so native glass blur & traffic-light contrast match dark/light Song theme
        ns_app_cls = bridge.cls(b"NSAppearance")
        if ns_app_cls:
            app_name = "NSAppearanceNameDarkAqua" if is_dark else "NSAppearanceNameAqua"
            appearance = bridge.send_ptr_ptr(
                ns_app_cls, bridge.sel(b"appearanceNamed:"), bridge.nsstring(app_name)
            )
            if appearance and bridge.responds(ns_window, b"setAppearance:"):
                bridge.send_void_ptr(ns_window, bridge.sel(b"setAppearance:"), appearance)

        # Determine host superview so the glass view sits strictly BEHIND Qt's QNSView backing layer
        if int(content_view) == int(qt_view):
            superview = bridge.send_ptr(content_view, bridge.sel(b"superview"))
            host_view = superview if superview else content_view
            rel_view = content_view if superview else None
            fg = widget.frameGeometry()
            w_pt = max(100.0, float(fg.width() if fg.width() > 0 else widget.width()))
            h_pt = max(100.0, float(fg.height() if fg.height() > 0 else widget.height()))
        else:
            host_view = content_view
            rel_view = qt_view
            w_pt = max(100.0, float(widget.width()))
            h_pt = max(100.0, float(widget.height()))

        frame = _NSRect(_NSPoint(0.0, 0.0), _NSSize(w_pt, h_pt))

        glass_view: ctypes.c_void_p | None = None
        mode_name = "ns_visual_effect"
        if prev_state and prev_state.get("view_ptr"):
            glass_view = ctypes.c_void_p(prev_state["view_ptr"])
            mode_name = str(prev_state.get("mode") or "ns_visual_effect")
            bridge.send_void_rect(glass_view, bridge.sel(b"setFrame:"), frame)
        else:
            glass_cls = bridge.cls(b"NSGlassEffectView")
            if glass_cls:
                alloc_v = bridge.send_ptr(glass_cls, bridge.sel(b"alloc"))
                glass_view = bridge.send_ptr_rect(alloc_v, bridge.sel(b"initWithFrame:"), frame)
                mode_name = "ns_glass_effect"
            else:
                ve_cls = bridge.cls(b"NSVisualEffectView")
                if not ve_cls:
                    return "unsupported"
                alloc_v = bridge.send_ptr(ve_cls, bridge.sel(b"alloc"))
                glass_view = bridge.send_ptr_rect(alloc_v, bridge.sel(b"initWithFrame:"), frame)
                mode_name = "ns_visual_effect"

            if not glass_view:
                return "error"

            bridge.send_void_long(
                glass_view,
                bridge.sel(b"setAutoresizingMask:"),
                bridge.NSViewWidthSizable | bridge.NSViewHeightSizable,
            )
            bridge.send_void_ptr_long_ptr(
                host_view,
                bridge.sel(b"addSubview:positioned:relativeTo:"),
                glass_view,
                bridge.NSWindowBelow,
                rel_view,
            )
            setattr(
                widget,
                "_macos_glass_state",
                {"view_ptr": int(glass_view), "mode": mode_name},
            )

        # Configure dynamic material & Song-palette tint on every theme refresh
        if mode_name == "ns_glass_effect":
            if bridge.responds(glass_view, b"setCornerRadius:"):
                bridge.send_void_double(glass_view, bridge.sel(b"setCornerRadius:"), 0.0)
            if bridge.responds(glass_view, b"setStyle:"):
                bridge.send_void_long(glass_view, bridge.sel(b"setStyle:"), 0)
            if bridge.responds(glass_view, b"setTintColor:"):
                tint_c = bridge.nscolor_srgb(tint_hex, 0.14 if is_dark else 0.12)
                if tint_c:
                    bridge.send_void_ptr(glass_view, bridge.sel(b"setTintColor:"), tint_c)
        else:
            if bridge.responds(glass_view, b"setMaterial:"):
                bridge.send_void_long(
                    glass_view,
                    bridge.sel(b"setMaterial:"),
                    bridge.NSVisualEffectMaterialSidebar,
                )
            if bridge.responds(glass_view, b"setBlendingMode:"):
                bridge.send_void_long(
                    glass_view,
                    bridge.sel(b"setBlendingMode:"),
                    bridge.NSVisualEffectBlendingModeBehindWindow,
                )
            if bridge.responds(glass_view, b"setState:"):
                bridge.send_void_long(
                    glass_view,
                    bridge.sel(b"setState:"),
                    bridge.NSVisualEffectStateActive,
                )

        widget.update()
        return mode_name
    except Exception:
        return "error"


# ==============================================================================
# 2. Optical Glass Chrome Painter (macOS translucent chrome + frosted bleed)
# ==============================================================================

def _mix_qcolor(c1: QColor, c2: QColor, t: float) -> QColor:
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * k)),
    )


def fast_frost_pixmap(src: QPixmap, *, downscale: int = 8) -> QPixmap:
    """Produce a smooth frosted-glass blur in <0.5ms via multi-step smooth mipmap downscale/upscale."""
    if src.isNull() or src.width() <= 2 or src.height() <= 2:
        return src
    factor = max(4, int(downscale))
    mid_w = max(8, src.width() // factor)
    mid_h = max(4, src.height() // factor)
    tiny = src.scaled(
        mid_w,
        mid_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    tiny2 = tiny.scaled(
        max(6, mid_w // 2),
        max(3, mid_h // 2),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return tiny2.scaled(
        src.width(),
        src.height(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def paint_liquid_glass_surface(
    painter: QPainter,
    rect: QRectF,
    *,
    radius: float,
    is_dark: bool,
    base_hex: str,
    accent_hex: str,
    border_hex: str,
    variant: str = "bar",  # "bar" | "capsule" | "card" | "toast"
    frosted_backdrop: QPixmap | None = None,
    hover_pos: QPointF | None = None,
) -> None:
    """Paint a translucent macOS Liquid Glass chrome surface letting native desktop blur shine through."""
    if rect.width() <= 1.0 or rect.height() <= 1.0:
        return

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    clamped_r = min(float(radius), rect.height() / 2.0, rect.width() / 2.0)
    clip_path = QPainterPath()
    if clamped_r > 0.5:
        clip_path.addRoundedRect(rect, clamped_r, clamped_r)
    else:
        clip_path.addRect(rect)

    painter.setClipPath(clip_path)

    base_c = QColor(base_hex)
    acc_c = QColor(accent_hex)
    bd_c = QColor(border_hex)

    # 1. Optional live frosted photo color-bleed sampled from adjacent scrolling viewport
    has_bleed = frosted_backdrop is not None and not frosted_backdrop.isNull()
    if has_bleed and frosted_backdrop is not None:
        painter.save()
        painter.setOpacity(0.50 if is_dark else 0.42)
        painter.drawPixmap(rect.toRect(), frosted_backdrop)
        painter.restore()

    # 2. Translucent luminous glass body gradient so native macOS NSGlassEffectView/NSVisualEffectView glows through
    body_grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
    if is_dark:
        top_tint = _mix_qcolor(base_c, QColor("#FFFFFF"), 0.14 if variant in ("capsule", "toast") else 0.08)
        mid_tint = _mix_qcolor(base_c, acc_c, 0.10 if variant == "bar" else 0.07)
        bot_tint = _mix_qcolor(base_c, QColor("#000000"), 0.12)
        alpha_top = 138 if variant == "bar" else (188 if variant == "toast" else 156)
        alpha_mid = 124 if variant == "bar" else (178 if variant == "toast" else 142)
        alpha_bot = 144 if variant == "bar" else (194 if variant == "toast" else 160)
    else:
        top_tint = _mix_qcolor(base_c, QColor("#FFFFFF"), 0.80 if variant in ("capsule", "toast") else 0.68)
        mid_tint = _mix_qcolor(base_c, acc_c, 0.05)
        bot_tint = _mix_qcolor(base_c, acc_c, 0.09 if variant == "bar" else 0.06)
        alpha_top = 136 if variant == "bar" else (210 if variant == "toast" else 168)
        alpha_mid = 118 if variant == "bar" else (196 if variant == "toast" else 152)
        alpha_bot = 134 if variant == "bar" else (208 if variant == "toast" else 164)

    top_tint.setAlpha(alpha_top)
    mid_tint.setAlpha(alpha_mid)
    bot_tint.setAlpha(alpha_bot)
    body_grad.setColorAt(0.0, top_tint)
    body_grad.setColorAt(0.48, mid_tint)
    body_grad.setColorAt(1.0, bot_tint)
    painter.fillPath(clip_path, body_grad)

    # 3. Curved upper specular caustic sheen
    sheen_h = max(6.0, min(rect.height() * 0.50, 22.0))
    sheen_rect = QRectF(rect.left(), rect.top(), rect.width(), sheen_h)
    sheen_grad = QLinearGradient(sheen_rect.left(), sheen_rect.top(), sheen_rect.left(), sheen_rect.bottom())
    if is_dark:
        sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 48 if variant in ("capsule", "toast") else 30))
        sheen_grad.setColorAt(0.55, QColor(255, 255, 255, 14))
        sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    else:
        sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 175 if variant in ("capsule", "toast") else 142))
        sheen_grad.setColorAt(0.60, QColor(255, 255, 255, 48))
        sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(sheen_rect, sheen_grad)

    # 4. Cursor-follow liquid refraction glow on hover (for capsules / floating bars)
    if hover_pos is not None:
        glow_r = max(48.0, min(rect.width() * 0.44, 136.0))
        rg = QRadialGradient(hover_pos, glow_r)
        if is_dark:
            c_in = _mix_qcolor(acc_c, QColor("#FFFFFF"), 0.58)
            c_in.setAlpha(52)
            rg.setColorAt(0.0, c_in)
            rg.setColorAt(1.0, QColor(255, 255, 255, 0))
        else:
            rg.setColorAt(0.0, QColor(255, 255, 255, 138))
            rg.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(clip_path, rg)

    # 5. Directional specular rim border (bright top-left light edge -> soft tinted bottom-right edge)
    painter.setClipping(False)
    rim_rect = rect.adjusted(0.65, 0.65, -0.65, -0.65)
    rim_grad = QLinearGradient(rim_rect.left(), rim_rect.top(), rim_rect.right(), rim_rect.bottom())
    if is_dark:
        rim_hi = QColor(255, 255, 255, 108 if variant in ("capsule", "toast") else 72)
        rim_mid = QColor(acc_c.red(), acc_c.green(), acc_c.blue(), 78)
        rim_lo = QColor(255, 255, 255, 28)
    else:
        rim_hi = QColor(255, 255, 255, 238)
        rim_mid = QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 130)
        rim_lo = QColor(acc_c.red(), acc_c.green(), acc_c.blue(), 82)

    rim_grad.setColorAt(0.0, rim_hi)
    rim_grad.setColorAt(0.45, rim_mid)
    rim_grad.setColorAt(1.0, rim_lo)

    pen = QPen(rim_grad, 1.25)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if clamped_r > 0.5:
        painter.drawRoundedRect(rim_rect, max(0.0, clamped_r - 0.5), max(0.0, clamped_r - 0.5))
    else:
        painter.setPen(QPen(rim_hi, 1.0))
        painter.drawLine(QPointF(rect.left(), rect.top() + 0.5), QPointF(rect.right(), rect.top() + 0.5))
        painter.setPen(QPen(rim_lo, 1.0))
        painter.drawLine(QPointF(rect.left(), rect.bottom() - 0.5), QPointF(rect.right(), rect.bottom() - 0.5))

    painter.restore()


class LiquidGlassBackdropFrame(QFrame):
    """Drop-in QFrame that paints translucent Liquid Glass ONLY on macOS when Liquid Glass is active.

    On Windows/Linux, or in Classic/Softo modes on macOS, acts 100% identically to a plain QFrame with zero overhead.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        variant: str = "bar",  # "bar" | "capsule" | "card" | "toast"
        radius: float = 0.0,
        track_hover: bool = False,
    ) -> None:
        super().__init__(parent)
        self._glass_variant = variant
        self._glass_radius = float(radius)
        self._track_hover = bool(track_hover)
        self._hover_pos: QPointF | None = None
        self._bleed_source: QWidget | None = None
        self._frosted_bleed: QPixmap | None = None
        self._sampling_bleed = False

        self._bleed_timer = QTimer(self)
        self._bleed_timer.setSingleShot(True)
        self._bleed_timer.setInterval(36)
        self._bleed_timer.timeout.connect(self._capture_frosted_bleed)

        if self._track_hover and is_liquid_glass_supported():
            self.setMouseTracking(True)

    def set_bleed_source(self, source_widget: QWidget | None) -> None:
        if not is_liquid_glass_supported():
            return
        self._bleed_source = source_widget
        self._frosted_bleed = None
        self.schedule_bleed_refresh()

    def schedule_bleed_refresh(self) -> None:
        if not is_liquid_glass_active():
            self._frosted_bleed = None
            return
        if self._bleed_source is None or not self.isVisible():
            return
        if not self._bleed_timer.isActive():
            self._bleed_timer.start()

    def _capture_frosted_bleed(self) -> None:
        if self._sampling_bleed or not is_liquid_glass_active():
            return
        src = self._bleed_source
        if src is None or not src.isVisible() or src.width() <= 8 or src.height() <= 8:
            return
        self._sampling_bleed = True
        try:
            sample_h = max(24, min(72, src.height()))
            grab_rect = QRect(0, 0, src.width(), sample_h)
            raw_pm = src.grab(grab_rect)
            if not raw_pm.isNull():
                self._frosted_bleed = fast_frost_pixmap(raw_pm, downscale=10)
                self.update()
        except Exception:
            self._frosted_bleed = None
        finally:
            self._sampling_bleed = False

    def clear_bleed_cache(self) -> None:
        self._frosted_bleed = None
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._track_hover and is_liquid_glass_active():
            self._hover_pos = event.position()
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_pos is not None:
            self._hover_pos = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not is_liquid_glass_active():
            super().paintEvent(event)
            return

        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        base_hex = tok.chrome_bg if self._glass_variant == "bar" else tok.card_bg
        eff_r = self._glass_radius
        if self._glass_variant == "capsule":
            eff_r = float(min(tok.radius_capsule, 15))
        elif self._glass_variant == "card" and eff_r <= 0.0:
            eff_r = float(tok.radius_card)

        painter = QPainter(self)
        paint_liquid_glass_surface(
            painter,
            QRectF(self.rect()),
            radius=eff_r,
            is_dark=tok.is_dark,
            base_hex=base_hex,
            accent_hex=tok.primary,
            border_hex=tok.border_card,
            variant=self._glass_variant,
            frosted_backdrop=self._frosted_bleed,
            hover_pos=self._hover_pos,
        )
        painter.end()
