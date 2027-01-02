"""Core high-FPS animation primitives, shared real-photo asset cache, and BaseEffectStage for Motion Studio 50."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QElapsedTimer,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

from bird_gallery.gui.motion import get_target_frame_interval_ms, sync_timer_to_screen
from bird_gallery.gui.theme import ThemeTokens, get_active_theme

ROOT = Path(__file__).resolve().parents[2]

_TIME_SCALE: float = 1.0
_PERF_HOOKS: list[Callable[[float, float, bool], None]] = []


def set_time_scale(scale: float) -> None:
    global _TIME_SCALE
    _TIME_SCALE = max(0.2, min(2.0, float(scale)))


def get_time_scale() -> float:
    return _TIME_SCALE


def register_perf_hook(fn: Callable[[float, float, bool], None]) -> None:
    if fn not in _PERF_HOOKS:
        _PERF_HOOKS.append(fn)


def emit_perf(fps: float, paint_ms: float, active: bool) -> None:
    for fn in list(_PERF_HOOKS):
        try:
            fn(fps, paint_ms, active)
        except Exception:
            pass


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def out_cubic(t: float) -> float:
    k = clamp(t)
    return 1.0 - (1.0 - k) ** 3


def out_quart(t: float) -> float:
    k = clamp(t)
    return 1.0 - (1.0 - k) ** 4


def out_expo(t: float) -> float:
    k = clamp(t)
    return 1.0 if k >= 1.0 else 1.0 - (2.0 ** (-10.0 * k))


def in_out_cubic(t: float) -> float:
    k = clamp(t)
    return 4.0 * k * k * k if k < 0.5 else 1.0 - ((-2.0 * k + 2.0) ** 3) * 0.5


def out_back(t: float, s: float = 1.55) -> float:
    k = clamp(t) - 1.0
    return 1.0 + (s + 1.0) * (k ** 3) + s * (k ** 2)


def blend_color(c1: QColor, c2: QColor, t: float) -> QColor:
    k = clamp(t)
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * k)),
    )


def alpha_color(hex_or_col: str | QColor, alpha: int) -> QColor:
    c = QColor(hex_or_col)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


class Spring:
    """Adaptive sub-stepped harmonic spring: unconditionally stable from 30Hz to 240Hz."""

    __slots__ = ("value", "target", "velocity", "stiffness", "damping", "eps_x", "eps_v")

    def __init__(
        self,
        initial: float = 0.0,
        *,
        stiffness: float = 320.0,
        damping: float = 30.0,
        eps_x: float = 0.03,
        eps_v: float = 0.15,
    ) -> None:
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = float(stiffness)
        self.damping = float(damping)
        self.eps_x = float(eps_x)
        self.eps_v = float(eps_v)

    def snap(self, v: float) -> None:
        self.value = float(v)
        self.target = float(v)
        self.velocity = 0.0

    def set_target(self, t: float) -> None:
        self.target = float(t)

    def impulse(self, dv: float) -> None:
        self.velocity += float(dv)

    @property
    def settled(self) -> bool:
        return abs(self.target - self.value) <= self.eps_x and abs(self.velocity) <= self.eps_v

    def step(self, dt: float) -> bool:
        if self.settled:
            self.value = self.target
            self.velocity = 0.0
            return False
        clamped = max(0.001, min(0.034, float(dt)))
        sub_n = max(2, min(6, int(math.ceil(clamped / 0.008))))
        sub = clamped / float(sub_n)
        k = self.stiffness
        d = self.damping
        for _ in range(sub_n):
            a = k * (self.target - self.value) - d * self.velocity
            self.velocity += a * sub
            self.value += self.velocity * sub
        if self.settled:
            self.value = self.target
            self.velocity = 0.0
            return False
        return True


class PerfMeter:
    """Zero-allocation frame-time & FPS tracker for live HUD verification."""

    __slots__ = ("_ema_dt", "_ema_ms", "_clk", "_n")

    def __init__(self) -> None:
        self._ema_dt = 0.012
        self._ema_ms = 0.4
        self._clk = QElapsedTimer()
        self._n = 0

    def tick(self, raw_dt: float) -> None:
        if 0.002 <= raw_dt <= 0.12:
            self._ema_dt = self._ema_dt * 0.8 + raw_dt * 0.2

    def begin(self) -> None:
        self._clk.start()

    def end(self, active: bool) -> None:
        ms = self._clk.nsecsElapsed() * 1e-6
        self._ema_ms = self._ema_ms * 0.82 + ms * 0.18
        self._n += 1
        if not active:
            emit_perf(0.0, self._ema_ms, False)
        elif self._n % 2 == 0:
            emit_perf(min(240.0, 1.0 / max(0.004, self._ema_dt)), self._ema_ms, True)

    @property
    def last_paint_ms(self) -> float:
        return self._ema_ms


# ==============================================================================
# Shared Real Bird Photo Cache (zero per-frame decoding/rescaling)
# ==============================================================================

SPECIES_SAMPLE_META: list[tuple[str, str, str, str, str]] = [
    ("普通翠鸟", "Alcedo atthis", "佛法僧目 · 翠鸟科", "600mm · f/4.0 · 1/3200s · ISO 640", "北京 · 圆明园"),
    ("红胁蓝尾鸲", "Tarsiger cyanurus", "雀形目 · 鹟科", "600mm · f/5.6 · 1/2000s · ISO 800", "北京 · 奥林匹克森林公园"),
    ("银喉长尾山雀", "Aegithalos caudatus", "雀形目 · 长尾山雀科", "500mm · f/5.6 · 1/2500s · ISO 1000", "辽宁 · 丹东鸭绿江口"),
    ("仙八色鸫", "Pitta nympha", "雀形目 · 八色鸫科", "600mm · f/4.0 · 1/1600s · ISO 1600", "云南 · 百花岭"),
    ("戴胜", "Upupa epops", "犀鸟目 · 戴胜科", "400mm · f/4.0 · 1/2000s · ISO 400", "北京 · 颐和园"),
    ("白鹭", "Egretta garzetta", "鹈形目 · 鹭科", "600mm · f/5.6 · 1/4000s · ISO 500", "福建 · 闽江河口湿地"),
    ("鸳鸯", "Aix galericulata", "雁形目 · 鸭科", "600mm · f/6.3 · 1/1250s · ISO 640", "浙江 · 西湖"),
    ("红隼", "Falco tinnunculus", "隼形目 · 隼科", "600mm · f/4.0 · 1/3200s · ISO 400", "河北 · 北戴河"),
    ("黑脸琵鹭", "Platalea minor", "鹈形目 · 鹮科", "600mm · f/5.6 · 1/2000s · ISO 640", "广东 · 深圳湾"),
    ("暗绿绣眼鸟", "Zosterops japonicus", "雀形目 · 绣眼鸟科", "500mm · f/4.0 · 1/1600s · ISO 1250", "福建 · 厦门植物园"),
    ("北红尾鸲", "Phoenicurus auroreus", "雀形目 · 鹟科", "600mm · f/5.6 · 1/1600s · ISO 800", "北京 · 天坛公园"),
    ("蓝喉蜂虎", "Merops viridis", "佛法僧目 · 蜂虎科", "600mm · f/4.0 · 1/4000s · ISO 500", "福建 · 福州森林公园"),
    ("丹顶鹤", "Grus japonensis", "鹤形目 · 鹤科", "600mm · f/5.6 · 1/2500s · ISO 400", "江苏 · 盐城珍禽保护区"),
    ("文须雀", "Panurus biarmicus", "雀形目 · 文须雀科", "600mm · f/6.3 · 1/2000s · ISO 800", "北京 · 野鸭湖"),
    ("苍鹭", "Ardea cinerea", "鹈形目 · 鹭科", "500mm · f/5.6 · 1/1600s · ISO 320", "江西 · 鄱阳湖"),
    ("斑鱼狗", "Ceryle rudis", "佛法僧目 · 翠鸟科", "600mm · f/4.0 · 1/3200s · ISO 640", "广西 · 漓江湿地"),
]


def _make_editorial_fallback_plate(idx: int, w: int = 440, h: int = 310) -> QPixmap:
    palettes = [
        ("#1B3B3A", "#356660", "#D9A86C"),
        ("#1E2D3F", "#3F5C7A", "#E29564"),
        ("#283A2B", "#4F6D4E", "#E6C78B"),
        ("#3B3128", "#6B5846", "#D9B382"),
        ("#1E2937", "#3A526B", "#88BBD6"),
        ("#2A3B34", "#507164", "#C7D8C6"),
    ]
    c0, c1, acc = palettes[idx % len(palettes)]
    pm = QPixmap(w, h)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    g = QLinearGradient(0.0, 0.0, float(w), float(h))
    g.setColorAt(0.0, QColor(c0))
    g.setColorAt(1.0, QColor(c1))
    p.fillRect(0, 0, w, h, g)
    p.setPen(Qt.PenStyle.NoPen)
    for k, (bx, by, br, al) in enumerate(((0.24, 0.30, 82, 26), (0.74, 0.32, 102, 30), (0.58, 0.74, 68, 22))):
        col = QColor(acc if k == 1 else "#FFFFFF")
        col.setAlpha(al)
        p.setBrush(col)
        p.drawEllipse(QPointF(w * bx, h * by), br, br)
    p.end()
    return pm


def _crop_cover_pixmap(src: QPixmap, w: int, h: int) -> QPixmap:
    if src.isNull():
        return QPixmap(w, h)
    scaled = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    x = max(0, (scaled.width() - w) // 2)
    y = max(0, (scaled.height() - h) // 2)
    return scaled.copy(x, y, min(w, scaled.width()), min(h, scaled.height()))


def _bake_rounded_pixmap(src: QPixmap, w: int, h: int, radius: float = 10.0) -> QPixmap:
    cover = _crop_cover_pixmap(src, w, h)
    out = QPixmap(w, h)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.0, 0.0, float(w), float(h)), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, cover)
    p.end()
    return out


def _bake_dark_and_boosted(src: QPixmap, w: int = 580, h: int = 380) -> tuple[QPixmap, QPixmap]:
    """Create an underexposed original and a crisp +1.6 EV shadow-lifted pair for split-curtain comparison."""
    base = _crop_cover_pixmap(src, w, h)
    img_dark = base.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    # Darken original slightly to simulate backlit shadow bird photo
    dark_pm = QPixmap(w, h)
    p = QPainter(dark_pm)
    p.drawPixmap(0, 0, base)
    p.fillRect(0, 0, w, h, QColor(8, 12, 16, 125))
    p.end()

    # Bright shadow-lifted variant
    bright_pm = QPixmap(w, h)
    p2 = QPainter(bright_pm)
    p2.drawPixmap(0, 0, base)
    p2.fillRect(0, 0, w, h, QColor(255, 246, 228, 28))
    p2.end()
    del img_dark
    return dark_pm, bright_pm


def _bake_grayscale(src: QPixmap, w: int = 240, h: int = 176) -> QPixmap:
    cover = _crop_cover_pixmap(src, w, h)
    gray = cover.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    pm = QPixmap.fromImage(gray)
    out = QPixmap(w, h)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.0, 0.0, float(w), float(h)), 10.0, 10.0)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.fillRect(0, 0, w, h, QColor(20, 24, 28, 60))
    p.end()
    return out


class SharedAssets:
    """Singleton lazy cache of real local bird photos and pre-baked variants shared by all 50 stages."""

    def __init__(self, count: int = 16) -> None:
        self.photos: list[dict] = []
        self._load(count)
        self._stickers = None
        self._sticker_checked = False
        self._species_pm_cache: dict[tuple[str, int], QPixmap | None] = {}

    def _load(self, count: int) -> None:
        thumb_dirs: list[Path] = []
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            thumb_dirs.extend([
                exe_dir / "sample_thumbs",
                exe_dir.parent / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs",
                exe_dir.parent / ".bird_gallery_cache" / "thumbs",
            ])
        thumb_dirs.extend([
            ROOT / "dist" / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs",
            ROOT / ".bird_gallery_cache" / "thumbs",
            Path.cwd() / "dist" / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs",
        ])
        found_files: list[Path] = []
        for td in thumb_dirs:
            if td.is_dir():
                for f in sorted(td.iterdir()):
                    if f.suffix.lower() in (".jpg", ".jpeg", ".webp", ".png"):
                        found_files.append(f)
                    if len(found_files) >= count:
                        break
            if found_files:
                break

        for i in range(count):
            cn, latin, tax, exif, loc = SPECIES_SAMPLE_META[i % len(SPECIES_SAMPLE_META)]
            raw_pm = QPixmap()
            if i < len(found_files):
                reader = QImageReader(str(found_files[i]))
                reader.setAutoTransform(True)
                img = reader.read()
                if not img.isNull():
                    raw_pm = QPixmap.fromImage(img)
            if raw_pm.isNull():
                raw_pm = _make_editorial_fallback_plate(i)
            thumb = _bake_rounded_pixmap(raw_pm, 240, 176, 10.0)
            hero = _crop_cover_pixmap(raw_pm, 640, 420)
            self.photos.append({
                "id": i,
                "name": cn,
                "latin": latin,
                "taxonomy": tax,
                "exif": exif,
                "location": loc,
                "raw": raw_pm,
                "thumb": thumb,
                "hero": hero,
                "mono": None,
                "dark_boost": None,
                "burst": 5 if i in (0, 4, 9) else (3 if i in (2, 7) else 0),
                "year": 2026 if i % 3 != 0 else 2025,
                "sharp": i % 4 != 3,
                "classified": i % 5 != 4,
            })

    def get_mono(self, idx: int) -> QPixmap:
        item = self.photos[idx % len(self.photos)]
        if item["mono"] is None:
            item["mono"] = _bake_grayscale(item["raw"], 240, 176)
        return item["mono"]

    def get_dark_and_boost(self, idx: int) -> tuple[QPixmap, QPixmap]:
        item = self.photos[idx % len(self.photos)]
        if item["dark_boost"] is None:
            item["dark_boost"] = _bake_dark_and_boosted(item["raw"], 580, 380)
        return item["dark_boost"]

    def get_species_pixmap(self, species_cn: str, size: int = 38) -> QPixmap | None:
        key = (species_cn, int(size))
        if key in self._species_pm_cache:
            return self._species_pm_cache[key]
        if not self._sticker_checked:
            self._sticker_checked = True
            try:
                from bird_gallery.gui.stickers import StickerIconProvider

                self._stickers = StickerIconProvider()
            except Exception:
                self._stickers = None
        out: QPixmap | None = None
        if self._stickers is not None:
            try:
                ic = self._stickers.get_species_icon(species_cn)
                if ic is not None and not ic.isNull():
                    pm = ic.pixmap(QSize(size, size))
                    if not pm.isNull():
                        out = pm
            except Exception:
                out = None
        self._species_pm_cache[key] = out
        return out


_SHARED_ASSETS: SharedAssets | None = None


def get_shared_assets() -> SharedAssets:
    global _SHARED_ASSETS
    if _SHARED_ASSETS is None:
        _SHARED_ASSETS = SharedAssets(16)
    return _SHARED_ASSETS


# ==============================================================================
# Clean Editorial Drawing Helpers (zero boilerplate, theme-adaptive)
# ==============================================================================

def draw_soft_shadow(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    *,
    elevation: float = 1.0,
    is_dark: bool = False,
) -> None:
    if elevation <= 0.02:
        return
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    mul = 1.55 if is_dark else 1.0
    for spread, y_off, alpha in ((10.0, 5.0, 14), (5.0, 3.0, 22), (2.0, 1.5, 30)):
        s = spread * elevation
        yo = y_off * elevation
        a = min(140, int(round(alpha * elevation * mul)))
        painter.setBrush(QColor(0, 0, 0, a))
        painter.drawRoundedRect(
            rect.adjusted(-s * 0.55, -s * 0.15 + yo, s * 0.55, s * 0.65 + yo),
            radius + s * 0.25,
            radius + s * 0.25,
        )
    painter.restore()


def draw_rounded_pixmap(
    painter: QPainter,
    rect: QRectF,
    pm: QPixmap,
    radius: float = 10.0,
    *,
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
) -> None:
    if pm.isNull() or rect.width() < 2 or rect.height() < 2:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)
    pw = max(1.0, float(pm.width()))
    ph = max(1.0, float(pm.height()))
    scale = max(rect.width() / pw, rect.height() / ph) * max(0.2, zoom)
    dw = pw * scale
    dh = ph * scale
    dst = QRectF(
        rect.center().x() - dw * 0.5 + pan_x,
        rect.center().y() - dh * 0.5 + pan_y,
        dw,
        dh,
    )
    painter.drawPixmap(dst, pm, QRectF(0.0, 0.0, pw, ph))
    painter.restore()


def draw_badge(
    painter: QPainter,
    rect: QRectF,
    text: str,
    bg: QColor,
    fg: QColor,
    *,
    border: QColor | None = None,
    pixel_size: int = 11,
    bold: bool = True,
) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = rect.height() * 0.5
    painter.setBrush(bg)
    painter.setPen(QPen(border, 1.0) if border is not None else Qt.PenStyle.NoPen)
    painter.drawRoundedRect(rect, r, r)
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(pixel_size)
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    painter.setFont(f)
    painter.setPen(fg)
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()


def draw_pill_button(
    painter: QPainter,
    rect: QRectF,
    text: str,
    tok: ThemeTokens,
    *,
    active: bool = False,
    hovered: bool = False,
    primary: bool = False,
    radius: float = 9.0,
    pixel_size: int = 12,
) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if primary:
        bg = QColor(tok.primary_hover if hovered else tok.primary)
        fg = QColor(tok.on_primary)
        bd = None
    elif active:
        bg = QColor(tok.primary_container)
        fg = QColor(tok.on_primary_container)
        bd = QColor(tok.primary_border)
    else:
        bg = QColor(tok.control_hover_bg if hovered else tok.control_bg)
        fg = QColor(tok.text_primary)
        bd = QColor(tok.border_card)
    painter.setBrush(bg)
    painter.setPen(QPen(bd, 1.0) if bd is not None else Qt.PenStyle.NoPen)
    painter.drawRoundedRect(rect, radius, radius)
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(pixel_size)
    f.setWeight(QFont.Weight.DemiBold if (active or primary) else QFont.Weight.Medium)
    painter.setFont(f)
    painter.setPen(fg)
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()


def draw_stage_caption(painter: QPainter, rect: QRectF, text: str, tok: ThemeTokens) -> None:
    painter.save()
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(11)
    painter.setFont(f)
    painter.setPen(QColor(tok.text_muted))
    painter.drawText(
        QRectF(rect.left() + 18, rect.bottom() - 28, rect.width() - 36, 20),
        Qt.AlignmentFlag.AlignCenter,
        text,
    )
    painter.restore()


# ==============================================================================
# Base Effect Stage & Registry Spec
# ==============================================================================

@dataclass(frozen=True)
class EffectSpec:
    num: int
    category: str
    title: str
    origin: str
    target_module: str
    hint: str
    factory: Callable[[SharedAssets, QWidget | None], "BaseEffectStage"]


class BaseEffectStage(QWidget):
    """High-FPS 0%-idle-CPU interactive canvas base class for all 50 motion effects."""

    def __init__(self, assets: SharedAssets, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.assets = assets
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(640, 440)
        self._perf = PerfMeter()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(get_target_frame_interval_ms(self))
        self._timer.timeout.connect(self._on_tick)
        self._active_on_screen = False
        self._caption_hint = ""

    def wake(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def stop_timer(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def activate(self) -> None:
        self._active_on_screen = True
        self.on_activate()
        self.update()

    def deactivate(self) -> None:
        self._active_on_screen = False
        self.stop_timer()
        emit_perf(0.0, self._perf.last_paint_ms, False)

    def on_activate(self) -> None:
        """Subclasses may override to play a clean entrance when selected."""

    def replay(self) -> None:
        """Subclasses override to trigger/demonstrate the motion immediately on Space / Replay click."""
        self.wake()
        self.update()

    def step(self, dt: float) -> bool:
        """Advance physics by *dt* seconds. Return True while animation is still active."""
        return False

    def paint_stage(self, painter: QPainter, rect: QRectF, tok: ThemeTokens) -> None:
        raise NotImplementedError

    def _on_tick(self) -> None:
        if not self._clock.isValid():
            self._clock.start()
            raw_dt = 0.012
        else:
            raw_dt = max(0.001, min(0.034, self._clock.nsecsElapsed() * 1e-9))
            self._clock.restart()
        self._perf.tick(raw_dt)
        dt = max(0.001, min(0.034, raw_dt * _TIME_SCALE))
        still_running = self.step(dt)
        self.update()
        if not still_running:
            self._timer.stop()
            emit_perf(0.0, self._perf.last_paint_ms, False)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect())
        # Crisp rounded stage backdrop matching active Song-dynasty theme
        painter.fillRect(r, QColor(tok.stage_bg))
        self.paint_stage(painter, r, tok)
        if self._caption_hint:
            draw_stage_caption(painter, r, self._caption_hint, tok)
        painter.end()
        self._perf.end(self._timer.isActive())
