"""Opaque Single-Blit Hero Shared-Element Morph Transition (Grid <-> Loupe & Field Guide <-> Grid).

Performance-engineered for 60-120 FPS with ZERO underlying widget repaints:
- Uses WA_OpaquePaintEvent with a single pre-captured backdrop snapshot (or solid darkroom fill),
  so Qt NEVER re-renders the underlying QListView or full-res QGraphicsView during flight.
- Pre-scales the flying pixmap once to <= 640px before frame 0.
- Starts the animation clock on the first paintEvent so view-switch setup never skips opening frames.
"""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QElapsedTimer, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from bird_gallery.gui.motion import sync_timer_to_screen
from bird_gallery.gui.theme import get_active_theme


def compute_aspect_fit_rect(container: QRectF, img_w: int, img_h: int, *, margin: float = 10.0) -> QRectF:
    """Compute exact centered KeepAspectRatio fit rect inside *container*."""
    cw = max(1.0, container.width() - margin * 2.0)
    ch = max(1.0, container.height() - margin * 2.0)
    iw = max(1.0, float(img_w or 1))
    ih = max(1.0, float(img_h or 1))
    scale = min(cw / iw, ch / ih)
    w = iw * scale
    h = ih * scale
    x = container.left() + (container.width() - w) * 0.5
    y = container.top() + (container.height() - h) * 0.5
    return QRectF(x, y, w, h)


class HeroTransitionOverlay(QWidget):
    """Opaque top-layer morph overlay covering a center workspace widget at 60–144 FPS."""

    MAX_FLIGHT_PX = 720

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("HeroTransitionOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setVisible(False)

        self._pixmap: QPixmap | None = None
        self._backdrop_pm: QPixmap | None = None
        self._backdrop_fill: QColor | None = None
        self._start_rect = QRectF()
        self._end_rect = QRectF()
        self._start_radius = 10.0
        self._end_radius = 3.0
        self._duration_ms = 205
        self._pulse_ms = 0
        self._pulse_color: QColor | None = None
        self._on_finished: Callable[[], None] | None = None

        self._first_tick_pending = False
        self._progress = 0.0
        self._pulse_progress = 0.0
        self._in_pulse = False
        self._last_dirty_rect: QRect | None = None
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(12)
        self._timer.timeout.connect(self._tick)

    @property
    def is_animating(self) -> bool:
        return self._timer.isActive()

    def cancel(self) -> None:
        was_running = self._timer.isActive()
        self._timer.stop()
        self._pixmap = None
        self._backdrop_pm = None
        self._in_pulse = False
        self._first_tick_pending = False
        self._last_dirty_rect = None
        self.setVisible(False)
        cb = self._on_finished
        self._on_finished = None
        if was_running and cb is not None:
            cb()

    def _bounds_for_progress(self, t: float) -> QRect:
        eased = 1.0 - (1.0 - max(0.0, min(1.0, t))) ** 4
        sr = self._start_rect
        er = self._end_rect
        r = QRectF(
            sr.x() + (er.x() - sr.x()) * eased,
            sr.y() + (er.y() - sr.y()) * eased,
            sr.width() + (er.width() - sr.width()) * eased,
            sr.height() + (er.height() - sr.height()) * eased,
        )
        return r.adjusted(-10.0, -10.0, 10.0, 18.0).toAlignedRect()

    def _bounds_for_pulse(self) -> QRect:
        return self._end_rect.adjusted(-12.0, -12.0, 12.0, 12.0).toAlignedRect()

    def start_morph(
        self,
        pixmap: QPixmap,
        start_rect: QRect | QRectF,
        end_rect: QRect | QRectF,
        *,
        start_radius: float = 10.0,
        end_radius: float = 3.0,
        duration_ms: int = 205,
        scrim_alpha: float = 0.25,
        landing_pulse: bool = False,
        solid_backdrop: bool = False,
        on_finished: Callable[[], None] | None = None,
    ) -> bool:
        """Launch an opaque, dirty-rect high-FPS single-pixmap flight from *start_rect* to *end_rect*."""
        parent = self.parentWidget()
        if parent is None or pixmap.isNull():
            if on_finished is not None:
                on_finished()
            return False

        sr = QRectF(start_rect)
        er = QRectF(end_rect)
        if sr.width() < 8 or sr.height() < 8 or er.width() < 8 or er.height() < 8:
            if on_finished is not None:
                on_finished()
            return False

        self._timer.stop()
        self._on_finished = on_finished

        # Pre-scale flying pixmap ONCE with SmoothTransformation so every frame is crisp & sub-millisecond
        if pixmap.width() > self.MAX_FLIGHT_PX or pixmap.height() > self.MAX_FLIGHT_PX:
            self._pixmap = pixmap.scaled(
                self.MAX_FLIGHT_PX,
                self.MAX_FLIGHT_PX,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            self._pixmap = pixmap

        tok = get_active_theme()
        self._backdrop_fill = QColor(tok.loupe_stage_bg if solid_backdrop else tok.stage_bg)
        self._pulse_color = QColor(tok.primary)

        # Capture ONE static snapshot of the destination view so paintEvent NEVER repaints underlying widgets
        self.setVisible(False)
        if solid_backdrop:
            self._backdrop_pm = None
        else:
            snap = parent.grab()
            self._backdrop_pm = snap if not snap.isNull() else None

        self._start_rect = sr
        self._end_rect = er
        self._start_radius = float(start_radius)
        self._end_radius = float(end_radius)
        self._duration_ms = max(90, int(duration_ms))
        self._pulse_ms = 165 if landing_pulse else 0

        self._progress = 0.0
        self._pulse_progress = 0.0
        self._in_pulse = False
        self._first_tick_pending = True
        self._last_dirty_rect = self._bounds_for_progress(0.0)

        self.setGeometry(parent.rect())
        self.setVisible(True)
        self.raise_()
        sync_timer_to_screen(self._timer, self)
        self._clock.start()
        self._timer.start()
        self.update()
        return True

    def _tick(self) -> None:
        elapsed_ms = self._clock.nsecsElapsed() * 1e-6
        if self._first_tick_pending:
            self._first_tick_pending = False
            # Never waste a duplicate 0.0 frame, and never jump past frame 1 if OS delayed first wakeup
            if elapsed_ms > 32.0:
                elapsed_ms = float(self._timer.interval())
                self._clock.start()

        prev_dirty = self._last_dirty_rect
        if not self._in_pulse:
            t = min(1.0, elapsed_ms / float(self._duration_ms))
            self._progress = t
            if t >= 1.0:
                if self._pulse_ms > 0:
                    self._in_pulse = True
                    self._pulse_progress = 0.0
                    self._clock.start()
                    cur_dirty = self._bounds_for_pulse()
                else:
                    self._finish()
                    return
            else:
                cur_dirty = self._bounds_for_progress(t)
        else:
            pt = min(1.0, elapsed_ms / float(self._pulse_ms))
            self._pulse_progress = pt
            if pt >= 1.0:
                self._finish()
                return
            cur_dirty = self._bounds_for_pulse()

        self._last_dirty_rect = cur_dirty
        dirty = cur_dirty if prev_dirty is None else prev_dirty.united(cur_dirty)
        clipped = dirty.intersected(self.rect())
        if not clipped.isEmpty():
            self.update(clipped)
        else:
            self.update()

    def _finish(self) -> None:
        self._timer.stop()
        self._pixmap = None
        self._backdrop_pm = None
        self._in_pulse = False
        self._first_tick_pending = False
        self._last_dirty_rect = None
        self.setVisible(False)
        cb = self._on_finished
        self._on_finished = None
        if cb is not None:
            cb()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap is None or self._pixmap.isNull():
            return

        painter = QPainter(self)
        dirty_rect = event.rect()

        # 1. Dirty-rect opaque backdrop blit (only copies the changed strip, never the full 4K window!)
        if self._backdrop_pm is not None:
            dpr = max(1.0, float(self._backdrop_pm.devicePixelRatio()))
            src = QRectF(
                dirty_rect.x() * dpr,
                dirty_rect.y() * dpr,
                dirty_rect.width() * dpr,
                dirty_rect.height() * dpr,
            )
            painter.drawPixmap(QRectF(dirty_rect), self._backdrop_pm, src)
        elif self._backdrop_fill is not None:
            painter.fillRect(dirty_rect, self._backdrop_fill)

        if self._in_pulse:
            if self._pulse_color is not None:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                fade = (1.0 - self._pulse_progress) ** 1.6
                ring_c = QColor(self._pulse_color)
                ring_c.setAlpha(int(round(fade * 210)))
                expand = self._pulse_progress * 4.0
                rr = self._end_rect.adjusted(-expand, -expand, expand, expand)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(ring_c, 2.2))
                painter.drawRoundedRect(rr, self._end_radius + 2.0, self._end_radius + 2.0)
            return

        t = self._progress
        eased = 1.0 - (1.0 - t) ** 4

        sr = self._start_rect
        er = self._end_rect
        cur_rect = QRectF(
            sr.x() + (er.x() - sr.x()) * eased,
            sr.y() + (er.y() - sr.y()) * eased,
            sr.width() + (er.width() - sr.width()) * eased,
            sr.height() + (er.height() - sr.height()) * eased,
        )
        radius = self._start_radius + (self._end_radius - self._start_radius) * eased

        # 2. Fast subtle mid-flight shadow
        arc = math.sin(math.pi * eased)
        if arc > 0.05:
            sh_c = QColor(0, 0, 0, int(round(arc * 64)))
            sh_off = arc * 7.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sh_c)
            painter.drawRoundedRect(
                cur_rect.adjusted(-2.0, sh_off * 0.25, 2.0, sh_off + 2.0),
                radius + 1.5,
                radius + 1.5,
            )

        # 3. Fast single-pixmap draw (skip expensive QPainterPath clip once nearly flat)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        pm = self._pixmap
        pw = max(1.0, float(pm.width()))
        ph = max(1.0, float(pm.height()))
        scale = max(cur_rect.width() / pw, cur_rect.height() / ph)
        dw = pw * scale
        dh = ph * scale
        draw_r = QRectF(
            cur_rect.center().x() - dw * 0.5,
            cur_rect.center().y() - dh * 0.5,
            dw,
            dh,
        )

        if radius > 4.0:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            clip_path = QPainterPath()
            clip_path.addRoundedRect(cur_rect, radius, radius)
            painter.setClipPath(clip_path)
            painter.drawPixmap(draw_r, pm, QRectF(0.0, 0.0, pw, ph))
            painter.restore()
        else:
            painter.save()
            painter.setClipRect(cur_rect)
            painter.drawPixmap(draw_r, pm, QRectF(0.0, 0.0, pw, ph))
            painter.restore()
