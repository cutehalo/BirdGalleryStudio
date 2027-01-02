"""High-craft 60–144fps PySide6 Motion UI Engine for Bird Gallery Studio (鸟羽集).

Performance-tuned, zero-dependency, 0%-idle-CPU UI motion primitives:
- Monitor-refresh-aware `Qt.TimerType.PreciseTimer` pacing (12ms on 60Hz to avoid VSync misses,
  7–10ms on 90–144Hz+ high-refresh displays) + nanosecond `QElapsedTimer` wall-clock `dt`.
- Surgical dirty-rect partial repaints (`update(dirty_rect)`) on sidebar, ripple & overlay widgets,
  plus `WA_OpaquePaintEvent` + pre-baked card pixmaps on `GridFlipOverlay` (zero double-repaint).
- Zero-cost idle state: every timer stops immediately once springs settle; toast fade uses a
  cached 1:1 DPR snapshot instead of software `QGraphicsOpacityEffect` offscreen thrashing.

Included effects:
  1. SpringSegmentedCapsuleFrame   — sprung sliding pill + mid-flight stretch + hover glow
  2. install_tactile_button_motion — diagonal porcelain sheen sweep + radial click ripple
  3. SidebarRowBloomController     — Arc/Linear fluid nav rail (gliding hover plate + velocity-stretching
                                     left accent pill + row ink-wash bloom + leading icon micro-spring)
  4. DynamicFloatingToast          — spring rise-in, width morphing, lightweight status dot & shimmer bar
  5. GridFlipOverlay               — opaque pre-baked FLIP spatial reflow on grid delete & burst expand/collapse (~240ms)
  6. RippleGridDelegate            — dirty-rect diagonal staggered card ripple entrance for Field Guide & Regional map (<270ms)
  7. SpringAccordionController     — critically-damped hydraulic height accordion + smooth rotating chevron
"""

from __future__ import annotations

import math

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from bird_gallery.gui.liquid_glass import LiquidGlassBackdropFrame


# ==============================================================================
# Core Damped Spring Physics & Frame-Paced Precise Clock
# ==============================================================================

class SpringValue:
    """Critically/under-damped spring integrator (2x sub-stepped, wall-clock dt driven)."""

    __slots__ = ("value", "target", "velocity", "stiffness", "damping")

    def __init__(self, initial: float = 0.0, *, stiffness: float = 360.0, damping: float = 28.0) -> None:
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = float(stiffness)
        self.damping = float(damping)

    def set_target(self, target: float) -> None:
        self.target = float(target)

    def snap(self, value: float) -> None:
        self.value = float(value)
        self.target = float(value)
        self.velocity = 0.0

    @property
    def is_settled(self) -> bool:
        return abs(self.target - self.value) < 0.05 and abs(self.velocity) < 0.25

    def step(self, dt: float = 0.016) -> bool:
        if self.is_settled:
            self.value = self.target
            self.velocity = 0.0
            return False
        # Real-time dt up to 34ms with adaptive sub-stepping keeps springs unconditionally stable & jitter-free
        clamped = max(0.001, min(0.034, float(dt)))
        sub_steps = max(2, min(6, int(math.ceil(clamped / 0.008))))
        sub = clamped / float(sub_steps)
        for _ in range(sub_steps):
            force = self.stiffness * (self.target - self.value)
            drag = -self.damping * self.velocity
            self.velocity += (force + drag) * sub
            self.value += self.velocity * sub
        if self.is_settled:
            self.value = self.target
            self.velocity = 0.0
        return True


def get_target_frame_interval_ms(widget: QWidget | None = None) -> int:
    """Return optimal PreciseTimer interval (ms) matched to the active display refresh rate.

    - 135Hz+ displays -> 7ms (~140fps)
    - 105-134Hz displays -> 8ms (~120fps)
    - 80-104Hz displays -> 10ms (~100fps)
    - 60-79Hz displays -> 12ms (stays safely below 16.67ms VSync to prevent 30fps frame-drop judder)
    """
    hz = 60.0
    try:
        screen = widget.screen() if (widget is not None and hasattr(widget, "screen")) else None
        if screen is None:
            app = QApplication.instance()
            if app is not None:
                screen = app.primaryScreen()
        if screen is not None:
            rr = float(screen.refreshRate() or 60.0)
            if 30.0 <= rr <= 360.0:
                hz = rr
    except Exception:
        hz = 60.0

    if hz >= 135.0:
        return 7
    if hz >= 105.0:
        return 8
    if hz >= 80.0:
        return 10
    return 12


def sync_timer_to_screen(timer: QTimer, widget: QWidget | None = None) -> int:
    """Update *timer* interval in-place to match the widget's current screen refresh rate."""
    iv = get_target_frame_interval_ms(widget)
    if timer.interval() != iv:
        timer.setInterval(iv)
    return iv


def _make_precise_timer(parent: QObject, callback, interval_ms: int | None = None) -> QTimer:
    """Create a Windows/macOS high-precision animation timer synced to monitor refresh rate."""
    t = QTimer(parent)
    t.setTimerType(Qt.TimerType.PreciseTimer)
    widget = parent if isinstance(parent, QWidget) else None
    t.setInterval(int(interval_ms) if interval_ms is not None else get_target_frame_interval_ms(widget))
    t.timeout.connect(callback)
    return t


def _consume_dt(clock: QElapsedTimer, *, max_dt: float = 0.034) -> float:
    if not clock.isValid():
        clock.start()
        return 0.012
    ns = clock.nsecsElapsed()
    clock.restart()
    return max(0.001, min(max_dt, ns * 1e-9))


def _blend_qcolor(c1: QColor, c2: QColor, t: float) -> QColor:
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * k)),
    )


# ==============================================================================
# Effect 1: Spring Sliding Segmented Capsule (for Top Mode Switcher)
# ==============================================================================

class SpringSegmentedCapsuleFrame(LiquidGlassBackdropFrame):
    """Drop-in SegmentedCapsule container painting a 60fps spring-sliding active pill beneath child buttons."""

    def __init__(self, parent: QWidget | None = None, *, radius: float = 14.0) -> None:
        super().__init__(parent, variant="capsule", radius=radius, track_hover=True)
        self._segment_buttons: list[QAbstractButton] = []
        self._pill_x = SpringValue(0.0, stiffness=270.0, damping=27.0)
        self._pill_w = SpringValue(0.0, stiffness=270.0, damping=27.0)
        self._initialized = False
        self._first_tick_pending = False
        self._hover_cursor: QPointF | None = None
        self._clock = QElapsedTimer()
        self.setMouseTracking(True)

        self._anim_timer = _make_precise_timer(self, self._tick)

    def bind_segment_buttons(self, buttons: list[QAbstractButton]) -> None:
        self._segment_buttons = list(buttons)
        for btn in self._segment_buttons:
            btn.toggled.connect(self._on_button_toggled)
            btn.installEventFilter(self)
        QTimer.singleShot(0, self.sync_active_pill_immediate)

    def sync_active_pill_immediate(self) -> None:
        rect = self._active_button_rect()
        if rect is not None and rect.width() > 4:
            self._pill_x.snap(float(rect.x()))
            self._pill_w.snap(float(rect.width()))
            self._initialized = True
            self.update()

    def _active_button_rect(self) -> QRect | None:
        for btn in self._segment_buttons:
            if btn.isChecked() and btn.isVisible():
                return btn.geometry()
        return None

    def _on_button_toggled(self, checked: bool) -> None:
        if not checked:
            return
        rect = self._active_button_rect()
        if rect is None or rect.width() <= 4:
            return
        if not self._initialized:
            self._pill_x.snap(float(rect.x()))
            self._pill_w.snap(float(rect.width()))
            self._initialized = True
        else:
            self._pill_x.set_target(float(rect.x()))
            self._pill_w.set_target(float(rect.width()))
            self._first_tick_pending = True
            if not self._anim_timer.isActive():
                sync_timer_to_screen(self._anim_timer, self)
                self._clock.start()
                self._anim_timer.start()
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.sync_active_pill_immediate()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        try:
            if watched in self._segment_buttons:
                et = event.type()
                if et == QEvent.Type.MouseMove and hasattr(event, "position"):
                    pt = watched.mapTo(self, event.position().toPoint())
                    if self._hover_cursor is None or (abs(pt.x() - self._hover_cursor.x()) + abs(pt.y() - self._hover_cursor.y())) >= 2:
                        self._hover_cursor = QPointF(pt)
                        self.update()
                elif et == QEvent.Type.Leave:
                    if self._hover_cursor is not None:
                        self._hover_cursor = None
                        self.update()
                elif et == QEvent.Type.Resize:
                    if not self._anim_timer.isActive():
                        self.sync_active_pill_immediate()
        except RuntimeError:
            return False
        return super().eventFilter(watched, event)

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        if self._first_tick_pending:
            self._first_tick_pending = False
            # If the synchronous view-switch handler blocked the click turn, start smoothly instead of jumping
            dt = min(dt, 0.014)
        a = self._pill_x.step(dt)
        b = self._pill_w.step(dt)
        if not (a or b):
            self._anim_timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)

        from bird_gallery.gui.theme import get_active_theme, get_active_ui_style

        tok = get_active_theme()
        prof = get_active_ui_style()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._hover_cursor is not None:
            clip = QPainterPath()
            r_cap = min(float(tok.radius_capsule), self.height() / 2.0)
            clip.addRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), r_cap, r_cap)
            p.save()
            p.setClipPath(clip)
            rg = QRadialGradient(self._hover_cursor, 64.0)
            glow = QColor(tok.primary)
            glow.setAlpha(34 if tok.is_dark else 24)
            rg.setColorAt(0.0, glow)
            rg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(self.rect(), rg)
            p.restore()

        active_rect = self._active_button_rect()
        if active_rect is not None and active_rect.width() > 4:
            if not self._initialized:
                self._pill_x.snap(float(active_rect.x()))
                self._pill_w.snap(float(active_rect.width()))
                self._initialized = True

            stretch = min(9.0, abs(self._pill_x.velocity) * 0.010)
            px = max(3.0, self._pill_x.value - stretch * 0.5)
            pw = min(float(self.width() - 6), self._pill_w.value + stretch)
            pill_rect = QRectF(px, float(active_rect.y()), pw, float(active_rect.height()))
            pr = min(float(tok.radius_segment), pill_rect.height() / 2.0)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 56 if tok.is_dark else 24))
            p.drawRoundedRect(pill_rect.translated(0.0, 1.2), pr, pr)

            use_float = prof.segment_active_style == "floating_pill" or prof.preset_id != "classic"
            grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
            if use_float:
                if tok.is_dark:
                    grad.setColorAt(0.0, _blend_qcolor(QColor(tok.card_hero_bg), QColor("#FFFFFF"), 0.14))
                    grad.setColorAt(1.0, _blend_qcolor(QColor(tok.card_bg), QColor(tok.primary), 0.12))
                else:
                    grad.setColorAt(0.0, QColor("#FFFFFF"))
                    grad.setColorAt(1.0, _blend_qcolor(QColor(tok.card_bg), QColor(tok.primary), 0.04))
                rim = QColor(255, 255, 255, 65 if tok.is_dark else 210)
            else:
                grad.setColorAt(0.0, QColor(tok.primary_container))
                grad.setColorAt(1.0, QColor(tok.primary_container))
                rim = QColor(tok.primary_border)

            p.setBrush(grad)
            p.setPen(QPen(rim, 1.0))
            p.drawRoundedRect(pill_rect, pr, pr)
        p.end()


# ==============================================================================
# Effect 2: Tactile Button Porcelain Specular Sweep & Click Ink Ripple Overlay
# ==============================================================================

class _ButtonMotionOverlay(QWidget):
    """Mouse-transparent overlay painting time-based diagonal hover sheen, click ink ripples & press response."""

    def __init__(self, button: QPushButton, *, primary: bool = False) -> None:
        super().__init__(button)
        self._btn = button
        self._primary = primary
        self._sweep_pos = -0.6
        self._sweeping = False
        self._press_flash = SpringValue(0.0, stiffness=240.0, damping=24.0)
        self._ripples: list[list[float]] = []  # [x, y, norm_r, alpha]
        self._clock = QElapsedTimer()

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setGeometry(button.rect())
        self.raise_()

        self._timer = _make_precise_timer(self, self._tick)
        button.installEventFilter(self)

    def _start(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self)
            self._clock.start()
            self._timer.start()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        try:
            if watched is self._btn:
                et = event.type()
                if et == QEvent.Type.Resize:
                    self.setGeometry(self._btn.rect())
                elif et == QEvent.Type.Enter and self._btn.isEnabled():
                    self._sweep_pos = -0.55
                    self._sweeping = True
                    self.raise_()
                    self._start()
                elif et == QEvent.Type.MouseButtonPress and self._btn.isEnabled():
                    if hasattr(event, "button") and event.button() == Qt.MouseButton.LeftButton:
                        pt = event.position() if hasattr(event, "position") else QPointF(self.rect().center())
                        if len(self._ripples) >= 2:
                            self._ripples.pop(0)
                        self._ripples.append([float(pt.x()), float(pt.y()), 0.0, 1.0])
                        self._press_flash.set_target(1.0)
                        self.raise_()
                        self._start()
                elif et in (QEvent.Type.MouseButtonRelease, QEvent.Type.Leave):
                    self._press_flash.set_target(0.0)
                    self._start()
        except RuntimeError:
            return False
        return False

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        active = self._press_flash.step(dt)
        if self._sweeping:
            self._sweep_pos += 2.1 * dt
            if self._sweep_pos > 1.65:
                self._sweeping = False
            else:
                active = True
        alive: list[list[float]] = []
        for rp in self._ripples:
            rp[2] += 2.3 * dt
            rp[3] = max(0.0, 1.0 - rp[2])
            if rp[3] > 0.01:
                alive.append(rp)
                active = True
        self._ripples = alive
        if not active:
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not (self._sweeping or self._ripples or self._press_flash.value > 0.01):
            return
        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        if rect.width() <= 2.0 or rect.height() <= 2.0:
            return

        rad = min(float(tok.radius_pill_btn if self._primary else tok.radius_btn), rect.height() / 2.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, rad, rad)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setClipPath(clip)

        if self._sweeping:
            sx = rect.width() * self._sweep_pos
            sw = rect.width() * 0.34
            sg = QLinearGradient(sx - sw, 0.0, sx + sw, rect.height())
            peak = 92 if self._primary else (76 if not tok.is_dark else 48)
            sg.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, peak))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(rect, sg)

        if self._press_flash.value > 0.01:
            pc = QColor(0, 0, 0, int(self._press_flash.value * (28 if self._primary else 18)))
            p.fillRect(rect, pc)

        if self._ripples:
            max_r = math.hypot(rect.width(), rect.height()) * 0.85
            for rx, ry, r_norm, alpha in self._ripples:
                rc = QColor("#FFFFFF") if self._primary else QColor(tok.primary)
                rc.setAlpha(int(alpha * (86 if self._primary else 54)))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rc)
                rad_cur = max(4.0, r_norm * max_r)
                p.drawEllipse(QPointF(rx, ry), rad_cur, rad_cur)
        p.end()


def install_tactile_button_motion(button: QPushButton, *, primary: bool = False) -> _ButtonMotionOverlay:
    """Attach non-invasive porcelain sheen sweep & click ripple motion onto any existing QPushButton."""
    existing = getattr(button, "_tactile_motion_overlay", None)
    if isinstance(existing, _ButtonMotionOverlay):
        return existing
    ov = _ButtonMotionOverlay(button, primary=primary)
    setattr(button, "_tactile_motion_overlay", ov)
    return ov


# ==============================================================================
# Effect 6: Dynamic Morphing FloatingToast (Zero-Idle-Timer & Zero-Effect-At-Rest)
# ==============================================================================

class _BreathingStatusDot(QWidget):
    """Lightweight 12x12 status orb (only animates during active progress mode to save CPU)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor("#10B981")
        self._phase = 0.0
        self._pulsing = False
        self.setFixedSize(12, 12)

    def set_tone(self, tone: str) -> None:
        self._pulsing = tone == "progress"
        if tone == "progress":
            self._color = QColor("#38BDF8")
        elif tone == "warn":
            self._color = QColor("#F59E0B")
        else:
            self._color = QColor("#10B981")
        self.update()

    def advance(self, dt: float) -> bool:
        if not self._pulsing:
            return False
        self._phase = (self._phase + 5.5 * dt) % math.tau
        self.update()
        return True

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        if self._pulsing:
            pulse = 0.5 + 0.5 * math.sin(self._phase)
            halo = QColor(self._color)
            halo.setAlpha(int(95 * (1.0 - pulse)))
            p.setBrush(halo)
            p.drawEllipse(QPointF(6.0, 6.0), 3.4 + 2.4 * pulse, 3.4 + 2.4 * pulse)
        p.setBrush(self._color)
        p.drawEllipse(QPointF(6.0, 6.0), 3.2, 3.2)
        p.end()


class DynamicFloatingToast(LiquidGlassBackdropFrame):
    """Dynamic Island-style bottom-center toast pill with spring rise-in, width morph, status orb & progress."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, variant="toast", radius=18.0)
        self.setObjectName("FloatingToast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 16, 8)
        lay.setSpacing(8)
        self._dot = _BreathingStatusDot(self)
        lay.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self._label = QLabel("")
        self._label.setObjectName("FloatingToastText")
        lay.addWidget(self._label)

        self._y_offset = SpringValue(14.0, stiffness=250.0, damping=26.0)
        self._morph_w = SpringValue(180.0, stiffness=240.0, damping=26.0)
        self._progress: float | None = None
        self._fading_out = False
        self._alpha_val = 0.0
        self._fade_snapshot: QPixmap | None = None
        self._sonner_history: list[tuple[str, float]] = []  # [(text, remaining_s)]
        self._sonner_ghosts: list[QWidget] = []
        self._clock = QElapsedTimer()

        self._motion_timer = _make_precise_timer(self, self._tick_motion)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

    def _sync_sonner_ghosts(self) -> None:
        from bird_gallery.gui.motion_preview_18 import is_effect_enabled
        from bird_gallery.gui.theme import get_active_theme

        parent = self.parentWidget()
        if parent is None or not is_effect_enabled("38_sonner_toast_stack") or not self.isVisible() or self._fading_out:
            for g in self._sonner_ghosts:
                g.setVisible(False)
            return
        tok = get_active_theme()
        while len(self._sonner_ghosts) < 2:
            g = QLabel(parent)
            g.setObjectName("SonnerGhostToast")
            g.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            g.setAlignment(Qt.AlignmentFlag.AlignCenter)
            g.setVisible(False)
            self._sonner_ghosts.append(g)

        for idx, g in enumerate(self._sonner_ghosts):
            if idx < len(self._sonner_history):
                txt, rem = self._sonner_history[idx]
                depth = idx + 1
                sc = 1.0 - depth * 0.055
                gw = max(120, int(round(self.width() * sc)))
                gh = max(28, int(round(self.height() * 0.90)))
                gx = self.x() + (self.width() - gw) // 2
                gy = max(48, self.y() - depth * 11 - 2)
                fade = min(1.0, rem * 1.4) * (0.86 if depth == 1 else 0.62)
                alpha_bg = int(round((238 if tok.is_dark else 244) * fade))
                alpha_fg = int(round(220 * fade))
                bg_c = QColor(tok.popup_bg)
                bd_c = QColor(tok.border_card)
                fg_c = QColor(tok.text_secondary)
                g.setText(txt)
                g.setStyleSheet(
                    f"QLabel#SonnerGhostToast {{ background-color: rgba({bg_c.red()},{bg_c.green()},{bg_c.blue()},{alpha_bg}); "
                    f"color: rgba({fg_c.red()},{fg_c.green()},{fg_c.blue()},{alpha_fg}); "
                    f"border: 1px solid rgba({bd_c.red()},{bd_c.green()},{bd_c.blue()},{int(round(160 * fade))}); "
                    f"border-radius: 15px; padding: 2px 12px; font-size: 11px; }}"
                )
                g.setGeometry(gx, gy, gw, gh)
                g.setVisible(True)
                g.stackUnder(self if idx == 0 else self._sonner_ghosts[idx - 1])
            else:
                g.setVisible(False)

    def _set_children_visible(self, visible: bool) -> None:
        if self._dot.isVisible() != visible:
            self._dot.setVisible(visible)
        if self._label.isVisible() != visible:
            self._label.setVisible(visible)

    def _capture_fade_snapshot(self) -> None:
        """Capture a 1:1 native-DPR pixmap once so fade-in/out never uses slow QGraphicsOpacityEffect."""
        self._set_children_visible(True)
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self._fade_snapshot = None
        pm = self.grab()
        if not pm.isNull():
            self._fade_snapshot = pm
            self._set_children_visible(False)

    def _clear_fade_snapshot(self) -> None:
        if self._fade_snapshot is not None:
            self._fade_snapshot = None
        self._set_children_visible(True)

    def show_message(self, text: str, duration_ms: int = 2400) -> None:
        clean = text.strip()
        if not clean:
            return
        self._progress = None
        tone = "warn" if ("失败" in clean or "警告" in clean or "撤销" in clean) else (
            "progress" if ("正在" in clean or "…" in clean) else "ok"
        )
        self._dot.set_tone(tone)
        self._present(clean, auto_hide_ms=max(900, int(duration_ms)))

    def show_progress(self, text: str, ratio: float) -> None:
        clean = text.strip()
        if not clean:
            return
        self._progress = max(0.0, min(1.0, float(ratio)))
        self._dot.set_tone("progress")
        self._present(clean, auto_hide_ms=None)

    def _present(self, clean: str, *, auto_hide_ms: int | None) -> None:
        was_visible = self.isVisible() and not self._fading_out
        prev_txt = self._label.text().strip()
        if was_visible and prev_txt and prev_txt != clean and self._progress is None:
            self._sonner_history.insert(0, (prev_txt, 2.2))
            self._sonner_history = self._sonner_history[:2]
        self._fading_out = False
        self._hide_timer.stop()
        self._clear_fade_snapshot()
        self._label.setText(clean)
        self.adjustSize()
        target_w = float(max(132, self.sizeHint().width() + 8))
        if not was_visible:
            self._sonner_history.clear()
            self._y_offset.snap(14.0)
            self._y_offset.set_target(0.0)
            self._morph_w.snap(target_w)
            self._alpha_val = 0.08
            self.reposition()
            self._capture_fade_snapshot()
        else:
            self._y_offset.snap(8.0)
            self._y_offset.set_target(0.0)
            self._morph_w.set_target(target_w)
            self._alpha_val = 1.0
            self.reposition()
        self.show()
        self.raise_()
        self._sync_sonner_ghosts()
        if not self._motion_timer.isActive():
            sync_timer_to_screen(self._motion_timer, self)
            self._clock.start()
            self._motion_timer.start()
        if auto_hide_ms is not None:
            self._hide_timer.start(auto_hide_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        h = max(34, self.sizeHint().height() + (6 if self._progress is not None else 0))
        w = int(round(max(120.0, min(parent.width() - 24.0, self._morph_w.value))))
        if self.width() != w or self.height() != h:
            self.resize(w, h)
        x = max(12, (parent.width() - w) // 2)
        y = max(60, int(round(parent.height() - h - 28 + self._y_offset.value)))
        if self.x() != x or self.y() != y:
            self.move(x, y)
        self._sync_sonner_ghosts()

    def _fade_out(self) -> None:
        self._fading_out = True
        self._sonner_history.clear()
        self._sync_sonner_ghosts()
        self._capture_fade_snapshot()
        self._y_offset.set_target(10.0)
        if not self._motion_timer.isActive():
            sync_timer_to_screen(self._motion_timer, self)
            self._clock.start()
            self._motion_timer.start()

    def _tick_motion(self) -> None:
        dt = _consume_dt(self._clock)
        moved_y = self._y_offset.step(dt)
        moved_w = self._morph_w.step(dt)
        dot_active = self._dot.advance(dt) if self._fade_snapshot is None else False
        still_fading = False
        sonner_active = False

        if self._sonner_history:
            kept: list[tuple[str, float]] = []
            for txt, rem in self._sonner_history:
                nrem = rem - dt
                if nrem > 0.0:
                    kept.append((txt, nrem))
            self._sonner_history = kept
            self._sync_sonner_ghosts()
            sonner_active = bool(kept)

        if self._fading_out:
            self._alpha_val = max(0.0, self._alpha_val - 3.6 * dt)
            if moved_y or moved_w:
                self.reposition()
            if self._alpha_val <= 0.01:
                self._motion_timer.stop()
                self._clear_fade_snapshot()
                self.hide()
                return
            still_fading = True
            self.update()
        else:
            if self._alpha_val < 1.0:
                self._alpha_val = min(1.0, self._alpha_val + 5.2 * dt)
                if self._alpha_val >= 0.995:
                    self._alpha_val = 1.0
                    self._clear_fade_snapshot()
                else:
                    still_fading = True
                self.update()
            if moved_y or moved_w:
                self.reposition()

        # Stop timer completely once resting (unless progress dot or stacked toasts are active)
        if not (moved_y or moved_w or still_fading or dot_active or sonner_active):
            self._motion_timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._fade_snapshot is not None:
            alpha = max(0.0, min(1.0, self._alpha_val))
            if alpha <= 0.01:
                return
            p = QPainter(self)
            p.setOpacity(alpha)
            p.drawPixmap(0, 0, self._fade_snapshot)
            p.end()
            return
        super().paintEvent(event)
        if self._progress is not None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bar_r = QRectF(14.0, self.height() - 6.0, self.width() - 28.0, 3.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 36))
            p.drawRoundedRect(bar_r, 1.5, 1.5)
            fw = max(6.0, bar_r.width() * self._progress)
            fg = QLinearGradient(bar_r.left(), 0.0, bar_r.left() + fw, 0.0)
            fg.setColorAt(0.0, QColor("#10B981"))
            fg.setColorAt(1.0, QColor("#38BDF8"))
            p.setBrush(fg)
            p.drawRoundedRect(QRectF(bar_r.left(), bar_r.top(), fw, bar_r.height()), 1.5, 1.5)
            p.end()


# ==============================================================================
# Effect 5 (Upgraded): Fluid Sidebar Nav Rail + Row Ink-Wash Bloom & Icon Pop
# ==============================================================================

class SidebarRowBloomController(QObject):
    """Arc/Linear-style fluid sidebar rail + row ink-wash bloom & leading-icon micro-spring.

    Paints directly in viewport underlay/overlay passes (zero child overlay widgets):
    - Continuous spring-gliding hover plate behind row text/icons
    - Velocity-stretching 3px left accent indicator gliding between active rows
    - Radial Song-celadon ink-wash bloom + leading icon micro-spring pop on click
    - Uses QPersistentModelIndex + scroll/expand snapping so tree layouts never drift
    """

    def __init__(self, tree: QWidget, *, show_accent_bar: bool = True) -> None:
        super().__init__(tree)
        self._tree = tree
        self._show_accent_bar = bool(show_accent_bar)
        self._active_pidx = QPersistentModelIndex()
        self._bloom_t: float = 1.0
        self._click_rel_x: float = 28.0
        self._icon_scale = SpringValue(1.0, stiffness=250.0, damping=19.0)

        # Continuous gliding hover plate springs
        self._hover_y = SpringValue(0.0, stiffness=440.0, damping=33.0)
        self._hover_h = SpringValue(28.0, stiffness=440.0, damping=33.0)
        self._hover_alpha = SpringValue(0.0, stiffness=290.0, damping=26.0)
        self._hover_pidx = QPersistentModelIndex()

        # Velocity-stretching left accent indicator springs
        self._accent_y = SpringValue(0.0, stiffness=380.0, damping=29.0)
        self._accent_h = SpringValue(28.0, stiffness=380.0, damping=29.0)
        self._accent_alpha = SpringValue(0.0, stiffness=310.0, damping=26.0)
        self._accent_initialized = False

        self._last_rail_dirty: QRect | None = None
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)
        self._last_click_row_key: tuple[int, int] | None = None

        if hasattr(tree, "setMouseTracking"):
            tree.setMouseTracking(True)
        vp = tree.viewport() if hasattr(tree, "viewport") else None
        if vp is not None:
            vp.setMouseTracking(True)
            vp.installEventFilter(self)
        if hasattr(tree, "currentItemChanged"):
            tree.currentItemChanged.connect(self._on_current_item_changed)
        if hasattr(tree, "verticalScrollBar"):
            vsb = tree.verticalScrollBar()
            if vsb is not None:
                vsb.valueChanged.connect(self._on_tree_layout_shifted)
        if hasattr(tree, "expanded"):
            tree.expanded.connect(self._on_tree_layout_shifted)
        if hasattr(tree, "collapsed"):
            tree.collapsed.connect(self._on_tree_layout_shifted)

    def _ensure_timer(self) -> None:
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._tree)
            self._clock.start()
            self._timer.start()

    def has_gliding_hover(self) -> bool:
        """Return True so delegates defer static hover fills to the continuous gliding plate."""
        return True

    def _resolve_active_index(self) -> QModelIndex:
        if self._active_pidx.isValid():
            idx = QModelIndex(self._active_pidx)
            if idx.isValid() and (idx.flags() & Qt.ItemFlag.ItemIsSelectable):
                return idx
        if hasattr(self._tree, "currentIndex"):
            cur = self._tree.currentIndex()
            if cur.isValid() and (cur.flags() & Qt.ItemFlag.ItemIsSelectable):
                return cur
        return QModelIndex()

    def _on_tree_layout_shifted(self, *_args) -> None:
        """Snap rail coordinates immediately on scroll/expand/collapse so plates never drift."""
        if self._show_accent_bar:
            idx = self._resolve_active_index()
            if idx.isValid():
                r = self._tree.visualRect(idx)
                vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
                if not r.isEmpty() and vp is not None and r.intersects(vp.rect()):
                    self._accent_y.snap(float(r.top()))
                    self._accent_h.snap(float(max(22, r.height())))
                    self._accent_alpha.snap(1.0)
                    self._accent_initialized = True
                else:
                    self._accent_alpha.snap(0.0)
        if self._hover_pidx.isValid():
            hr = self._tree.visualRect(QModelIndex(self._hover_pidx))
            if not hr.isEmpty():
                self._hover_y.snap(float(hr.top()))
                self._hover_h.snap(float(max(22, hr.height())))
            else:
                self._hover_alpha.snap(0.0)
        vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
        if vp is not None:
            vp.update()

    def sync_active_index(self, index: QModelIndex, *, animate: bool = True) -> None:
        """Move the fluid left accent bar to *index* (used on programmatic or folder selection)."""
        if not self._show_accent_bar:
            return
        if not index.isValid() or not (index.flags() & Qt.ItemFlag.ItemIsSelectable):
            return
        r = self._tree.visualRect(index)
        if r.isEmpty():
            return
        self._active_pidx = QPersistentModelIndex(index)
        target_y = float(r.top())
        target_h = float(max(22, r.height()))
        if not animate or not self._accent_initialized or abs(target_y - self._accent_y.value) > 420.0:
            self._accent_y.snap(target_y)
            self._accent_h.snap(target_h)
            self._accent_alpha.snap(1.0)
            self._accent_initialized = True
            vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
            if vp is not None:
                vp.update()
        else:
            self._accent_y.set_target(target_y)
            self._accent_h.set_target(target_h)
            self._accent_alpha.set_target(1.0)
            self._ensure_timer()

    def trigger_index(self, index: QModelIndex, click_x_in_vp: float | None = None) -> None:
        if not index.isValid():
            return
        if not (index.flags() & Qt.ItemFlag.ItemIsSelectable):
            return
        rect = self._tree.visualRect(index)
        if rect.isEmpty():
            return
        prev_pidx = self._active_pidx
        self._active_pidx = QPersistentModelIndex(index)
        self._bloom_t = 0.0
        if click_x_in_vp is not None:
            self._click_rel_x = max(8.0, min(float(rect.width() - 8), float(click_x_in_vp - rect.left())))
        else:
            self._click_rel_x = min(36.0, float(rect.width()) * 0.25)
        self._icon_scale.snap(1.0)
        self._icon_scale.velocity = 4.2

        # Glide elastic accent bar smoothly to new row (snap on very first selection)
        if self._show_accent_bar:
            target_y = float(rect.top())
            target_h = float(max(22, rect.height()))
            if not self._accent_initialized or abs(target_y - self._accent_y.value) > 420.0:
                self._accent_y.snap(target_y)
                self._accent_h.snap(target_h)
                self._accent_alpha.snap(1.0)
                self._accent_initialized = True
            else:
                self._accent_y.set_target(target_y)
                self._accent_h.set_target(target_h)
                self._accent_alpha.set_target(1.0)

        self._ensure_timer()
        vp = self._tree.viewport()
        if vp is not None:
            dirty = rect.adjusted(-6, -8, 6, 8)
            if prev_pidx.isValid():
                pr = self._tree.visualRect(QModelIndex(prev_pidx))
                if not pr.isEmpty():
                    dirty = dirty.united(pr.adjusted(-6, -8, 6, 8))
            vp.update(dirty)

    def _on_current_item_changed(self, current, _prev) -> None:
        if current is None or not hasattr(self._tree, "indexFromItem"):
            return
        idx = self._tree.indexFromItem(current)
        if not idx.isValid():
            return
        key = (idx.row(), idx.internalId())
        if key == self._last_click_row_key:
            self._last_click_row_key = None
            return
        self.trigger_index(idx, click_x_in_vp=None)

    def _update_hover_pos(self, pos: QPoint) -> None:
        idx = self._tree.indexAt(pos)
        if idx.isValid() and (idx.flags() & Qt.ItemFlag.ItemIsSelectable):
            r = self._tree.visualRect(idx)
            if not r.isEmpty():
                self._hover_pidx = QPersistentModelIndex(idx)
                ty = float(r.top())
                th = float(max(22, r.height()))
                if self._hover_alpha.value < 0.04:
                    self._hover_y.snap(ty)
                    self._hover_h.snap(th)
                else:
                    self._hover_y.set_target(ty)
                    self._hover_h.set_target(th)
                self._hover_alpha.set_target(1.0)
                self._ensure_timer()
                return
        self._hover_pidx = QPersistentModelIndex()
        if self._hover_alpha.target > 0.0 or self._hover_alpha.value > 0.02:
            self._hover_alpha.set_target(0.0)
            self._ensure_timer()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        try:
            vp = self._tree.viewport() if self._tree is not None else None
        except RuntimeError:
            return False
        if vp is None or watched is not vp:
            return False
        ev_type = event.type()
        if ev_type == QEvent.Type.MouseMove:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            self._update_hover_pos(pos)
        elif ev_type == QEvent.Type.Leave:
            self._hover_pidx = QPersistentModelIndex()
            if self._hover_alpha.target > 0.0 or self._hover_alpha.value > 0.02:
                self._hover_alpha.set_target(0.0)
                self._ensure_timer()
        elif (
            ev_type == QEvent.Type.MouseButtonPress
            and hasattr(event, "button")
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            idx = self._tree.indexAt(pos)
            if idx.isValid() and (idx.flags() & Qt.ItemFlag.ItemIsSelectable):
                self._last_click_row_key = (idx.row(), idx.internalId())
                self.trigger_index(idx, click_x_in_vp=float(pos.x()))
        return False

    def _current_rail_dirty_rect(self, vp_w: int) -> QRect:
        dirty = QRect()
        if self._hover_alpha.value > 0.01 or self._hover_alpha.target > 0.01:
            hy = int(math.floor(self._hover_y.value)) - 4
            hh = int(math.ceil(self._hover_h.value)) + 8
            dirty = dirty.united(QRect(0, hy, vp_w, hh))
        if self._show_accent_bar and self._accent_initialized and (self._accent_alpha.value > 0.01 or self._accent_alpha.target > 0.01):
            stretch = int(math.ceil(min(16.0, abs(self._accent_y.velocity) * 0.018)))
            ay = int(math.floor(self._accent_y.value)) - stretch - 6
            ah = int(math.ceil(self._accent_h.value)) + stretch * 2 + 12
            dirty = dirty.united(QRect(0, ay, max(24, vp_w), ah))
        if self._active_pidx.isValid():
            ar = self._tree.visualRect(QModelIndex(self._active_pidx))
            if not ar.isEmpty():
                dirty = dirty.united(ar.adjusted(-4, -4, 4, 4))
        return dirty

    def _tick(self) -> None:
        vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
        if vp is None:
            self._timer.stop()
            return
        dt = _consume_dt(self._clock)
        prev_dirty = self._last_rail_dirty

        active = False
        if self._active_pidx.isValid():
            active |= self._icon_scale.step(dt)
            if self._bloom_t < 1.0:
                self._bloom_t = min(1.0, self._bloom_t + 2.4 * dt)
                active = True

        active |= self._hover_y.step(dt)
        active |= self._hover_h.step(dt)
        active |= self._hover_alpha.step(dt)
        if self._show_accent_bar:
            active |= self._accent_y.step(dt)
            active |= self._accent_h.step(dt)
            active |= self._accent_alpha.step(dt)

        cur_dirty = self._current_rail_dirty_rect(max(1, vp.width()))
        self._last_rail_dirty = cur_dirty if not cur_dirty.isEmpty() else None
        paint_dirty = cur_dirty if prev_dirty is None else prev_dirty.united(cur_dirty)
        clipped = paint_dirty.intersected(vp.rect())
        if not clipped.isEmpty():
            vp.update(clipped)
        if not active:
            self._timer.stop()

    def paint_underlay(self, painter: QPainter, clip_rect: QRect) -> None:
        """Paint the continuous spring-gliding hover plate BEHIND row text and icons."""
        alpha = max(0.0, min(1.0, self._hover_alpha.value))
        if alpha <= 0.015:
            return
        vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
        if vp is None:
            return
        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        plate = QRectF(4.0, self._hover_y.value + 1.5, max(24.0, float(vp.width()) - 8.0), max(20.0, self._hover_h.value - 3.0))
        if not plate.toAlignedRect().intersects(clip_rect):
            return
        rad = min(float(tok.radius_item), plate.height() / 2.0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(plate, rad, rad)
        hov_bg = QColor(255, 255, 255, int(round(16 * alpha))) if tok.is_dark else QColor(15, 23, 42, int(round(13 * alpha)))
        painter.fillPath(path, hov_bg)
        sheen = QColor(255, 255, 255, int(round((14 if tok.is_dark else 75) * alpha)))
        painter.setPen(QPen(sheen, 0.8))
        painter.drawLine(
            QPointF(plate.left() + rad, plate.top() + 0.6),
            QPointF(plate.right() - rad, plate.top() + 0.6),
        )
        painter.restore()

    def paint_overlay(self, painter: QPainter, clip_rect: QRect) -> None:
        """Paint the velocity-stretching 3px left accent indicator bar across active rows."""
        if not self._show_accent_bar:
            return
        idx = self._resolve_active_index()
        if not idx.isValid():
            return
        r = self._tree.visualRect(idx)
        vp = self._tree.viewport() if hasattr(self._tree, "viewport") else None
        if vp is None or r.isEmpty() or not r.intersects(vp.rect()):
            return
        if not self._accent_initialized:
            self._accent_y.snap(float(r.top()))
            self._accent_h.snap(float(max(22, r.height())))
            self._accent_alpha.snap(1.0)
            self._accent_initialized = True
        alpha = max(0.0, min(1.0, self._accent_alpha.value))
        if alpha <= 0.02:
            return
        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        stretch = min(14.0, abs(self._accent_y.velocity) * 0.016)
        base_h = max(12.0, self._accent_h.value - 11.0)
        bar_h = base_h + stretch
        cy = self._accent_y.value + self._accent_h.value * 0.5
        bar_rect = QRectF(3.5, cy - bar_h * 0.5, 3.0, bar_h)
        if not bar_rect.toAlignedRect().adjusted(-2, -2, 2, 2).intersects(clip_rect):
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor(tok.primary)
        col.setAlpha(int(round(235 * alpha)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawRoundedRect(bar_rect, 1.5, 1.5)
        painter.restore()

    def paint_row_ink_bloom(self, painter: QPainter, row_rect: QRectF, radius: float, index: QModelIndex, tok) -> None:
        """Paint the gentle radial Song-celadon ink-wash bloom clipped strictly inside *row_rect*."""
        if self._bloom_t >= 1.0 or not self._active_pidx.isValid():
            return
        if index != QModelIndex(self._active_pidx):
            return
        eased = 1.0 - (1.0 - self._bloom_t) ** 3
        rad = 22.0 + eased * row_rect.width() * 1.12
        cx = row_rect.left() + max(8.0, min(row_rect.width() - 8.0, self._click_rel_x))
        clip = QPainterPath()
        clip.addRoundedRect(row_rect, radius, radius)
        painter.save()
        painter.setClipPath(clip)
        rg = QRadialGradient(QPointF(cx, row_rect.center().y()), rad)
        wash = QColor(tok.primary)
        wash.setAlpha(int((1.0 - eased) * (66 if tok.is_dark else 48)))
        rg.setColorAt(0.0, wash)
        rg.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(row_rect, rg)
        painter.restore()

    def icon_scale_for(self, index: QModelIndex) -> float:
        """Return live spring scale (1.0..~1.22..1.0) for the active row's leading icon."""
        if not self._active_pidx.isValid() or self._icon_scale.is_settled:
            return 1.0
        if index != QModelIndex(self._active_pidx):
            return 1.0
        return max(0.85, min(1.30, self._icon_scale.value))


def attach_sidebar_row_bloom(tree: QWidget, *, show_accent_bar: bool = True) -> SidebarRowBloomController:
    """Attach the fluid sidebar nav rail + row ink-wash bloom & icon pop controller to a QTreeWidget."""
    existing = getattr(tree, "_row_bloom_ctrl", None)
    if isinstance(existing, SidebarRowBloomController):
        existing._show_accent_bar = bool(show_accent_bar)
        return existing
    ctrl = SidebarRowBloomController(tree, show_accent_bar=show_accent_bar)
    setattr(tree, "_row_bloom_ctrl", ctrl)
    return ctrl


# ==============================================================================
# Effect 6 (New): Viewport-Only FLIP Spatial Reflow Overlay for Photo Grid
# ==============================================================================

class GridFlipOverlay(QWidget):
    """Lightweight 230ms FLIP (First-Last-Invert-Play) spatial reflow overlay for VirtualPhotoListView.

    Only animates cards currently inside the visible viewport (~12-30 cards), ignores clicks
    (WA_TransparentForMouseEvents), cancels immediately on scroll/resize, and uses 0% idle CPU.
    """

    def __init__(self, view: QListView) -> None:
        super().__init__(view.viewport())
        self._view = view
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

        self._entries: list[dict] = []
        self._exiting: list[dict] = []
        self._stage_bg_color = QColor("#11161D")
        self._anim_t: float = 1.0
        self._duration_s: float = 0.24
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

        sb = view.verticalScrollBar()
        if sb is not None:
            sb.valueChanged.connect(self.cancel)

    def capture_visible_snapshot(self, photos: list) -> dict[str, tuple[QRectF, QPixmap, str, bool]]:
        """Capture {file_path: (visual_rect, card_pixmap, display_text, is_selected)} ONLY for visible viewport rows."""
        snap: dict[str, tuple[QRectF, QPixmap, str, bool]] = {}
        if not photos or not self._view.isVisible():
            return snap
        model = self._view.model()
        if model is None:
            return snap
        sel_model = self._view.selectionModel()
        if hasattr(self._view, "visible_row_range"):
            r0, r1 = self._view.visible_row_range()
        else:
            r0, r1 = 0, min(len(photos) - 1, 40)
        if r1 < r0:
            return snap
        r0 = max(0, r0 - 4)
        r1 = min(len(photos) - 1, r1 + 4)
        icon_sz = self._view.iconSize()
        vp_rect = self._view.viewport().rect()
        for row in range(r0, r1 + 1):
            idx = model.index(row, 0)
            if not idx.isValid():
                continue
            vr = self._view.visualRect(idx)
            if vr.isEmpty() or not vr.intersects(vp_rect.adjusted(0, -vr.height(), 0, vr.height())):
                continue
            raw_icon = idx.data(Qt.ItemDataRole.DecorationRole)
            pix = raw_icon.pixmap(icon_sz) if isinstance(raw_icon, QIcon) else QPixmap()
            txt = str(idx.data(Qt.ItemDataRole.DisplayRole) or "")
            is_sel = bool(sel_model is not None and sel_model.isSelected(idx))
            snap[photos[row].file_path] = (QRectF(vr), pix, txt, is_sel)
            if len(snap) >= 64:
                break
        return snap

    def play_reflow(
        self,
        photos: list,
        before: dict[str, tuple[QRectF, QPixmap, str, bool]],
        *,
        spawn_from_path: str | None = None,
    ) -> bool:
        """Start a 230ms OutCubic FLIP reflow if any visible card actually shifted position."""
        self.cancel()
        if not before or not photos or not self._view.isVisible():
            return False
        after = self.capture_visible_snapshot(photos)
        if not after:
            return False

        spawn_rect = before[spawn_from_path][0] if (spawn_from_path and spawn_from_path in before) else None
        entries: list[dict] = []
        moved_any = False

        for fpath, (to_r, pix, txt, is_sel) in after.items():
            if fpath in before:
                from_r = before[fpath][0]
                if abs(from_r.x() - to_r.x()) > 3.0 or abs(from_r.y() - to_r.y()) > 3.0:
                    moved_any = True
                entries.append({
                    "from_r": from_r,
                    "to_r": to_r,
                    "pix": pix if not pix.isNull() else before[fpath][1],
                    "txt": txt,
                    "is_sel": is_sel,
                    "from_op": 1.0,
                    "to_op": 1.0,
                })
            else:
                if spawn_rect is not None:
                    start_r = QRectF(spawn_rect)
                    moved_any = True
                else:
                    start_r = QRectF(to_r).translated(0.0, 18.0)
                entries.append({
                    "from_r": start_r,
                    "to_r": to_r,
                    "pix": pix,
                    "txt": txt,
                    "is_sel": is_sel,
                    "from_op": 0.0,
                    "to_op": 1.0,
                })

        exiting: list[dict] = []
        for fpath, (old_r, old_pix, old_txt, old_sel) in before.items():
            if fpath not in after:
                moved_any = True
                end_r = QRectF(spawn_rect) if spawn_rect is not None else QRectF(old_r).adjusted(16.0, 16.0, -16.0, -16.0)
                exiting.append({
                    "from_r": old_r,
                    "to_r": end_r,
                    "pix": old_pix,
                    "txt": old_txt,
                    "is_sel": old_sel,
                })

        if not moved_any or len(entries) > 64:
            return False

        # Pre-bake every visible card plate ONCE at native DPR so each paintEvent is pure 1:1 blit (<0.6ms/frame!)
        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        self._stage_bg_color = QColor(tok.stage_bg)
        icon_w = max(64, self._view.iconSize().width())
        dpr = max(1.0, float(self.devicePixelRatioF()))
        view_font = self._view.font()

        for it in entries:
            it["card_pm"] = self._bake_card_pixmap(
                it["to_r"], it["pix"], it["txt"], icon_w, tok, bool(it.get("is_sel")), dpr, view_font
            )
        for ex in exiting:
            ex["card_pm"] = self._bake_card_pixmap(
                ex["from_r"], ex["pix"], ex["txt"], icon_w, tok, bool(ex.get("is_sel")), dpr, view_font
            )

        self._entries = entries
        self._exiting = exiting
        self._anim_t = 0.0
        self.setGeometry(self._view.viewport().rect())
        self.show()
        self.raise_()
        sync_timer_to_screen(self._timer, self)
        self._clock.start()
        if not self._timer.isActive():
            self._timer.start()
        self.update()
        return True

    def _bake_card_pixmap(
        self,
        rect: QRectF,
        pix: QPixmap,
        txt: str,
        icon_w: int,
        tok,
        is_sel: bool,
        dpr: float,
        font: QFont,
    ) -> QPixmap:
        w = max(16, int(round(rect.width())))
        h = max(16, int(round(rect.height())))
        pm = QPixmap(max(1, int(round(w * dpr))), max(1, int(round(h * dpr))))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setFont(font)
        self._paint_card_item(p, QRectF(0.0, 0.0, float(w), float(h)), pix, txt, 1.0, icon_w, tok, is_sel)
        p.end()
        return pm

    def cancel(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        if self.isVisible():
            self.hide()
        self._entries = []
        self._exiting = []
        self._anim_t = 1.0

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        self._anim_t = min(1.0, self._anim_t + dt / self._duration_s)
        if self._anim_t >= 1.0:
            self.cancel()
            return
        self.update()

    def _paint_card_item(
        self,
        p: QPainter,
        r: QRectF,
        pix: QPixmap,
        txt: str,
        opacity: float,
        icon_w: int,
        tok,
        is_sel: bool,
    ) -> None:
        if opacity <= 0.02 or r.width() < 16 or r.height() < 16:
            return
        p.save()
        if opacity < 0.995:
            p.setOpacity(opacity)

        # Match QListView#PhotoGrid::item QSS card plate pixel-for-pixel (never lose white card background!)
        card_r = r.adjusted(5.0, 5.0, -5.0, -5.0)
        rad = float(tok.radius_grid_card)
        if is_sel:
            bg_col = QColor(tok.primary_container if tok.is_nordic else ("#1C2A3B" if tok.is_dark else "#E6F0FA"))
            pen = QPen(QColor(tok.selection_ring), 2.0)
        else:
            bg_col = QColor(tok.card_bg if not tok.is_dark else ("#1F2420" if tok.is_nordic else "#141923"))
            pen = QPen(QColor(tok.border_card), 1.0)
        p.setBrush(bg_col)
        p.setPen(pen)
        p.drawRoundedRect(card_r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if not pix.isNull():
            inner = card_r.adjusted(5.0, 5.0, -5.0, -5.0)
            iw = min(float(icon_w), inner.width())
            ih = min(float(icon_w), max(24.0, inner.height() - 18.0))
            ix = inner.x() + (inner.width() - iw) / 2.0
            iy = inner.y()
            p.drawPixmap(QRectF(ix, iy, iw, ih), pix, QRectF(0.0, 0.0, float(pix.width()), float(pix.height())))
            if txt:
                p.setPen(QColor(tok.text_primary if is_sel else tok.text_secondary))
                p.setFont(self._view.font())
                tr = QRectF(inner.x(), iy + ih + 2.0, inner.width(), max(16.0, inner.bottom() - (iy + ih + 1.0)))
                elided = p.fontMetrics().elidedText(txt, Qt.TextElideMode.ElideMiddle, int(tr.width()))
                p.drawText(tr, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), elided)
        p.restore()

    def _draw_baked_card(self, p: QPainter, card_pm: QPixmap, rr: QRectF, opacity: float) -> None:
        if opacity <= 0.02 or card_pm.isNull() or rr.width() < 16 or rr.height() < 16:
            return
        dpr = max(1.0, float(card_pm.devicePixelRatio()))
        lw = card_pm.width() / dpr
        lh = card_pm.height() / dpr
        need_op = opacity < 0.995
        if need_op:
            p.setOpacity(opacity)
        if abs(rr.width() - lw) < 0.75 and abs(rr.height() - lh) < 0.75:
            p.drawPixmap(QPointF(rr.x(), rr.y()), card_pm)
        else:
            p.drawPixmap(rr, card_pm, QRectF(0.0, 0.0, float(card_pm.width()), float(card_pm.height())))
        if need_op:
            p.setOpacity(1.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._entries and not self._exiting:
            return
        p = QPainter(self)
        p.fillRect(event.rect(), self._stage_bg_color)

        # OutQuart easing: instant responsive departure + silky high-FPS landing
        e = 1.0 - (1.0 - self._anim_t) ** 4

        for ex in self._exiting:
            fr, tr = ex["from_r"], ex["to_r"]
            rr = QRectF(
                fr.x() + (tr.x() - fr.x()) * e,
                fr.y() + (tr.y() - fr.y()) * e,
                fr.width() + (tr.width() - fr.width()) * e,
                fr.height() + (tr.height() - fr.height()) * e,
            )
            self._draw_baked_card(p, ex["card_pm"], rr, 1.0 - e)

        for it in self._entries:
            fr, tr = it["from_r"], it["to_r"]
            rr = QRectF(
                fr.x() + (tr.x() - fr.x()) * e,
                fr.y() + (tr.y() - fr.y()) * e,
                fr.width() + (tr.width() - fr.width()) * e,
                fr.height() + (tr.height() - fr.height()) * e,
            )
            op = it["from_op"] + (it["to_op"] - it["from_op"]) * e
            self._draw_baked_card(p, it["card_pm"], rr, op)
        p.end()


# ==============================================================================
# Effect 7 (New): Diagonal Staggered Ripple Entrance Delegate for Field Guide
# ==============================================================================

class RippleGridDelegate(QStyledItemDelegate):
    """Zero-idle-cost delegate that adds a restrained <260ms diagonal ripple entrance
    (18ms stagger per col+row, 7px gentle lift + fade) when Field Guide filters or provinces change."""

    def __init__(self, view: QListView) -> None:
        super().__init__(view)
        self._view = view
        self._active = False
        self._first_tick_pending = False
        self._elapsed_s: float = 1.0
        self._prev_elapsed_s: float = 0.0
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

        sb = view.verticalScrollBar()
        if sb is not None:
            sb.valueChanged.connect(self.stop)

    def trigger_ripple(self) -> None:
        if not self._view.isVisible():
            self.stop()
            return
        self._active = True
        self._first_tick_pending = True
        self._elapsed_s = 0.0
        self._prev_elapsed_s = 0.0
        sync_timer_to_screen(self._timer, self._view)
        self._clock.start()
        if not self._timer.isActive():
            self._timer.start()
        vp = self._view.viewport()
        if vp is not None:
            vp.update()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        if self._active:
            self._active = False
            self._first_tick_pending = False
            self._elapsed_s = 1.0
            vp = self._view.viewport()
            if vp is not None:
                vp.update()

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        if self._first_tick_pending:
            self._first_tick_pending = False
            dt = min(dt, 0.014)
        self._prev_elapsed_s = self._elapsed_s
        self._elapsed_s += dt
        if self._elapsed_s >= 0.31:
            self.stop()
            return
        vp = self._view.viewport()
        if vp is None:
            return
        # Dirty-rect update: only repaint cells whose ripple wave is actively sweeping (skip already-settled cards!)
        gs = self._view.gridSize()
        cell_w = max(48, gs.width() if gs.isValid() and gs.width() > 0 else 180)
        cell_h = max(48, gs.height() if gs.isValid() and gs.height() > 0 else 210)
        vp_rect = vp.rect()
        max_cols = max(1, (vp_rect.width() + cell_w - 1) // cell_w)
        max_rows = max(1, (vp_rect.height() + cell_h - 1) // cell_h)
        dirty = QRect()
        for r in range(min(6, max_rows)):
            for c in range(min(8, max_cols)):
                delay_s = min(6, c + r) * 0.018
                prev_t = (self._prev_elapsed_s - delay_s) / 0.185
                curr_t = (self._elapsed_s - delay_s) / 0.185
                if curr_t > 0.0 and prev_t < 1.0:
                    dirty = dirty.united(QRect(c * cell_w, r * cell_h, cell_w, cell_h))
        if not dirty.isEmpty():
            vp.update(dirty.intersected(vp_rect))
        else:
            vp.update()

    def sizeHint(self, option: QStyleOptionViewItem, index):  # noqa: N802
        gs = self._view.gridSize()
        if gs.isValid() and gs.width() > 0 and gs.height() > 0:
            return gs
        return super().sizeHint(option, index)

    def _paint_centered_card(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        """Paint self-contained Field Guide card strictly centered inside cell rect with exact 4-side symmetry."""
        from PySide6.QtWidgets import QStyle

        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)

        # Ultra-fast direct-paint path for virtualized Field Guide & Regional species models
        # (pre-baked 1:1 native-DPR card plates + async background cover decoder + 0 disk stat)
        model = index.model()
        fast_spec_fn = getattr(model, "fast_card_spec", None) if model is not None else None
        if fast_spec_fn is not None:
            spec = fast_spec_fn(index.row())
            if spec is not None:
                from bird_gallery.gui.field_guide_renderer import paint_specimen_card_fast

                card, cover_path, cover_loader = spec
                icon_sz = self._view.iconSize()
                card_w = icon_sz.width() if icon_sz.width() > 0 else option.rect.width()
                card_h = icon_sz.height() if icon_sz.height() > 0 else option.rect.height()
                paint_specimen_card_fast(
                    painter,
                    option.rect,
                    card_w,
                    card_h,
                    card,
                    row=index.row(),
                    cover_path=cover_path,
                    cover_loader=cover_loader,
                    is_hovered=is_hovered,
                    is_selected=is_selected,
                )
                return

        icon = index.data(Qt.ItemDataRole.DecorationRole)
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if not isinstance(icon, QIcon) or icon.isNull() or (isinstance(text, str) and text):
            super().paint(painter, option, index)
            return

        icon_sz = self._view.iconSize()
        card_w = float(icon_sz.width() if icon_sz.width() > 0 else option.rect.width())
        card_h = float(icon_sz.height() if icon_sz.height() > 0 else option.rect.height())
        cx = option.rect.x() + (option.rect.width() - card_w) * 0.5
        cy = option.rect.y() + (option.rect.height() - card_h) * 0.5
        card_rect = QRectF(cx, cy, card_w, card_h)

        from bird_gallery.gui.theme import get_active_theme

        tok = get_active_theme()
        radius = 11.0 if tok.is_nordic else 9.0

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Subtle floating elevation shadow beneath card (stronger on hover)
        sh_alpha = (38 if is_hovered else 20) if not tok.is_dark else (58 if is_hovered else 34)
        sh_y = 3.0 if is_hovered else 2.0
        sh_path = QPainterPath()
        sh_path.addRoundedRect(card_rect.translated(0.0, sh_y), radius, radius)
        painter.fillPath(sh_path, QColor(12, 20, 16, sh_alpha))

        # Draw crisp 2x supersampled HiDPI QIcon pixmap centered with zero Qt IconMode drift
        from PySide6.QtCore import QSize

        req_sz = QSize(int(round(card_w)), int(round(card_h)))
        try:
            pm = icon.pixmap(req_sz, 2.0)
        except TypeError:
            pm = icon.pixmap(req_sz)
        painter.drawPixmap(card_rect.toRect(), pm)

        # Clean outer state ring (hover / selected) directly on the single card edge
        if is_selected:
            ring_path = QPainterPath()
            ring_path.addRoundedRect(card_rect.adjusted(0.8, 0.8, -0.8, -0.8), radius, radius)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tok.selection_ring or tok.primary), 2.0))
            painter.drawPath(ring_path)
        elif is_hovered:
            ring_path = QPainterPath()
            ring_path.addRoundedRect(card_rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
            hov_c = QColor(tok.primary)
            hov_c.setAlpha(155)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(hov_c, 1.4))
            painter.drawPath(ring_path)

        painter.restore()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: N802
        if not self._active:
            self._paint_centered_card(painter, option, index)
            return
        cell_w = max(48, option.rect.width())
        cell_h = max(48, option.rect.height())
        col = max(0, min(6, option.rect.x() // cell_w))
        row = max(0, min(4, option.rect.y() // cell_h))
        delay_s = min(6, col + row) * 0.018
        local_t = max(0.0, min(1.0, (self._elapsed_s - delay_s) / 0.185))
        if local_t <= 0.01:
            return
        if local_t >= 0.995:
            # Settled card fast-path: skip setOpacity/translate software compositing completely
            self._paint_centered_card(painter, option, index)
            return
        eased = 1.0 - (1.0 - local_t) ** 4
        painter.save()
        painter.setOpacity(eased)
        painter.translate(0.0, (1.0 - eased) * 7.0)
        self._paint_centered_card(painter, option, index)
        painter.restore()


# ==============================================================================
# Effect 7: Hydraulic Critically-Damped Spring Accordion Controller
# ==============================================================================

_CHEVRON_ROT_CACHE: dict[tuple[str, int, int], QIcon] = {}


def _rotated_chevron_icon(color_hex: str, angle_deg: float, size: int = 13) -> QIcon:
    """Return a cached smoothly rotated chevron icon (0deg=right, 90deg=down) with zero per-frame SVG parsing."""
    q_angle = int(round(max(0.0, min(90.0, angle_deg)) / 5.0)) * 5
    key = (color_hex, q_angle, int(size))
    cached = _CHEVRON_ROT_CACHE.get(key)
    if cached is not None:
        return cached
    from bird_gallery.gui.icons import get_svg_icon

    if q_angle <= 2:
        ic = get_svg_icon("chevron_right", color=color_hex, size=size)
    elif q_angle >= 88:
        ic = get_svg_icon("chevron_down", color=color_hex, size=size)
    else:
        base_ic = get_svg_icon("chevron_right", color=color_hex, size=size)
        dpr = 2.0
        px = int(round(size * dpr))
        src = base_ic.pixmap(size, size)
        out = QPixmap(px, px)
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        half = float(size) * 0.5
        p.translate(half, half)
        p.rotate(float(q_angle))
        p.translate(-half, -half)
        p.drawPixmap(QRectF(0.0, 0.0, float(size), float(size)), src, QRectF(src.rect()))
        p.end()
        ic = QIcon(out)
    if len(_CHEVRON_ROT_CACHE) > 96:
        _CHEVRON_ROT_CACHE.clear()
    _CHEVRON_ROT_CACHE[key] = ic
    return ic


class SpringAccordionController(QObject):
    """Critically-damped hydraulic height spring + smooth 0deg->90deg rotating chevron for collapsible cards."""

    _UNBOUNDED_H = 16777215

    def __init__(
        self,
        toggle_btn: QPushButton,
        body: QWidget,
        *,
        expanded: bool = True,
        icon_size: int = 13,
    ) -> None:
        super().__init__(toggle_btn)
        self._btn = toggle_btn
        self._body = body
        self._icon_size = int(icon_size)
        self._expanded = bool(expanded)
        self._height_spring = SpringValue(0.0, stiffness=340.0, damping=34.0)
        self._angle_spring = SpringValue(90.0 if self._expanded else 0.0, stiffness=360.0, damping=28.0)
        self._last_q_angle = -1
        self._clock = QElapsedTimer()
        self._timer = _make_precise_timer(self, self._tick)

        setattr(toggle_btn, "_spring_accordion", self)
        self._body.setMaximumHeight(self._UNBOUNDED_H)
        self._body.setVisible(self._expanded)
        self.refresh_icon(force=True)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def _measure_body_height(self) -> int:
        prev_max = self._body.maximumHeight()
        self._body.setMaximumHeight(self._UNBOUNDED_H)
        lay = self._body.layout()
        if lay is not None:
            lay.activate()
        h = max(self._body.sizeHint().height(), self._body.minimumSizeHint().height())
        if h <= 0:
            h = self._body.height()
        self._body.setMaximumHeight(prev_max)
        return max(0, int(h))

    def refresh_icon(self, *, force: bool = False) -> None:
        from bird_gallery.gui.theme import get_active_theme

        q_angle = int(round(max(0.0, min(90.0, self._angle_spring.value)) / 5.0)) * 5
        if not force and q_angle == self._last_q_angle:
            return
        self._last_q_angle = q_angle
        col = get_active_theme().text_muted
        self._btn.setIcon(_rotated_chevron_icon(col, float(q_angle), size=self._icon_size))

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        target = bool(expanded)
        self._expanded = target
        target_angle = 90.0 if target else 0.0

        if not animate:
            self._timer.stop()
            self._angle_spring.snap(target_angle)
            self._body.setMaximumHeight(self._UNBOUNDED_H)
            self._body.setVisible(target)
            self.refresh_icon(force=True)
            return

        if target:
            self._body.setVisible(True)
            target_h = self._measure_body_height()
            if target_h <= 2:
                self._timer.stop()
                self._angle_spring.snap(90.0)
                self._body.setMaximumHeight(self._UNBOUNDED_H)
                self.refresh_icon(force=True)
                return
            cur_h = 0.0 if self._body.maximumHeight() >= self._UNBOUNDED_H else float(self._body.maximumHeight())
            self._height_spring.snap(cur_h)
            self._height_spring.set_target(float(target_h))
            self._body.setMaximumHeight(max(0, int(round(cur_h))))
        else:
            cur_h = float(self._body.height() or self._measure_body_height())
            if cur_h <= 2.0:
                self._timer.stop()
                self._angle_spring.snap(0.0)
                self._body.setVisible(False)
                self._body.setMaximumHeight(self._UNBOUNDED_H)
                self.refresh_icon(force=True)
                return
            self._height_spring.snap(cur_h)
            self._height_spring.set_target(0.0)
            self._body.setMaximumHeight(int(round(cur_h)))

        self._angle_spring.set_target(target_angle)
        if not self._timer.isActive():
            sync_timer_to_screen(self._timer, self._btn)
            self._clock.start()
            self._timer.start()

    def toggle(self, *, animate: bool = True) -> bool:
        self.set_expanded(not self._expanded, animate=animate)
        return self._expanded

    def _tick(self) -> None:
        dt = _consume_dt(self._clock)
        h_active = self._height_spring.step(dt)
        a_active = self._angle_spring.step(dt)

        h_val = max(0, int(round(self._height_spring.value)))
        self._body.setMaximumHeight(h_val)
        self.refresh_icon(force=False)

        if not h_active and not a_active:
            self._timer.stop()
            self._body.setMaximumHeight(self._UNBOUNDED_H)
            self._body.setVisible(self._expanded)
            self._angle_spring.snap(90.0 if self._expanded else 0.0)
            self.refresh_icon(force=True)
