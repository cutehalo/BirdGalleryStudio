"""Bird Gallery Studio — High-FPS Physical Motion Studio (高帧率物理交互动效体验台).

Brand-new, zero-gimmick PySide6 desktop motion sandbox built for 60–144Hz monitors (<1ms/frame, 0% idle CPU).
Showcases 5 full-stage, Apple Photos / macOS / Raycast / Linear caliber physical interactions that can be
integrated directly into BirdGalleryStudio:

  1. 全能丝滑照片墙 — Inertial wheel scroll + rubber-band overscroll + gliding hover backdrop
                      + elastic marquee multi-select + live column reflow + seamless shared-element zoom
  2. 磁吸居中胶片带 — macOS Photos-style active-frame centering & neighbor parting + smooth cross-fade
  3. 液压手风琴检视 — Critically-damped spring height accordion + rotating chevron + gentle reveal
  4. 液态命令浮岛   — Raycast / Linear Ctrl+K spring popover + mercury-gliding selection highlight bar
  5. 丝滑侧栏导航轨 — Arc / Linear continuous sliding hover plate + elastic active indicator bar

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\run_motion_demo.py
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import (  # noqa: E402
    QElapsedTimer,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QFontMetrics,
    QImageReader,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.motion import get_target_frame_interval_ms, sync_timer_to_screen  # noqa: E402
from bird_gallery.gui.theme import (  # noqa: E402
    THEME_CYCLE_ORDER,
    apply_theme_to_app,
    apply_window_theme_chrome,
    get_active_theme,
    get_theme_display_name,
    render_brand_logo_pixmap,
)

_TIME_SCALE: float = 1.0
_PERF_HOOKS: list = []


def _emit_perf(fps: float, paint_ms: float, active: bool) -> None:
    for fn in list(_PERF_HOOKS):
        try:
            fn(fps, paint_ms, active)
        except Exception:
            pass


def _blend(c1: QColor, c2: QColor, t: float) -> QColor:
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * k)),
    )


def _make_timer(parent: QWidget, callback) -> QTimer:
    t = QTimer(parent)
    t.setTimerType(Qt.TimerType.PreciseTimer)
    t.setInterval(get_target_frame_interval_ms(parent))
    t.timeout.connect(callback)
    return t


def _consume_dt(clock: QElapsedTimer) -> float:
    if not clock.isValid():
        clock.start()
        return 0.012
    ns = clock.nsecsElapsed()
    clock.restart()
    return max(0.001, min(0.034, ns * 1e-9))


class Spring:
    """Adaptive sub-stepped harmonic spring: unconditionally stable from 30Hz to 240Hz."""

    __slots__ = ("value", "target", "velocity", "stiffness", "damping", "eps_x", "eps_v")

    def __init__(
        self,
        initial: float = 0.0,
        *,
        stiffness: float = 320.0,
        damping: float = 32.0,
        eps_x: float = 0.04,
        eps_v: float = 0.20,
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

    @property
    def settled(self) -> bool:
        return abs(self.target - self.value) <= self.eps_x and abs(self.velocity) <= self.eps_v

    def step(self, dt: float) -> bool:
        if self.settled:
            self.value = self.target
            self.velocity = 0.0
            return False
        clamped = max(0.001, min(0.034, dt * _TIME_SCALE))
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
            _emit_perf(0.0, self._ema_ms, False)
        elif self._n % 2 == 0:
            _emit_perf(min(240.0, 1.0 / max(0.004, self._ema_dt)), self._ema_ms, True)


# ==============================================================================
# High-Craft Sample Photo Loader (uses real cached bird thumbs when available!)
# ==============================================================================

_SPECIES_SAMPLE_META = [
    ("普通翠鸟", "Alcedo atthis", "600mm · f/4.0 · 1/3200s"),
    ("红胁蓝尾鸲", "Tarsiger cyanurus", "600mm · f/5.6 · 1/2000s"),
    ("银喉长尾山雀", "Aegithalos caudatus", "500mm · f/5.6 · 1/2500s"),
    ("仙八色鸫", "Pitta nympha", "600mm · f/4.0 · 1/1600s"),
    ("戴胜", "Upupa epops", "400mm · f/4.0 · 1/2000s"),
    ("白鹭", "Egretta garzetta", "600mm · f/5.6 · 1/4000s"),
    ("鸳鸯", "Aix galericulata", "600mm · f/6.3 · 1/1250s"),
    ("红隼", "Falco tinnunculus", "600mm · f/4.0 · 1/3200s"),
    ("黑脸琵鹭", "Platalea minor", "600mm · f/5.6 · 1/2000s"),
    ("暗绿绣眼鸟", "Zosterops japonicus", "500mm · f/4.0 · 1/1600s"),
    ("北红尾鸲", "Phoenicurus auroreus", "600mm · f/5.6 · 1/1600s"),
    ("蓝喉蜂虎", "Merops viridis", "600mm · f/4.0 · 1/4000s"),
    ("丹顶鹤", "Grus japonensis", "600mm · f/5.6 · 1/2500s"),
    ("文须雀", "Panurus biarmicus", "600mm · f/6.3 · 1/2000s"),
    ("苍鹭", "Ardea cinerea", "500mm · f/5.6 · 1/1600s"),
    ("斑鱼狗", "Ceryle rudis", "600mm · f/4.0 · 1/3200s"),
    ("雪鸮", "Bubo scandiacus", "600mm · f/5.6 · 1/2500s"),
    ("栗喉蜂虎", "Merops philippinus", "600mm · f/4.0 · 1/4000s"),
    ("棕头鸦雀", "Sinosuthora webbiana", "500mm · f/5.6 · 1/1600s"),
    ("黑翅长脚鹬", "Himantopus himantopus", "600mm · f/5.6 · 1/3200s"),
    ("白腹鹞", "Circus spilonotus", "600mm · f/4.0 · 1/4000s"),
    ("针尾鸭", "Anas acuta", "600mm · f/6.3 · 1/2500s"),
    ("反嘴鹬", "Recurvirostra avosetta", "600mm · f/5.6 · 1/2000s"),
    ("绿头鸭", "Anas platyrhynchos", "500mm · f/5.6 · 1/1600s"),
]


def _make_editorial_fallback_plate(idx: int, w: int = 420, h: int = 300) -> QPixmap:
    """Clean minimalist photographic bokeh tone plate when no local thumbnail cache is present."""
    palettes = [
        ("#1E3A3A", "#38665E", "#D9A86C"),
        ("#223042", "#435D7A", "#E09060"),
        ("#2C3B2D", "#526D4F", "#E6C78B"),
        ("#3B332A", "#6B5A48", "#D9B382"),
        ("#1F2A38", "#3B526B", "#88BBD6"),
        ("#2D3A34", "#557165", "#C7D8C6"),
    ]
    c0, c1, acc = palettes[idx % len(palettes)]
    pm = QPixmap(w, h)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    g = QLinearGradient(0.0, 0.0, float(w), float(h))
    g.setColorAt(0.0, QColor(c0))
    g.setColorAt(1.0, QColor(c1))
    p.fillRect(0, 0, w, h, g)
    # Soft out-of-focus telephoto bokeh orbs
    p.setPen(Qt.PenStyle.NoPen)
    for k, (bx, by, br, al) in enumerate(((0.22, 0.30, 74, 24), (0.76, 0.28, 96, 28), (0.64, 0.72, 62, 22))):
        col = QColor(acc if k == 1 else "#FFFFFF")
        col.setAlpha(al)
        p.setBrush(col)
        p.drawEllipse(QPointF(w * bx, h * by), br, br)
    p.end()
    return pm


def load_demo_photos(count: int = 24) -> list[dict]:
    """Load real bird thumbnails from local cache (read-only) for authentic visual evaluation."""
    thumb_dirs = [
        ROOT / "dist" / "BirdGalleryStudio" / ".bird_gallery_cache" / "thumbs",
        ROOT / ".bird_gallery_cache" / "thumbs",
    ]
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

    items: list[dict] = []
    for i in range(count):
        cn, latin, exif = _SPECIES_SAMPLE_META[i % len(_SPECIES_SAMPLE_META)]
        pm = QPixmap()
        if i < len(found_files):
            reader = QImageReader(str(found_files[i]))
            reader.setAutoTransform(True)
            img = reader.read()
            if not img.isNull():
                pm = QPixmap.fromImage(img)
        if pm.isNull():
            pm = _make_editorial_fallback_plate(i)
        items.append({
            "id": i,
            "name": cn,
            "latin": latin,
            "exif": exif,
            "pix": pm,
            "burst": 6 if i in (0, 5, 11) else (4 if i in (3, 14) else 0),
        })
    return items


# ==============================================================================
# Scene 1: Inertial Scroll + Rubber-Band + Gliding Hover + Marquee + Shared Zoom
# ==============================================================================

class SmoothPhotoWallStage(QWidget):
    """Full-stage Apple Photos-grade virtual photo wall:
    - Momentum wheel scrolling (exponential decay) + rubber-band overscroll bounce
    - Single continuous gliding hover plate (no abrupt cell-to-cell flashing)
    - Subtle 1.035x card photo micro-zoom on hover
    - Elastic marquee drag-select with per-card press recoil
    - Real-time spring column/size reflow via live thumbnail slider
    - Seamless click-to-zoom shared-element transition (background subtly scales to 0.96 & fades)
    """

    def __init__(self, photos: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._photos = photos
        self._perf = PerfMeter()

        # Inertial scroll state
        self._scroll_y: float = 0.0
        self._scroll_vel: float = 0.0
        self._thumb_size: float = 196.0
        self._thumb_spring = Spring(196.0, stiffness=240.0, damping=26.0, eps_x=0.2, eps_v=0.4)

        # Gliding shared hover plate
        self._hover_idx: int = -1
        self._hover_x = Spring(0.0, stiffness=380.0, damping=33.0)
        self._hover_y = Spring(0.0, stiffness=380.0, damping=33.0)
        self._hover_w = Spring(196.0, stiffness=380.0, damping=33.0)
        self._hover_h = Spring(196.0, stiffness=380.0, damping=33.0)
        self._hover_op = Spring(0.0, stiffness=300.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._hover_init = False

        # Per-card hover zoom & selection recoil springs
        self._card_zoom = [Spring(1.0, stiffness=300.0, damping=28.0, eps_x=0.001, eps_v=0.01) for _ in photos]
        self._card_recoil = [Spring(1.0, stiffness=420.0, damping=24.0, eps_x=0.001, eps_v=0.01) for _ in photos]
        self._selected: set[int] = {0}

        # Marquee drag selection
        self._marquee_active = False
        self._marquee_start = QPointF()
        self._marquee_curr = QPointF()

        # Seamless shared-element zoom (0.0 = grid, 1.0 = full-stage loupe)
        self._zoom_idx: int = -1
        self._zoom_t = Spring(0.0, stiffness=290.0, damping=29.0, eps_x=0.002, eps_v=0.01)

        # Pre-bake rounded 320x240 cover-fit pixmaps ONCE (zero per-frame scaling/clipPath overhead!)
        self._baked_cards: list[QPixmap] = []
        for item in photos:
            src = item["pix"]
            bw, bh = 320, 240
            scaled = src.scaled(bw, bh, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            sx = max(0, (scaled.width() - bw) // 2)
            sy = max(0, (scaled.height() - bh) // 2)
            cropped = scaled.copy(sx, sy, min(bw, scaled.width()), min(bh, scaled.height()))
            rounded = QPixmap(bw, bh)
            rounded.fill(Qt.GlobalColor.transparent)
            rp = QPainter(rounded)
            rp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            cpath = QPainterPath()
            cpath.addRoundedRect(QRectF(0.0, 0.0, float(bw), float(bh)), 12.0, 12.0)
            rp.setClipPath(cpath)
            rp.drawPixmap(0, 0, cropped)
            rp.end()
            self._baked_cards.append(rounded)

        self._clock = QElapsedTimer()
        self._timer = _make_timer(self, self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def set_target_thumb_size(self, px: int) -> None:
        self._thumb_spring.set_target(float(max(136, min(280, px))))
        self._start()

    def close_zoom(self) -> None:
        if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
            self._zoom_t.set_target(0.0)
            self._start()

    def _grid_metrics(self) -> tuple[int, float, float, float, float, float]:
        pad = 20.0
        gap = 14.0
        avail = max(200.0, float(self.width()) - pad * 2.0)
        card_w_target = self._thumb_spring.value
        cols = max(2, int((avail + gap) // (card_w_target + gap)))
        cell_w = (avail - gap * (cols - 1)) / float(cols)
        cell_h = cell_w * 0.78 + 30.0
        rows = (len(self._photos) + cols - 1) // cols
        total_h = pad * 2.0 + rows * cell_h + max(0, rows - 1) * gap
        max_scroll = max(0.0, total_h - float(self.height()))
        return cols, pad, gap, cell_w, cell_h, max_scroll

    def _card_rect(self, idx: int, cols: int, pad: float, gap: float, cw: float, ch: float) -> QRectF:
        r = idx // cols
        c = idx % cols
        return QRectF(pad + c * (cw + gap), pad + r * (ch + gap) - self._scroll_y, cw, ch)

    def _hit_card(self, pos: QPointF) -> int:
        cols, pad, gap, cw, ch, _ = self._grid_metrics()
        for i in range(len(self._photos)):
            if self._card_rect(i, cols, pad, gap, cw, ch).contains(pos):
                return i
        return -1

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
            return
        dy = float(event.angleDelta().y())
        if abs(dy) < 1e-3:
            return
        # Inject smooth velocity impulse (standard notch 120 -> ~1050 px/s)
        impulse = -(dy / 120.0) * 1180.0
        # Dampen overscroll pull if already past boundary
        _, _, _, _, _, max_scroll = self._grid_metrics()
        if (self._scroll_y < 0.0 and impulse < 0.0) or (self._scroll_y > max_scroll and impulse > 0.0):
            impulse *= 0.28
        self._scroll_vel = max(-5200.0, min(5200.0, self._scroll_vel + impulse))
        self._start()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return

        if self._marquee_active:
            self._marquee_curr = pos
            mrect = QRectF(self._marquee_start, self._marquee_curr).normalized()
            cols, pad, gap, cw, ch, _ = self._grid_metrics()
            new_sel: set[int] = set()
            for i in range(len(self._photos)):
                if self._card_rect(i, cols, pad, gap, cw, ch).intersects(mrect):
                    new_sel.add(i)
                    if i not in self._selected:
                        self._card_recoil[i].snap(0.955)
                        self._card_recoil[i].set_target(1.0)
            self._selected = new_sel
            self._start()
            self.update()
            return

        idx = self._hit_card(pos)
        if idx != self._hover_idx:
            if self._hover_idx >= 0:
                self._card_zoom[self._hover_idx].set_target(1.0)
            self._hover_idx = idx
            if idx >= 0:
                cols, pad, gap, cw, ch, _ = self._grid_metrics()
                cr = self._card_rect(idx, cols, pad, gap, cw, ch)
                if not self._hover_init or self._hover_op.value < 0.05:
                    self._hover_x.snap(cr.x())
                    self._hover_y.snap(cr.y())
                    self._hover_w.snap(cr.width())
                    self._hover_h.snap(cr.height())
                    self._hover_init = True
                else:
                    self._hover_x.set_target(cr.x())
                    self._hover_y.set_target(cr.y())
                    self._hover_w.set_target(cr.width())
                    self._hover_h.set_target(cr.height())
                self._hover_op.set_target(1.0)
                self._card_zoom[idx].set_target(1.045)
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self._hover_op.set_target(0.0)
                self.setCursor(Qt.CursorShape.ArrowCursor)
            self._start()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx >= 0:
            self._card_zoom[self._hover_idx].set_target(1.0)
            self._hover_idx = -1
        self._hover_op.set_target(0.0)
        self._start()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
            self.close_zoom()
            return
        idx = self._hit_card(pos)
        if idx >= 0:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                if idx in self._selected:
                    self._selected.discard(idx)
                else:
                    self._selected.add(idx)
                self._card_recoil[idx].snap(0.95)
                self._card_recoil[idx].set_target(1.0)
            else:
                self._selected = {idx}
                self._card_recoil[idx].snap(0.96)
                self._card_recoil[idx].set_target(1.0)
            self._start()
        else:
            self._marquee_active = True
            self._marquee_start = pos
            self._marquee_curr = pos
            self._selected.clear()
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
            self.close_zoom()
            return
        idx = self._hit_card(event.position())
        if idx >= 0:
            self._zoom_idx = idx
            self._selected = {idx}
            self._zoom_t.set_target(1.0)
            self._start()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._marquee_active:
            self._marquee_active = False
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._zoom_idx >= 0:
            self.close_zoom()
            return
        if event.key() == Qt.Key.Key_Space and self._selected:
            if self._zoom_idx >= 0 and self._zoom_t.target > 0.5:
                self.close_zoom()
            else:
                self._zoom_idx = sorted(self._selected)[0]
                self._zoom_t.set_target(1.0)
                self._start()
            return
        super().keyPressEvent(event)

    def _tick(self) -> None:
        raw_dt = _consume_dt(self._clock)
        self._perf.tick(raw_dt)
        dt = raw_dt * _TIME_SCALE
        active = False

        # 1. Inertial momentum + rubber-band boundary spring
        _, _, _, _, _, max_scroll = self._grid_metrics()
        if abs(self._scroll_vel) > 1.5 or self._scroll_y < -0.2 or self._scroll_y > max_scroll + 0.2:
            self._scroll_y += self._scroll_vel * dt
            # Exponential friction (smooth macOS trackpad deceleration)
            self._scroll_vel *= math.exp(-7.8 * dt)
            if self._scroll_y < 0.0:
                force = -240.0 * self._scroll_y - 26.0 * self._scroll_vel
                self._scroll_vel += force * dt
                if abs(self._scroll_y) < 0.35 and abs(self._scroll_vel) < 4.0:
                    self._scroll_y = 0.0
                    self._scroll_vel = 0.0
            elif self._scroll_y > max_scroll:
                over = self._scroll_y - max_scroll
                force = -240.0 * over - 26.0 * self._scroll_vel
                self._scroll_vel += force * dt
                if abs(over) < 0.35 and abs(self._scroll_vel) < 4.0:
                    self._scroll_y = max_scroll
                    self._scroll_vel = 0.0
            if abs(self._scroll_vel) < 2.0 and 0.0 <= self._scroll_y <= max_scroll:
                self._scroll_vel = 0.0
            else:
                active = True

        active |= self._thumb_spring.step(dt)

        # Keep gliding hover target locked to hovered card while scrolling/resizing
        if self._hover_idx >= 0:
            cols, pad, gap, cw, ch, _ = self._grid_metrics()
            cr = self._card_rect(self._hover_idx, cols, pad, gap, cw, ch)
            self._hover_x.set_target(cr.x())
            self._hover_y.set_target(cr.y())
            self._hover_w.set_target(cr.width())
            self._hover_h.set_target(cr.height())

        active |= self._hover_x.step(dt)
        active |= self._hover_y.step(dt)
        active |= self._hover_w.step(dt)
        active |= self._hover_h.step(dt)
        active |= self._hover_op.step(dt)

        for sp in self._card_zoom:
            active |= sp.step(dt)
        for sp in self._card_recoil:
            active |= sp.step(dt)

        if self._zoom_t.step(dt):
            active = True
        elif self._zoom_t.value <= 0.002 and self._zoom_t.target == 0.0:
            self._zoom_idx = -1

        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        full_r = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        p.fillRect(full_r, QColor(tok.stage_bg))

        cols, pad, gap, cw, ch, max_scroll = self._grid_metrics()
        zt = max(0.0, min(1.0, self._zoom_t.value))

        # Subtle background depth retreat during shared-element zoom (Apple Photos feel)
        p.save()
        if zt > 0.002:
            bg_scale = 1.0 - zt * 0.045
            p.translate(full_r.center())
            p.scale(bg_scale, bg_scale)
            p.translate(-full_r.center())
            p.setOpacity(max(0.12, 1.0 - zt * 0.84))

        # 1. Single continuous gliding hover plate behind hovered card
        if self._hover_op.value > 0.01 and zt < 0.2:
            hr = QRectF(self._hover_x.value, self._hover_y.value, self._hover_w.value, self._hover_h.value).adjusted(-4.0, -4.0, 4.0, 4.0)
            p.save()
            p.setOpacity(self._hover_op.value * (1.0 - zt * 4.0))
            hc = QColor(tok.primary)
            hc.setAlpha(28 if tok.is_dark else 20)
            p.setBrush(hc)
            hb = QColor(tok.primary)
            hb.setAlpha(90 if tok.is_dark else 70)
            p.setPen(QPen(hb, 1.2))
            p.drawRoundedRect(hr, 14.0, 14.0)
            p.restore()

        # 2. Visible photo cards (culled strictly to viewport for 144Hz performance)
        f_cap = QFont(self.font())
        f_cap.setPointSize(9)
        f_cap.setBold(True)
        f_sub = QFont(self.font())
        f_sub.setPointSize(8)

        for i, item in enumerate(self._photos):
            if i == self._zoom_idx and zt > 0.01:
                continue
            cr = self._card_rect(i, cols, pad, gap, cw, ch)
            if cr.bottom() < -40.0 or cr.top() > self.height() + 40.0:
                continue
            recoil = self._card_recoil[i].value
            is_sel = i in self._selected

            p.save()
            if abs(recoil - 1.0) > 0.001:
                p.translate(cr.center())
                p.scale(recoil, recoil)
                p.translate(-cr.center())

            # Card base plate
            p.setBrush(QColor(tok.primary_container if is_sel else tok.card_bg))
            p.setPen(QPen(QColor(tok.selection_ring if is_sel else tok.border_card), 1.8 if is_sel else 1.0))
            p.drawRoundedRect(cr, 11.0, 11.0)

            # Inner photo drawn directly from pre-rounded pixmap (zero per-frame QPainterPath clip!)
            img_r = QRectF(cr.left() + 5.0, cr.top() + 5.0, cr.width() - 10.0, cr.height() - 34.0)
            pm = self._baked_cards[i]
            zm = self._card_zoom[i].value
            if abs(zm - 1.0) > 0.002:
                p.save()
                clip = QPainterPath()
                clip.addRoundedRect(img_r, 7.5, 7.5)
                p.setClipPath(clip)
                p.translate(img_r.center())
                p.scale(zm, zm)
                p.translate(-img_r.center())
                p.drawPixmap(img_r, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
                p.restore()
            else:
                p.drawPixmap(img_r, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))

            if item["burst"] > 0:
                bp = QRectF(img_r.right() - 42.0, img_r.top() + 6.0, 36.0, 18.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(14, 20, 26, 170))
                p.drawRoundedRect(bp, 9.0, 9.0)
                p.setFont(f_sub)
                p.setPen(QColor("#F8FAFC"))
                p.drawText(bp, int(Qt.AlignmentFlag.AlignCenter), f"×{item['burst']}")

            # Single-line crisp species footer
            p.setFont(f_cap)
            p.setPen(QColor(tok.text_primary))
            p.drawText(QRectF(cr.left() + 8.0, img_r.bottom() + 4.0, cr.width() - 16.0, 20.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), item["name"])
            p.restore()

        # 3. Marquee drag-select rectangle
        if self._marquee_active:
            mr = QRectF(self._marquee_start, self._marquee_curr).normalized()
            fill_c = QColor(tok.primary)
            fill_c.setAlpha(38)
            p.setBrush(fill_c)
            p.setPen(QPen(QColor(tok.primary), 1.4))
            p.drawRoundedRect(mr, 6.0, 6.0)

        p.restore()

        # 4. Seamless Shared-Element Zoomed Photo
        if self._zoom_idx >= 0 and zt > 0.002:
            scrim = QColor(12, 16, 20 if tok.is_dark else 245)
            if not tok.is_dark:
                scrim = QColor(246, 243, 236)
            scrim.setAlpha(int(round(zt * 228)))
            p.fillRect(full_r, scrim)

            src_cr = self._card_rect(self._zoom_idx, cols, pad, gap, cw, ch)
            src_img = QRectF(src_cr.left() + 5.0, src_cr.top() + 5.0, src_cr.width() - 10.0, src_cr.height() - 34.0)
            pm = self._photos[self._zoom_idx]["pix"]
            aspect = max(0.3, float(pm.width()) / max(1.0, float(pm.height())))
            max_w = full_r.width() - 88.0
            max_h = full_r.height() - 104.0
            if max_w / max(1.0, max_h) > aspect:
                tw, th = max_h * aspect, max_h
            else:
                tw, th = max_w, max_w / aspect
            dst_img = QRectF((full_r.width() - tw) * 0.5, (full_r.height() - th) * 0.5 - 12.0, tw, th)

            cur = QRectF(
                src_img.x() + (dst_img.x() - src_img.x()) * zt,
                src_img.y() + (dst_img.y() - src_img.y()) * zt,
                src_img.width() + (dst_img.width() - src_img.width()) * zt,
                src_img.height() + (dst_img.height() - src_img.height()) * zt,
            )
            rad = 7.5 + (10.0 - 7.5) * zt
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, int(round(zt * (110 if tok.is_dark else 42)))))
            p.drawRoundedRect(cur.adjusted(-4.0, 6.0, 4.0, 14.0), rad + 2.0, rad + 2.0)

            clip_z = QPainterPath()
            clip_z.addRoundedRect(cur, rad, rad)
            p.save()
            p.setClipPath(clip_z)
            p.drawPixmap(cur, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
            p.restore()

            if zt > 0.35:
                it = self._photos[self._zoom_idx]
                p.save()
                p.setOpacity((zt - 0.35) / 0.65)
                p.setFont(f_cap)
                p.setPen(QColor(tok.text_primary))
                p.drawText(
                    QRectF(0.0, dst_img.bottom() + 14.0, full_r.width(), 22.0),
                    int(Qt.AlignmentFlag.AlignCenter),
                    f"{it['name']}  ·  {it['latin']}  ·  {it['exif']}   （单击或按 Esc 弹回原位）",
                )
                p.restore()

        # 5. Ultra-thin overlay scroll indicator (only visible while scrolling)
        if max_scroll > 1.0 and abs(self._scroll_vel) > 4.0 and zt < 0.1:
            tr_h = max(40.0, float(self.height()) - 24.0)
            th = max(36.0, tr_h * (float(self.height()) / (float(self.height()) + max_scroll)))
            ratio = max(0.0, min(1.0, self._scroll_y / max_scroll))
            ty = 12.0 + (tr_h - th) * ratio
            sc = QColor(255, 255, 255, 110) if tok.is_dark else QColor(24, 34, 30, 95)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(sc)
            p.drawRoundedRect(QRectF(self.width() - 9.0, ty, 4.5, th), 2.25, 2.25)

        p.end()
        self._perf.end(self._timer.isActive())


# ==============================================================================
# Scene 2: macOS Photos Magnetic Centering Filmstrip
# ==============================================================================

class MagneticFilmstripStage(QWidget):
    """Full-stage Loupe preview + macOS Photos magnetic centering filmstrip with active frame expansion."""

    def __init__(self, photos: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._photos = photos[:16]
        self._perf = PerfMeter()
        self._idx = 3
        self._prev_idx = 3
        self._xfade = Spring(1.0, stiffness=260.0, damping=28.0, eps_x=0.004, eps_v=0.02)
        self._strip_center = Spring(float(self._idx), stiffness=280.0, damping=28.0, eps_x=0.003, eps_v=0.01)
        self._frame_expand = [
            Spring(1.0 if i == self._idx else 0.0, stiffness=320.0, damping=28.0, eps_x=0.003, eps_v=0.01)
            for i in range(len(self._photos))
        ]
        self._thumbs: list[QPixmap] = []
        for item in self._photos:
            s = item["pix"].scaled(140, 100, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            self._thumbs.append(s.copy(max(0, (s.width() - 140) // 2), max(0, (s.height() - 100) // 2), min(140, s.width()), min(100, s.height())))

        self._clock = QElapsedTimer()
        self._timer = _make_timer(self, self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def select_index(self, new_idx: int) -> None:
        new_idx = max(0, min(len(self._photos) - 1, int(new_idx)))
        if new_idx == self._idx:
            return
        self._prev_idx = self._idx
        self._idx = new_idx
        self._xfade.snap(0.0)
        self._xfade.set_target(1.0)
        self._strip_center.set_target(float(new_idx))
        for i, sp in enumerate(self._frame_expand):
            sp.set_target(1.0 if i == new_idx else 0.0)
        self._start()

    def step(self, delta: int) -> None:
        self.select_index(self._idx + delta)

    def wheelEvent(self, event) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy != 0:
            self.step(-1 if dy > 0 else 1)
            event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Left:
            self.step(-1)
            return
        if event.key() == Qt.Key.Key_Right:
            self.step(1)
            return
        super().keyPressEvent(event)

    def _strip_rects(self) -> list[QRectF]:
        base_w, base_h = 62.0, 56.0
        extra_w = 34.0
        gap = 5.0
        extra_gap = 12.0
        # Compute widths & cumulative positions relative to strip center
        widths = [base_w + sp.value * extra_w for sp in self._frame_expand]
        xs = [0.0] * len(self._photos)
        for i in range(1, len(self._photos)):
            eg = max(self._frame_expand[i - 1].value, self._frame_expand[i].value) * extra_gap
            xs[i] = xs[i - 1] + widths[i - 1] * 0.5 + widths[i] * 0.5 + gap + eg

        c_pos = self._strip_center.value
        i0 = max(0, min(len(xs) - 1, int(math.floor(c_pos))))
        i1 = max(0, min(len(xs) - 1, i0 + 1))
        frac = c_pos - i0
        anchor_x = xs[i0] + (xs[i1] - xs[i0]) * frac
        mid_x = float(self.width()) * 0.5
        strip_y = float(self.height()) - 86.0
        return [
            QRectF(mid_x + (xs[i] - anchor_x) - widths[i] * 0.5, strip_y - self._frame_expand[i].value * 5.0, widths[i], base_h + self._frame_expand[i].value * 10.0)
            for i in range(len(self._photos))
        ]

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for i, r in enumerate(self._strip_rects()):
                if r.adjusted(-2, -6, 2, 6).contains(pos):
                    self.select_index(i)
                    return
            # Left/right half of stage steps prev/next
            if pos.y() < self.height() - 104:
                self.step(-1 if pos.x() < self.width() * 0.5 else 1)

    def _tick(self) -> None:
        raw_dt = _consume_dt(self._clock)
        self._perf.tick(raw_dt)
        dt = raw_dt * _TIME_SCALE
        active = self._xfade.step(dt) | self._strip_center.step(dt)
        for sp in self._frame_expand:
            active |= sp.step(dt)
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        p.fillRect(self.rect(), QColor(tok.loupe_stage_bg if tok.is_dark else tok.stage_bg))

        # Main hero photo with smooth cross-dissolve
        stage = QRectF(36.0, 20.0, max(120.0, self.width() - 72.0), max(120.0, self.height() - 142.0))

        def _draw_fit(idx: int, alpha: float) -> None:
            if alpha <= 0.01:
                return
            pm = self._photos[idx]["pix"]
            asp = max(0.3, float(pm.width()) / max(1.0, float(pm.height())))
            if stage.width() / max(1.0, stage.height()) > asp:
                tw, th = stage.height() * asp, stage.height()
            else:
                tw, th = stage.width(), stage.width() / asp
            r = QRectF(stage.center().x() - tw * 0.5, stage.center().y() - th * 0.5, tw, th)
            clip = QPainterPath()
            clip.addRoundedRect(r, 10.0, 10.0)
            p.save()
            p.setOpacity(alpha)
            p.setClipPath(clip)
            p.drawPixmap(r, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
            p.restore()

        xf = max(0.0, min(1.0, self._xfade.value))
        if xf < 0.995:
            _draw_fit(self._prev_idx, 1.0 - xf * 0.85)
        _draw_fit(self._idx, xf)

        # Caption
        cur_item = self._photos[self._idx]
        f = QFont(self.font())
        f.setPointSize(10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(tok.text_primary))
        p.drawText(
            QRectF(0.0, self.height() - 116.0, float(self.width()), 20.0),
            int(Qt.AlignmentFlag.AlignCenter),
            f"{self._idx + 1} / {len(self._photos)}   ·   {cur_item['name']} ({cur_item['latin']})   ·   {cur_item['exif']}",
        )

        # Bottom magnetic centering filmstrip
        rects = self._strip_rects()
        for i, r in enumerate(rects):
            if r.right() < -10.0 or r.left() > self.width() + 10.0:
                continue
            ex = self._frame_expand[i].value
            clip = QPainterPath()
            clip.addRoundedRect(r, 6.0 + ex * 2.5, 6.0 + ex * 2.5)
            p.save()
            p.setOpacity(0.58 + 0.42 * ex)
            p.setClipPath(clip)
            pm = self._thumbs[i]
            p.drawPixmap(r, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
            p.restore()
            if ex > 0.15:
                bc = QColor(tok.primary)
                bc.setAlpha(int(round(ex * 255)))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(bc, 2.2))
                p.drawRoundedRect(r, 6.0 + ex * 2.5, 6.0 + ex * 2.5)

        p.end()
        self._perf.end(self._timer.isActive())


# ==============================================================================
# Scene 3: Hydraulic Spring Accordion Inspector Cards
# ==============================================================================

class SpringAccordionStage(QWidget):
    """True critically-damped height spring accordion replacing instant 0ms show/hide snap."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._perf = PerfMeter()
        self._sections = [
            {
                "title": "鸟种归类与目科",
                "badge": "普通翠鸟",
                "open": True,
                "t": Spring(1.0, stiffness=280.0, damping=28.0, eps_x=0.002, eps_v=0.01),
                "body_h": 92.0,
                "rows": [("中文名", "普通翠鸟 (Alcedo atthis)"), ("分类归属", "佛法僧目 · 翠鸟科"), ("名录标准", "郑作新第四版 · 已点亮")],
            },
            {
                "title": "观鸟点与拍摄时间",
                "badge": "野鸭湖湿地",
                "open": True,
                "t": Spring(1.0, stiffness=280.0, damping=28.0, eps_x=0.002, eps_v=0.01),
                "body_h": 92.0,
                "rows": [("观鸟地点", "北京 · 野鸭湖国家湿地公园"), ("GPS 坐标", "40.4182° N, 115.8394° E"), ("拍摄时间", "2026-12-18 07:42:19")],
            },
            {
                "title": "鸟类特征标签",
                "badge": "4 项已选",
                "open": False,
                "t": Spring(0.0, stiffness=280.0, damping=28.0, eps_x=0.002, eps_v=0.01),
                "body_h": 76.0,
                "rows": [("行为生态", "停栖 · 捕食"), ("羽态光影", "冬羽 · 眼神光")],
            },
            {
                "title": "相机参数与文件信息 (EXIF)",
                "badge": "600mm f/4",
                "open": False,
                "t": Spring(0.0, stiffness=280.0, damping=28.0, eps_x=0.002, eps_v=0.01),
                "body_h": 116.0,
                "rows": [("机身 / 镜头", "Sony A1 · FE 600mm F4 GM OSS"), ("曝光参数", "600mm · f/4.0 · 1/3200s · ISO 800"), ("对焦模式", "AF-C · 鸟眼实时追踪"), ("文件格式", "ARW + JPG（成对关联）")],
            },
        ]
        self._hover_sec = -1
        self._clock = QElapsedTimer()
        self._timer = _make_timer(self, self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def toggle_section(self, idx: int) -> None:
        s = self._sections[idx]
        s["open"] = not s["open"]
        s["t"].set_target(1.0 if s["open"] else 0.0)
        self._start()

    def set_all(self, opened: bool) -> None:
        for s in self._sections:
            s["open"] = opened
            s["t"].set_target(1.0 if opened else 0.0)
        self._start()

    def _header_rects(self) -> list[tuple[QRectF, QRectF]]:
        card_w = min(460.0, max(320.0, float(self.width()) - 80.0))
        x = (float(self.width()) - card_w) * 0.5
        y = 28.0
        out: list[tuple[QRectF, QRectF]] = []
        for s in self._sections:
            hdr_h = 44.0
            cur_body = s["body_h"] * max(0.0, min(1.0, s["t"].value))
            card_r = QRectF(x, y, card_w, hdr_h + cur_body)
            hdr_r = QRectF(x, y, card_w, hdr_h)
            out.append((card_r, hdr_r))
            y += card_r.height() + 12.0
        return out

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        for i, (_cr, hr) in enumerate(self._header_rects()):
            if hr.contains(pos):
                hit = i
                break
        if hit != self._hover_sec:
            self._hover_sec = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for i, (_cr, hr) in enumerate(self._header_rects()):
                if hr.contains(pos):
                    self.toggle_section(i)
                    return

    def _tick(self) -> None:
        raw_dt = _consume_dt(self._clock)
        self._perf.tick(raw_dt)
        dt = raw_dt * _TIME_SCALE
        active = False
        for s in self._sections:
            active |= s["t"].step(dt)
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(tok.stage_bg))

        f_hdr = QFont(self.font())
        f_hdr.setPointSize(10)
        f_hdr.setBold(True)
        f_body = QFont(self.font())
        f_body.setPointSize(9)

        for i, (s, (card_r, hdr_r)) in enumerate(zip(self._sections, self._header_rects())):
            t = max(0.0, min(1.0, s["t"].value))
            clip = QPainterPath()
            clip.addRoundedRect(card_r, 12.0, 12.0)
            p.save()
            p.setClipPath(clip)
            p.fillPath(clip, QColor(tok.card_bg))

            if i == self._hover_sec:
                p.fillRect(hdr_r, QColor(tok.control_hover_bg))

            # Smooth rotating chevron arrow (0 deg -> 90 deg)
            p.save()
            p.translate(hdr_r.left() + 20.0, hdr_r.center().y())
            p.rotate(t * 90.0)
            p.setPen(QPen(QColor(tok.primary if t > 0.5 else tok.text_muted), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(-2.5, -4.5), QPointF(2.5, 0.0))
            p.drawLine(QPointF(2.5, 0.0), QPointF(-2.5, 4.5))
            p.restore()

            p.setFont(f_hdr)
            p.setPen(QColor(tok.text_primary))
            p.drawText(QRectF(hdr_r.left() + 34.0, hdr_r.top(), hdr_r.width() - 130.0, hdr_r.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), s["title"])

            # Right summary pill fades cleanly as section opens
            p.setFont(f_body)
            p.setPen(QColor(tok.text_muted))
            p.drawText(QRectF(hdr_r.right() - 120.0, hdr_r.top(), 106.0, hdr_r.height()), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), s["badge"])

            # Content rows gently glide up 6px + fade in
            if t > 0.02:
                p.save()
                p.setOpacity(min(1.0, t * 1.15))
                p.setPen(QPen(QColor(tok.border_subtle), 1.0))
                p.drawLine(QPointF(card_r.left() + 14.0, hdr_r.bottom()), QPointF(card_r.right() - 14.0, hdr_r.bottom()))
                y_off = (1.0 - t) * -6.0
                for ri, (k, v) in enumerate(s["rows"]):
                    ry = hdr_r.bottom() + 10.0 + ri * 25.0 + y_off
                    p.setFont(f_body)
                    p.setPen(QColor(tok.text_muted))
                    p.drawText(QRectF(card_r.left() + 18.0, ry, 90.0, 20.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), k)
                    p.setPen(QColor(tok.text_primary))
                    p.drawText(QRectF(card_r.left() + 110.0, ry, card_r.width() - 128.0, 20.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), v)
                p.restore()

            p.restore()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(tok.border_card), 1.0))
            p.drawRoundedRect(card_r, 12.0, 12.0)

        p.end()
        self._perf.end(self._timer.isActive())


# ==============================================================================
# Scene 4: Raycast / Linear Fluid Command Island (Spring Entrance + Mercury Highlight)
# ==============================================================================

class FluidCommandIslandStage(QWidget):
    """Raycast/Linear-grade Ctrl+K Command Island: spring scale entrance + gliding row selection pill."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._perf = PerfMeter()
        self._commands = [
            ("普通翠鸟 · Alcedo atthis", "鸟种直达 · 14 张照片", "Enter"),
            ("野鸭湖国家湿地公园", "观鸟点 · 426 张照片", "G L"),
            ("快速曝光与暗部提亮", "单图看图辅助工具", "L"),
            ("双图同步对比选片", "支持连拍数毛联动", "C"),
            ("跨片复制元数据（鸟种/地点/标签）", "支持 Ctrl+Z 撤销", "Ctrl+Shift+C"),
            ("按鸟种分类（目 · 科）排序", "当前视图即时重排", "S"),
            ("扫描并清理缺失原文件记录", "自动保护未挂载外置盘", "Shift+Del"),
        ]
        self._active = 0
        self._open_t = Spring(1.0, stiffness=330.0, damping=28.0, eps_x=0.002, eps_v=0.01)
        self._pill_y = Spring(0.0, stiffness=420.0, damping=33.0, eps_x=0.1, eps_v=0.4)
        self._clock = QElapsedTimer()
        self._timer = _make_timer(self, self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def replay_open(self) -> None:
        self._open_t.snap(0.0)
        self._open_t.set_target(1.0)
        self._start()

    def set_active_row(self, row: int) -> None:
        row = max(0, min(len(self._commands) - 1, row))
        if row != self._active:
            self._active = row
            self._pill_y.set_target(float(row * 44))
            self._start()

    def _card_rect(self) -> QRectF:
        cw = min(560.0, max(380.0, float(self.width()) - 100.0))
        ch = 58.0 + len(self._commands) * 44.0 + 36.0
        return QRectF((self.width() - cw) * 0.5, max(24.0, (self.height() - ch) * 0.44), cw, ch)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        cr = self._card_rect()
        ly = event.position().y() - (cr.top() + 58.0)
        if cr.left() + 8 <= event.position().x() <= cr.right() - 8 and 0 <= ly < len(self._commands) * 44:
            self.set_active_row(int(ly // 44))
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Up:
            self.set_active_row((self._active - 1) % len(self._commands))
            return
        if event.key() == Qt.Key.Key_Down:
            self.set_active_row((self._active + 1) % len(self._commands))
            return
        if event.key() == Qt.Key.Key_Space:
            self.replay_open()
            return
        super().keyPressEvent(event)

    def _tick(self) -> None:
        raw_dt = _consume_dt(self._clock)
        self._perf.tick(raw_dt)
        dt = raw_dt * _TIME_SCALE
        active = self._open_t.step(dt) | self._pill_y.step(dt)
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(tok.stage_bg))

        t = max(0.0, min(1.0, self._open_t.value))
        scrim = QColor(10, 14, 18, int(round(t * (95 if tok.is_dark else 32))))
        p.fillRect(self.rect(), scrim)

        cr = self._card_rect()
        sc = 0.935 + 0.065 * t
        dy = (1.0 - t) * 14.0

        p.save()
        p.setOpacity(min(1.0, t * 1.25))
        p.translate(cr.center().x(), cr.center().y() + dy)
        p.scale(sc, sc)
        p.translate(-cr.center().x(), -cr.center().y())

        # Diffused shadow + crisp popup card
        for spread, alpha in ((14, 12), (7, 20), (3, 28)):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, alpha if not tok.is_dark else int(alpha * 1.6)))
            p.drawRoundedRect(cr.adjusted(-spread * 0.4, spread * 0.25, spread * 0.4, spread * 0.8), 16.0 + spread * 0.2, 16.0 + spread * 0.2)

        p.setBrush(QColor(tok.popup_bg))
        p.setPen(QPen(QColor(tok.border_card), 1.1))
        p.drawRoundedRect(cr, 16.0, 16.0)

        # Top search row
        f_srch = QFont(self.font())
        f_srch.setPointSize(11)
        p.setFont(f_srch)
        p.setPen(QColor(tok.text_muted))
        p.drawText(QRectF(cr.left() + 20.0, cr.top() + 8.0, cr.width() - 90.0, 42.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), "搜索命令、鸟种拼音、观鸟点或相册...")
        p.setPen(QPen(QColor(tok.border_subtle), 1.0))
        p.drawLine(QPointF(cr.left() + 14.0, cr.top() + 52.0), QPointF(cr.right() - 14.0, cr.top() + 52.0))

        # Mercury-gliding active row highlight pill
        list_top = cr.top() + 58.0
        pr = QRectF(cr.left() + 10.0, list_top + self._pill_y.value + 2.0, cr.width() - 20.0, 40.0)
        p.setBrush(QColor(tok.primary_container))
        p.setPen(QPen(QColor(tok.primary_border), 1.0))
        p.drawRoundedRect(pr, 10.0, 10.0)

        # Command rows
        f_t = QFont(self.font())
        f_t.setPointSize(10)
        f_t.setBold(True)
        f_s = QFont(self.font())
        f_s.setPointSize(8)
        f_k = QFont("Consolas", 8)
        for i, (title, sub, key) in enumerate(self._commands):
            ry = list_top + i * 44.0
            is_cur = i == self._active
            p.setFont(f_t)
            p.setPen(QColor(tok.on_primary_container if is_cur else tok.text_primary))
            p.drawText(QRectF(cr.left() + 22.0, ry + 5.0, cr.width() - 130.0, 19.0), int(Qt.AlignmentFlag.AlignLeft), title)
            p.setFont(f_s)
            p.setPen(QColor(tok.text_secondary))
            p.drawText(QRectF(cr.left() + 22.0, ry + 23.0, cr.width() - 130.0, 15.0), int(Qt.AlignmentFlag.AlignLeft), sub)
            # Keycap hint
            kr = QRectF(cr.right() - 96.0, ry + 11.0, 74.0, 22.0)
            p.setBrush(QColor(tok.card_bg))
            p.setPen(QPen(QColor(tok.border_subtle), 1.0))
            p.drawRoundedRect(kr, 6.0, 6.0)
            p.setFont(f_k)
            p.setPen(QColor(tok.text_muted))
            p.drawText(kr, int(Qt.AlignmentFlag.AlignCenter), key)

        # Footer hint
        p.setFont(f_s)
        p.setPen(QColor(tok.text_muted))
        p.drawText(QRectF(cr.left() + 18.0, cr.bottom() - 28.0, cr.width() - 36.0, 20.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), "↑ ↓ 键盘或鼠标划过体验液态滑移高亮   ·   按 Space 重播弹簧入场")
        p.restore()
        p.end()
        self._perf.end(self._timer.isActive())


# ==============================================================================
# Scene 5: Arc / Linear Gliding Sidebar Rail
# ==============================================================================

class FluidNavRailStage(QWidget):
    """Arc/Linear-grade sidebar navigation: continuous sliding hover plate + elastic left accent bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self._perf = PerfMeter()
        self._rows = [
            ("全部照片", "1,248"),
            ("未归类鸟片", "36"),
            ("2026-12 · 野鸭湖湿地", "184"),
            ("2026-11 · 奥林匹克森林公园", "216"),
            ("佛法僧目 · 翠鸟科", "64"),
            ("雀形目 · 鹟科", "186"),
            ("个人相册 · 年度精选", "48"),
            ("个人相册 · 冬候鸟特辑", "92"),
        ]
        self._active = 2
        self._hover = -1
        self._act_y = Spring(2.0 * 40.0, stiffness=340.0, damping=29.0, eps_x=0.1, eps_v=0.4)
        self._hov_y = Spring(2.0 * 40.0, stiffness=460.0, damping=36.0, eps_x=0.1, eps_v=0.4)
        self._hov_op = Spring(0.0, stiffness=320.0, damping=28.0, eps_x=0.005, eps_v=0.02)
        self._clock = QElapsedTimer()
        self._timer = _make_timer(self, self._tick)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def _rail_rect(self) -> QRectF:
        rw = 310.0
        rh = len(self._rows) * 40.0 + 28.0
        return QRectF((self.width() - rw) * 0.5, max(24.0, (self.height() - rh) * 0.45), rw, rh)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        rr = self._rail_rect()
        ly = event.position().y() - (rr.top() + 14.0)
        if rr.left() + 8 <= event.position().x() <= rr.right() - 8 and 0 <= ly < len(self._rows) * 40:
            idx = int(ly // 40)
            if idx != self._hover:
                if self._hover < 0:
                    self._hov_y.snap(float(idx * 40))
                else:
                    self._hov_y.set_target(float(idx * 40))
                self._hover = idx
                self._hov_op.set_target(1.0)
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self._start()
        elif self._hover >= 0:
            self._hover = -1
            self._hov_op.set_target(0.0)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._start()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self._hov_op.set_target(0.0)
        self._start()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._hover >= 0:
            self._active = self._hover
            self._act_y.set_target(float(self._active * 40))
            self._start()

    def _tick(self) -> None:
        raw_dt = _consume_dt(self._clock)
        self._perf.tick(raw_dt)
        dt = raw_dt * _TIME_SCALE
        active = self._act_y.step(dt) | self._hov_y.step(dt) | self._hov_op.step(dt)
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        self._perf.begin()
        tok = get_active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(tok.stage_bg))

        rr = self._rail_rect()
        p.setBrush(QColor(tok.chrome_bg))
        p.setPen(QPen(QColor(tok.border_card), 1.0))
        p.drawRoundedRect(rr, 14.0, 14.0)

        top_y = rr.top() + 14.0

        # Continuous gliding hover plate
        if self._hov_op.value > 0.01:
            p.save()
            p.setOpacity(self._hov_op.value)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(tok.control_hover_bg))
            p.drawRoundedRect(QRectF(rr.left() + 10.0, top_y + self._hov_y.value + 3.0, rr.width() - 20.0, 34.0), 9.0, 9.0)
            p.restore()

        # Elastic active pill + stretchable left accent bar
        act_r = QRectF(rr.left() + 10.0, top_y + self._act_y.value + 3.0, rr.width() - 20.0, 34.0)
        p.setBrush(QColor(tok.primary_container))
        p.setPen(QPen(QColor(tok.primary_border), 1.0))
        p.drawRoundedRect(act_r, 9.0, 9.0)

        stretch = min(14.0, abs(self._act_y.velocity) * 0.016)
        bar_h = 16.0 + stretch
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(tok.primary))
        p.drawRoundedRect(QRectF(rr.left() + 14.0, act_r.center().y() - bar_h * 0.5, 3.2, bar_h), 1.6, 1.6)

        f = QFont(self.font())
        f.setPointSize(9)
        f_cnt = QFont("Consolas", 8)
        for i, (label, cnt) in enumerate(self._rows):
            ry = top_y + i * 40.0
            is_cur = i == self._active
            f.setBold(is_cur)
            p.setFont(f)
            p.setPen(QColor(tok.on_primary_container if is_cur else tok.text_primary))
            p.drawText(QRectF(rr.left() + 26.0, ry, rr.width() - 90.0, 40.0), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label)
            p.setFont(f_cnt)
            p.setPen(QColor(tok.primary if is_cur else tok.text_muted))
            p.drawText(QRectF(rr.right() - 68.0, ry, 48.0, 40.0), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), cnt)

        p.end()
        self._perf.end(self._timer.isActive())


# ==============================================================================
# Clean Studio Sandbox Window
# ==============================================================================

class MotionStudioWindow(QMainWindow):
    """Spacious full-stage showcase for 5 tactile, Apple/Raycast-caliber high-FPS motion interactions."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("鸟羽集 · 物理交互动效实验室（高帧率重制版）")
        self.resize(1280, 820)
        self.setMinimumSize(1020, 680)
        self._skin = "nordic"
        self._mode = "light"
        self._photos = load_demo_photos(24)
        self._picks: list[tuple[str, QCheckBox]] = []

        self._build_ui()
        self._apply_theme(self._skin, self._mode)
        _PERF_HOOKS.append(self._on_perf)

    def _build_ui(self) -> None:
        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(10)
        self.setCentralWidget(root)

        # ---- Top Minimal Studio Bar ----
        hdr = QFrame()
        hdr.setObjectName("InspectorCard")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 8, 14, 8)
        hl.setSpacing(10)

        self._logo = QLabel()
        self._logo.setFixedSize(28, 28)
        self._logo.setPixmap(render_brand_logo_pixmap(28))
        hl.addWidget(self._logo)

        title = QLabel("鸟羽集 · 物理动效实验室")
        title.setStyleSheet("font-size: 14px; font-weight: 700; background: transparent;")
        hl.addWidget(title)
        hl.addStretch(1)

        self._lbl_perf = QLabel("待命 · 0% CPU")
        self._lbl_perf.setObjectName("MutedHintLabel")
        hl.addWidget(self._lbl_perf)

        self._spd_btns: dict[float, QPushButton] = {}
        for sc, lbl in ((1.0, "1.0× 标准"), (0.45, "0.45× 慢镜")):
            b = QPushButton(lbl)
            b.setObjectName("ThemeChoiceBtn")
            b.setCheckable(True)
            b.setChecked(sc == 1.0)
            b.clicked.connect(lambda _c=False, s=sc: self._set_speed(s))
            self._spd_btns[sc] = b
            hl.addWidget(b)

        self._theme_btns: dict[tuple[str, str], QPushButton] = {}
        for sk, md in THEME_CYCLE_ORDER:
            tb = QPushButton(get_theme_display_name(sk, md).split("·")[0].strip())
            tb.setObjectName("ThemeChoiceBtn")
            tb.setCheckable(True)
            tb.setChecked((sk, md) == (self._skin, self._mode))
            tb.clicked.connect(lambda _c=False, s=sk, m=md: self._apply_theme(s, m))
            self._theme_btns[(sk, md)] = tb
            hl.addWidget(tb)

        v.addWidget(hdr)

        # ---- Main Split: Left Scene Selector + Full-Size Interactive Stage ----
        body = QHBoxLayout()
        body.setSpacing(12)

        nav_card = QFrame()
        nav_card.setObjectName("InspectorCard")
        nav_card.setFixedWidth(256)
        nl = QVBoxLayout(nav_card)
        nl.setContentsMargins(10, 12, 10, 12)
        nl.setSpacing(6)

        nl_hdr = QLabel("5 项核心物理交互（逐项大舞台实测）")
        nl_hdr.setObjectName("MutedHintLabel")
        nl.addWidget(nl_hdr)

        self._stack = QStackedWidget()
        self._scene_btns: list[QPushButton] = []

        scenes = [
            ("1 · 惯性照片墙 & 无缝放大", "滚轮惯性 / 橡皮筋 / 滑移悬停 / 框选 / 双击无缝绽放", self._build_scene_wall()),
            ("2 · 居中磁吸胶片带", "macOS Photos 级居中扩幅 + 邻帧平滑让位", self._build_scene_filmstrip()),
            ("3 · 液压阻尼手风琴", "侧栏卡片弹簧高度展开折叠，零闪切跳变", self._build_scene_accordion()),
            ("4 · 液态命令浮岛", "Raycast 级 Ctrl+K 弹出 + 上下键液态滑移条", self._build_scene_command()),
            ("5 · 丝滑侧栏导航轨", "Arc / Linear 级共享悬停背板 + 弹性指示条", self._build_scene_nav()),
        ]

        for idx, (stitle, sdesc, page) in enumerate(scenes):
            row_box = QFrame()
            row_box.setObjectName("SubtleSceneRow")
            rl = QVBoxLayout(row_box)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(2)

            b = QPushButton(stitle)
            b.setObjectName("SubtleActionBtn")
            b.setCheckable(True)
            b.setChecked(idx == 0)
            b.setStyleSheet("text-align: left; font-weight: 600; padding: 8px 10px;")
            b.clicked.connect(lambda _c=False, i=idx: self._switch_scene(i))
            self._scene_btns.append(b)
            rl.addWidget(b)

            d_row = QHBoxLayout()
            d_row.setContentsMargins(6, 0, 4, 4)
            dl = QLabel(sdesc)
            dl.setObjectName("MutedHintLabel")
            dl.setWordWrap(True)
            chk = QCheckBox("保留")
            chk.stateChanged.connect(self._update_summary)
            self._picks.append((stitle, chk))
            d_row.addWidget(dl, 1)
            d_row.addWidget(chk, 0, Qt.AlignmentFlag.AlignTop)
            rl.addLayout(d_row)

            nl.addWidget(row_box)
            self._stack.addWidget(page)

        nl.addStretch(1)
        self._lbl_summary = QLabel("勾选满意项可直接汇总")
        self._lbl_summary.setObjectName("MutedHintLabel")
        self._lbl_summary.setWordWrap(True)
        nl.addWidget(self._lbl_summary)

        body.addWidget(nav_card)
        body.addWidget(self._stack, 1)
        v.addLayout(body, 1)

    def _build_scene_wall(self) -> QWidget:
        w = QFrame()
        w.setObjectName("InspectorCard")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        hint = QLabel("操作：拨滚轮体验惯性 & 触底回弹 · 鼠标扫过看滑移悬停 · 空白处拖拽框选 · 双击任意照片原地无缝放大（Esc/单击飞回）")
        hint.setObjectName("MutedHintLabel")
        bar.addWidget(hint, 1)
        lbl_sz = QLabel("缩略图尺寸:")
        lbl_sz.setObjectName("MutedHintLabel")
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(140, 270)
        sl.setValue(196)
        sl.setFixedWidth(130)
        bar.addWidget(lbl_sz)
        bar.addWidget(sl)
        lay.addLayout(bar)

        self._wall = SmoothPhotoWallStage(self._photos)
        sl.valueChanged.connect(self._wall.set_target_thumb_size)
        lay.addWidget(self._wall, 1)
        return w

    def _build_scene_filmstrip(self) -> QWidget:
        w = QFrame()
        w.setObjectName("InspectorCard")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        hint = QLabel("操作：点击底部任意胶片、按键盘 ← / → 或拨滚轮，感受选中帧丝滑居中放大 + 邻帧自动让位")
        hint.setObjectName("MutedHintLabel")
        bar.addWidget(hint, 1)
        self._film = MagneticFilmstripStage(self._photos)
        b_prev = QPushButton("← 上一张")
        b_prev.setObjectName("SubtleActionBtn")
        b_prev.clicked.connect(lambda: self._film.step(-1))
        b_next = QPushButton("下一张 →")
        b_next.setObjectName("SubtleActionBtn")
        b_next.clicked.connect(lambda: self._film.step(1))
        bar.addWidget(b_prev)
        bar.addWidget(b_next)
        lay.addLayout(bar)
        lay.addWidget(self._film, 1)
        return w

    def _build_scene_accordion(self) -> QWidget:
        w = QFrame()
        w.setObjectName("InspectorCard")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        hint = QLabel("操作：点击任意卡片标题栏体验液压阻尼展开/收起，替代原有 0ms 生硬跳闪")
        hint.setObjectName("MutedHintLabel")
        bar.addWidget(hint, 1)
        self._acc = SpringAccordionStage()
        b_open = QPushButton("全部展开")
        b_open.setObjectName("SubtleActionBtn")
        b_open.clicked.connect(lambda: self._acc.set_all(True))
        b_close = QPushButton("全部折叠")
        b_close.setObjectName("SubtleActionBtn")
        b_close.clicked.connect(lambda: self._acc.set_all(False))
        bar.addWidget(b_open)
        bar.addWidget(b_close)
        lay.addLayout(bar)
        lay.addWidget(self._acc, 1)
        return w

    def _build_scene_command(self) -> QWidget:
        w = QFrame()
        w.setObjectName("InspectorCard")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        hint = QLabel("操作：鼠标划过或按键盘 ↑ / ↓ 体验液态滑移高亮条；点击右侧按钮或按 Space 重播弹簧弹出")
        hint.setObjectName("MutedHintLabel")
        bar.addWidget(hint, 1)
        self._cmd = FluidCommandIslandStage()
        b_rep = QPushButton("重播 Ctrl+K 弹出")
        b_rep.setObjectName("PrimaryButton")
        b_rep.clicked.connect(self._cmd.replay_open)
        bar.addWidget(b_rep)
        lay.addLayout(bar)
        lay.addWidget(self._cmd, 1)
        return w

    def _build_scene_nav(self) -> QWidget:
        w = QFrame()
        w.setObjectName("InspectorCard")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        hint = QLabel("操作：鼠标在左侧目录项之间快速上下移动，点击切换选中项，感受连续悬停背板与弹性左侧指示竖条")
        hint.setObjectName("MutedHintLabel")
        lay.addWidget(hint)
        self._nav = FluidNavRailStage()
        lay.addWidget(self._nav, 1)
        return w

    def _switch_scene(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)
        for i, b in enumerate(self._scene_btns):
            b.setChecked(i == idx)
        cur = self._stack.currentWidget()
        if cur is not None:
            cur.setFocus()
        if idx == 3:
            self._cmd.replay_open()

    def _set_speed(self, scale: float) -> None:
        global _TIME_SCALE
        _TIME_SCALE = float(scale)
        for sc, b in self._spd_btns.items():
            b.setChecked(abs(sc - scale) < 1e-6)

    def _on_perf(self, fps: float, paint_ms: float, active: bool) -> None:
        if active:
            self._lbl_perf.setText(f"{fps:.0f} FPS · {paint_ms:.2f} ms/帧")
        else:
            self._lbl_perf.setText(f"待命 0% CPU · 末帧 {paint_ms:.2f} ms")

    def _update_summary(self) -> None:
        picked = [name for name, c in self._picks if c.isChecked()]
        self._lbl_summary.setText(f"已选 {len(picked)} 项：" + "、".join(picked) if picked else "勾选满意项可直接汇总")

    def _apply_theme(self, skin: str, mode: str) -> None:
        self._skin = skin
        self._mode = mode
        apply_theme_to_app(QApplication.instance(), skin=skin, mode=mode)
        apply_window_theme_chrome(self)
        for key, b in self._theme_btns.items():
            b.setChecked(key == (skin, mode))
        self._logo.setPixmap(render_brand_logo_pixmap(28))
        self.update()
        for child in self.findChildren(QWidget):
            child.update()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._on_perf in _PERF_HOOKS:
            _PERF_HOOKS.remove(self._on_perf)
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bird Gallery Studio — High-FPS Physical Motion Studio")
    parser.add_argument("--screenshot", type=Path, default=None, help="Save screenshot and exit")
    args = parser.parse_args()

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("鸟羽集 · 物理动效实验室")
    win = MotionStudioWindow()
    win.show()

    if args.screenshot is not None:
        def _cap() -> None:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            win.grab().save(str(args.screenshot), "PNG")
            win.close()
            app.quit()
        QTimer.singleShot(250, _cap)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
