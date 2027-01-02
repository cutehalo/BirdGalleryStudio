"""Contextual Multi-Select Floating Action Dock anchored to the bottom-center of the Photo Grid.

Performance-engineered:
- Pre-renders rounded shadow + pill surface into a cached QPixmap (rebuilt only on resize/theme change).
- Uses a crisp 115ms cubic ease-out glide without calling adjustSize() or style polish during animation.
- Focused batch actions: Auto Species ID, Focus Detection, Dual Compare (highlighted for pairs),
  Repository Ingest, Move to Trash, and Clear Selection.
"""

from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.motion import SpringValue, _consume_dt, sync_timer_to_screen
from bird_gallery.gui.theme import get_active_theme


class SelectionFloatingDock(QFrame):
    """Floating bottom-center pill dock for batch actions when >= 2 grid photos are selected."""

    auto_species_requested = Signal()
    focus_detect_requested = Signal()
    compare_requested = Signal()
    repository_requested = Signal()
    delete_requested = Signal()
    clear_selection_requested = Signal()

    SHADOW_PAD = 10
    BOTTOM_MARGIN = 16
    ANIM_DURATION_MS = 155
    TRAVEL_PX = 16.0

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SelectionFloatingDock")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setVisible(False)

        self._selected_count = 0
        self._target_visible = False
        self._compact = False
        self._last_is_pair: bool | None = None
        self._anchor_x = 0
        self._anchor_base_y = 0
        self._anim_progress = 0.0  # 0.0 = hidden, 1.0 = fully visible
        self._anim_start = 0.0
        self._anim_end = 0.0
        self._spring_prog = SpringValue(0.0, stiffness=330.0, damping=24.0)
        self._pair_pulse = 0.0
        self._first_tick_pending = False
        self._bg_cache_key: tuple | None = None
        self._bg_cache_pm: QPixmap | None = None

        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(12)
        self._timer.timeout.connect(self._tick_motion)

        self._build_ui()
        self.apply_theme()

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(
            self.SHADOW_PAD + 14,
            self.SHADOW_PAD + 6,
            self.SHADOW_PAD + 10,
            self.SHADOW_PAD + 6,
        )
        outer.setSpacing(6)

        self.dot_badge = QLabel("●")
        self.dot_badge.setObjectName("DockAccentDot")
        outer.addWidget(self.dot_badge)

        self.lbl_count = QLabel("已选 0 张")
        self.lbl_count.setObjectName("DockCountLabel")
        self.lbl_count.setMinimumWidth(62)
        outer.addWidget(self.lbl_count)

        self._div1 = self._make_divider()
        outer.addWidget(self._div1)

        self.btn_auto_species = self._make_action_btn("识鸟", "自动框选鸟体并识别鸟种（支持概率筛查）")
        self.btn_auto_species.clicked.connect(self.auto_species_requested.emit)
        outer.addWidget(self.btn_auto_species)

        self.btn_focus = self._make_action_btn("测焦", "对选中照片运行双依据对焦检测")
        self.btn_focus.clicked.connect(self.focus_detect_requested.emit)
        outer.addWidget(self.btn_focus)

        self.btn_compare = self._make_action_btn("对比", "双图同步对比选片 (C)")
        self.btn_compare.clicked.connect(self.compare_requested.emit)
        outer.addWidget(self.btn_compare)

        self.btn_repo = self._make_action_btn("入仓", "将选中照片移动或复制到自定义仓库目录")
        self.btn_repo.clicked.connect(self.repository_requested.emit)
        outer.addWidget(self.btn_repo)

        self._div2 = self._make_divider()
        outer.addWidget(self._div2)

        self.btn_delete = self._make_action_btn("", "移入系统回收站 (Delete)", danger=True)
        self.btn_delete.setFixedWidth(30)
        self.btn_delete.clicked.connect(self.delete_requested.emit)
        outer.addWidget(self.btn_delete)

        self.btn_clear = QPushButton("")
        self.btn_clear.setObjectName("DockCloseBtn")
        self.btn_clear.setFixedSize(26, 26)
        self.btn_clear.setIconSize(QSize(13, 13))
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.setToolTip("取消多选")
        self.btn_clear.clicked.connect(self.clear_selection_requested.emit)
        outer.addWidget(self.btn_clear)

    def _make_divider(self) -> QFrame:
        div = QFrame(self)
        div.setObjectName("DockDivider")
        div.setFixedSize(1, 18)
        return div

    def _make_action_btn(self, label: str, tooltip: str, *, danger: bool = False) -> QPushButton:
        btn = QPushButton(label)
        btn.setObjectName("DockDangerBtn" if danger else "DockActionBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(14, 14))
        btn.setFixedHeight(28)
        return btn

    def apply_theme(self) -> None:
        tok = get_active_theme()
        fg = tok.text_primary

        self.btn_auto_species.setIcon(get_svg_icon("sparkles", color=tok.primary, size=14))
        self.btn_focus.setIcon(get_svg_icon("focus", color=fg, size=14))
        self.btn_compare.setIcon(get_svg_icon("compare", color=fg, size=14))
        self.btn_repo.setIcon(get_svg_icon("folder", color=fg, size=14))
        self.btn_delete.setIcon(get_svg_icon("trash", color="#EF4444", size=14))
        self.btn_clear.setIcon(get_svg_icon("close", color=tok.text_secondary, size=13))

        self.setStyleSheet(
            f"""
            QLabel#DockAccentDot {{
                color: {tok.primary};
                font-size: 9px;
                background: transparent;
            }}
            QLabel#DockCountLabel {{
                color: {tok.text_primary};
                font-size: 12px;
                font-weight: 700;
                background: transparent;
                padding-right: 2px;
            }}
            QFrame#DockDivider {{
                background-color: {tok.border_subtle};
                border: none;
            }}
            QPushButton#DockActionBtn {{
                background-color: transparent;
                color: {tok.text_primary};
                border: 1px solid transparent;
                border-radius: 9px;
                padding: 0px 9px;
                font-size: 12px;
                font-weight: 500;
            }}
            QPushButton#DockActionBtn:hover {{
                background-color: {tok.control_hover_bg};
                border-color: {tok.border_subtle};
            }}
            QPushButton#DockActionBtn[highlighted="true"] {{
                background-color: {tok.primary_container};
                color: {tok.on_primary_container};
                border: 1px solid {tok.primary_border};
                font-weight: 600;
            }}
            QPushButton#DockDangerBtn {{
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 9px;
                padding: 0px;
                min-width: 30px;
                max-width: 30px;
                min-height: 28px;
                max-height: 28px;
            }}
            QPushButton#DockDangerBtn:hover {{
                background-color: rgba(239, 68, 68, 0.16);
                border-color: rgba(239, 68, 68, 0.35);
            }}
            QPushButton#DockCloseBtn {{
                background-color: transparent;
                color: {tok.text_secondary};
                border: 1px solid transparent;
                border-radius: 13px;
                padding: 0px;
                margin: 0px;
                min-width: 26px;
                max-width: 26px;
                min-height: 26px;
                max-height: 26px;
            }}
            QPushButton#DockCloseBtn:hover {{
                background-color: {tok.control_hover_bg};
                border-color: {tok.border_subtle};
                color: {tok.text_primary};
            }}
            """
        )
        self._bg_cache_key = None
        self._bg_cache_pm = None
        self.update()

    def update_selection(self, count: int, *, visible_context: bool = True) -> None:
        """Update selected count and glide the dock in/out cleanly with minimal layout work."""
        new_count = max(0, int(count))
        should_show = visible_context and new_count >= 2
        count_changed = new_count != self._selected_count
        if count_changed:
            self._selected_count = new_count
            self.lbl_count.setText(f"已选 {new_count} 张")

        # Only re-polish btn_compare when pair-highlight state actually transitions
        is_pair = new_count == 2
        if is_pair != self._last_is_pair:
            self._last_is_pair = is_pair
            self.btn_compare.setProperty("highlighted", is_pair)
            st = self.btn_compare.style()
            if st is not None:
                st.unpolish(self.btn_compare)
                st.polish(self.btn_compare)
            if is_pair and self.isVisible():
                self._pair_pulse = 1.0
                if not self._timer.isActive():
                    sync_timer_to_screen(self._timer, self)
                    self._clock.start()
                    self._timer.start()

        if should_show:
            if self._target_visible and self.isVisible():
                if count_changed:
                    self.adjustSize()
                    self.reposition()
                return
            self._target_visible = True
            self.reposition()
            if not self.isVisible():
                self._anim_progress = 0.0
                self.setVisible(True)
            self.raise_()
            self._start_glide(target=1.0)
        else:
            if not self._target_visible:
                return
            self._target_visible = False
            if not self.isVisible():
                self._anim_progress = 0.0
                return
            self._start_glide(target=0.0)

    def _start_glide(self, *, target: float) -> None:
        self._anim_start = self._anim_progress
        self._anim_end = target
        self._spring_prog.snap(self._anim_progress)
        self._spring_prog.set_target(target)
        self._first_tick_pending = True
        sync_timer_to_screen(self._timer, self)
        self._clock.start()
        self._apply_current_glide_pos()
        if not self._timer.isActive():
            self._timer.start()

    def _anchor_bounds(self) -> QRect:
        parent = self.parentWidget()
        if parent is None:
            return QRect(0, 0, 900, 600)
        if isinstance(parent, QAbstractScrollArea) and parent.viewport() is not None:
            return parent.viewport().geometry()
        return parent.rect()

    def _sync_compact_layout(self) -> bool:
        avail_w = self._anchor_bounds().width()
        want_compact = avail_w < 540
        if want_compact != self._compact:
            self._compact = want_compact
            self.btn_auto_species.setText("" if want_compact else "识鸟")
            self.btn_focus.setText("" if want_compact else "测焦")
            self.btn_compare.setText("" if want_compact else "对比")
            self.btn_repo.setText("" if want_compact else "入仓")
            return True
        return False

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self._sync_compact_layout()
        hint = self.sizeHint()
        if hint.width() > 0 and hint.height() > 0 and (hint.width() != self.width() or hint.height() != self.height()):
            self.resize(hint)
            self._bg_cache_key = None
        bounds = self._anchor_bounds()
        self._anchor_x = bounds.left() + max(4, (bounds.width() - self.width()) // 2)
        self._anchor_base_y = bounds.top() + max(4, bounds.height() - self.height() - self.BOTTOM_MARGIN + self.SHADOW_PAD)
        self._apply_current_glide_pos()

    def _apply_current_glide_pos(self) -> None:
        dy = int(round((1.0 - self._anim_progress) * self.TRAVEL_PX))
        new_y = max(4, self._anchor_base_y + dy)
        if self.x() != self._anchor_x or self.y() != new_y:
            self.move(self._anchor_x, new_y)

    def _tick_motion(self) -> None:
        from bird_gallery.gui.motion_preview_18 import is_effect_enabled

        if is_effect_enabled("40_spring_floating_dock"):
            dt = _consume_dt(self._clock)
            active = self._spring_prog.step(dt)
            self._anim_progress = max(0.0, min(1.08, self._spring_prog.value))
            if self._pair_pulse > 0.0:
                self._pair_pulse = max(0.0, self._pair_pulse - dt * 2.8)
                active = True
            self._apply_current_glide_pos()
            if not active:
                self._timer.stop()
                self._anim_progress = self._anim_end
                self._apply_current_glide_pos()
                if not self._target_visible and self._anim_progress <= 0.01:
                    self.setVisible(False)
                    return
            self.update()
            return

        elapsed_ms = self._clock.nsecsElapsed() * 1e-6
        if self._first_tick_pending:
            self._first_tick_pending = False
            if elapsed_ms > 32.0:
                elapsed_ms = float(self._timer.interval())
                self._clock.start()
        t = min(1.0, elapsed_ms / float(self.ANIM_DURATION_MS))
        eased = 1.0 - (1.0 - t) ** 4
        self._anim_progress = self._anim_start + (self._anim_end - self._anim_start) * eased
        self._apply_current_glide_pos()
        if t >= 1.0:
            self._timer.stop()
            self._anim_progress = self._anim_end
            self._apply_current_glide_pos()
            if not self._target_visible and self._anim_progress <= 0.01:
                self.setVisible(False)
                return
        self.update()

    def _ensure_bg_cache(self) -> QPixmap:
        tok = get_active_theme()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (self.width(), self.height(), tok.skin, tok.mode, round(dpr, 2))
        if self._bg_cache_pm is not None and self._bg_cache_key == key:
            return self._bg_cache_pm

        pw = max(1, int(round(self.width() * dpr)))
        ph = max(1, int(round(self.height() * dpr)))
        pm = QPixmap(pw, ph)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        is_dark = tok.mode == "dark"
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pill = QRectF(
            self.SHADOW_PAD,
            self.SHADOW_PAD,
            self.width() - self.SHADOW_PAD * 2,
            self.height() - self.SHADOW_PAD * 2,
        )
        radius = min(20.0, pill.height() * 0.5)

        for spread, s_alpha in ((9, 14), (5, 22), (2, 32)):
            sc = QColor(0, 0, 0, s_alpha if not is_dark else int(s_alpha * 1.65))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sc)
            painter.drawRoundedRect(
                pill.adjusted(-spread * 0.45, -spread * 0.2 + 3, spread * 0.45, spread * 0.65 + 3),
                radius + spread * 0.25,
                radius + spread * 0.25,
            )

        bg = QColor(tok.popup_bg)
        bg.setAlpha(246 if is_dark else 252)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(tok.border_card), 1.05))
        painter.drawRoundedRect(pill, radius, radius)

        glint = QColor(255, 255, 255, 24 if is_dark else 175)
        painter.setPen(QPen(glint, 1.0))
        painter.drawLine(
            QPoint(int(pill.left() + radius), int(pill.top() + 1)),
            QPoint(int(pill.right() - radius), int(pill.top() + 1)),
        )
        painter.end()

        self._bg_cache_key = key
        self._bg_cache_pm = pm
        return pm

    def paintEvent(self, event) -> None:  # noqa: N802
        alpha = max(0.0, min(1.0, self._anim_progress))
        if alpha <= 0.01:
            return
        pm = self._ensure_bg_cache()
        painter = QPainter(self)
        if alpha < 0.99:
            painter.setOpacity(alpha)
        painter.drawPixmap(0, 0, pm)
