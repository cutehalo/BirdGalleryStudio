"""Floating translucent Quick Exposure & Shadow Boost mini-tool for dark-subject bird ID."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.exposure_boost import (
    IDENTITY_EXPOSURE,
    MAX_EXPOSURE_EV,
    MAX_SHADOWS,
    MIN_EXPOSURE_EV,
    MIN_SHADOWS,
    ExposureBoostParams,
)
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.theme import get_active_theme


class _ClickableValueBadge(QLabel):
    """Numeric readout pill that resets its slider when clicked."""

    clicked = Signal()

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class ExposureBoostOverlay(QFrame):
    """Compact non-destructive floating HUD for lifting dark bird subjects during Loupe inspection."""

    params_changed = Signal(object, bool)  # (ExposureBoostParams, immediate)
    compare_toggled = Signal(bool)         # True while user holds Compare Original button
    auto_boost_requested = Signal()
    ai_identify_requested = Signal()
    ai_sync_toggled = Signal(bool)
    keep_across_photos_toggled = Signal(bool)
    closed_requested = Signal()

    _PANEL_WIDTH = 312

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExposureBoostOverlay")
        self.setFixedWidth(self._PANEL_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._updating_ui = False
        self._ai_available = False
        self._build_ui()
        self.apply_theme()
        self.setVisible(False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(13, 11, 13, 12)
        root.setSpacing(9)

        # ---- Header Row ----
        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        self.lbl_icon = QLabel()
        self.lbl_icon.setFixedSize(16, 16)
        hdr.addWidget(self.lbl_icon)

        self.lbl_title = QLabel("曝光快速提亮")
        self.lbl_title.setObjectName("ExposureOverlayTitle")
        hdr.addWidget(self.lbl_title)

        self.lbl_non_destructive = QLabel("仅预览")
        self.lbl_non_destructive.setObjectName("ExposureOverlayHintPill")
        self.lbl_non_destructive.setToolTip("仅用于当前看图与辅助识鸟，绝不修改磁盘上的原始照片")
        hdr.addWidget(self.lbl_non_destructive)

        hdr.addStretch(1)

        self.btn_keep = QPushButton("切图保持")
        self.btn_keep.setObjectName("ExposureMiniToggleBtn")
        self.btn_keep.setCheckable(True)
        self.btn_keep.setChecked(False)
        self.btn_keep.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_keep.setToolTip(
            "开启后切换上一张/下一张时保留当前提亮参数（适合连续浏览同一组逆光连拍）；\n"
            "关闭时切图自动归零，避免下一张正常照片过曝"
        )
        self.btn_keep.toggled.connect(self.keep_across_photos_toggled.emit)
        hdr.addWidget(self.btn_keep)

        self.btn_close = QPushButton("×")
        self.btn_close.setObjectName("ExposureCloseBtn")
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("收起悬浮面板（快捷键 L；已设置的提亮效果会继续保留）")
        self.btn_close.clicked.connect(self.closed_requested.emit)
        hdr.addWidget(self.btn_close)
        root.addLayout(hdr)

        # ---- Quick Preset Pills ----
        presets_row = QHBoxLayout()
        presets_row.setSpacing(5)

        self.btn_preset_auto = QPushButton("智能提亮")
        self.btn_preset_auto.setObjectName("ExposurePresetPrimaryBtn")
        self.btn_preset_auto.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preset_auto.setToolTip("自动分析当前主体（如有框选则优先分析框内暗部）并匹配最佳提亮参数")
        self.btn_preset_auto.clicked.connect(self.auto_boost_requested.emit)
        presets_row.addWidget(self.btn_preset_auto, 3)

        self.btn_preset_15 = QPushButton("+1.5")
        self.btn_preset_30 = QPushButton("+3.0")
        self.btn_preset_backlit = QPushButton("逆光暗部")
        for btn, tip, ev, sh in (
            (self.btn_preset_15, "轻度提亮 (+1.5 EV, 暗部 +25)", 1.5, 25),
            (self.btn_preset_30, "强力提亮 (+3.0 EV, 暗部 +45)", 3.0, 45),
            (self.btn_preset_backlit, "专治逆光黑剪影 (+1.6 EV, 暗部 +85，保护天空高光)", 1.6, 85),
        ):
            btn.setObjectName("ExposurePresetBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, e=ev, s=sh: self.set_params(ExposureBoostParams(e, s), emit=True))
            presets_row.addWidget(btn, 2 if btn is not self.btn_preset_backlit else 3)
        root.addLayout(presets_row)

        # ---- Slider 1: Exposure EV (-2.0 .. +4.0) ----
        ev_hdr = QHBoxLayout()
        ev_hdr.setSpacing(4)
        self.lbl_ev_name = QLabel("曝光补偿 (EV)")
        self.lbl_ev_name.setObjectName("ExposureFieldLabel")
        ev_hdr.addWidget(self.lbl_ev_name)
        ev_hdr.addStretch(1)
        self.lbl_ev_val = _ClickableValueBadge("0.0 EV")
        self.lbl_ev_val.setObjectName("ExposureValueBadge")
        self.lbl_ev_val.setToolTip("点击可将曝光补偿重置为 0.0 EV")
        self.lbl_ev_val.clicked.connect(self._reset_ev_only)
        ev_hdr.addWidget(self.lbl_ev_val)
        root.addLayout(ev_hdr)

        self.slider_ev = QSlider(Qt.Orientation.Horizontal)
        self.slider_ev.setRange(int(round(MIN_EXPOSURE_EV * 10)), int(round(MAX_EXPOSURE_EV * 10)))
        self.slider_ev.setSingleStep(1)
        self.slider_ev.setPageStep(5)
        self.slider_ev.setValue(0)
        self.slider_ev.setToolTip("整体拉高或压低曝光（-2.0 ~ +4.0 EV），高光区域带平滑保护")
        self.slider_ev.valueChanged.connect(self._on_slider_changed)
        self.slider_ev.sliderReleased.connect(self._on_slider_released)
        root.addWidget(self.slider_ev)

        # ---- Slider 2: Shadow Recovery (0 .. 100) ----
        sh_hdr = QHBoxLayout()
        sh_hdr.setSpacing(4)
        self.lbl_sh_name = QLabel("暗部提亮")
        self.lbl_sh_name.setObjectName("ExposureFieldLabel")
        sh_hdr.addWidget(self.lbl_sh_name)
        sh_hdr.addStretch(1)
        self.lbl_sh_val = _ClickableValueBadge("0")
        self.lbl_sh_val.setObjectName("ExposureValueBadge")
        self.lbl_sh_val.setToolTip("点击可将暗部提亮重置为 0")
        self.lbl_sh_val.clicked.connect(self._reset_shadows_only)
        sh_hdr.addWidget(self.lbl_sh_val)
        root.addLayout(sh_hdr)

        self.slider_shadows = QSlider(Qt.Orientation.Horizontal)
        self.slider_shadows.setRange(MIN_SHADOWS, MAX_SHADOWS)
        self.slider_shadows.setSingleStep(5)
        self.slider_shadows.setPageStep(15)
        self.slider_shadows.setValue(0)
        self.slider_shadows.setToolTip("定向提亮极暗羽色细节（眼圈/眉纹/翼斑/跗跖），尽量不拉爆亮背景")
        self.slider_shadows.valueChanged.connect(self._on_slider_changed)
        self.slider_shadows.sliderReleased.connect(self._on_slider_released)
        root.addWidget(self.slider_shadows)

        # ---- AI Bird ID Sync Toggle ----
        from bird_gallery.gui.motion_preview_18 import LiquidToggleCheckBox

        self.chk_sync_ai = LiquidToggleCheckBox("AI 识鸟同步使用当前提亮画面")
        self.chk_sync_ai.setObjectName("ExposureAiSyncCheck")
        self.chk_sync_ai.setChecked(True)
        self.chk_sync_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_sync_ai.setToolTip("开启后，在右侧点「识别整图」或大图框选小鸟时，会自动把提亮后的画面送给 BirdTrace 识别")
        self.chk_sync_ai.toggled.connect(self.ai_sync_toggled.emit)
        self.chk_sync_ai.setVisible(False)
        root.addWidget(self.chk_sync_ai)

        # ---- Footer Action Row ----
        footer = QHBoxLayout()
        footer.setSpacing(6)

        self.btn_compare = QPushButton("按住对比")
        self.btn_compare.setObjectName("ExposureFooterBtn")
        self.btn_compare.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_compare.setToolTip("按住鼠标左键暂时查看原始曝光，松手恢复提亮效果")
        self.btn_compare.pressed.connect(lambda: self.compare_toggled.emit(True))
        self.btn_compare.released.connect(lambda: self.compare_toggled.emit(False))
        footer.addWidget(self.btn_compare, 1)

        self.btn_reset = QPushButton("重置")
        self.btn_reset.setObjectName("ExposureFooterBtn")
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.setToolTip("恢复原图默认曝光（0.0 EV / 暗部 0）")
        self.btn_reset.clicked.connect(self.reset_params)
        footer.addWidget(self.btn_reset, 1)

        self.btn_ai_identify = QPushButton("提亮识鸟")
        self.btn_ai_identify.setObjectName("ExposureAiRunBtn")
        self.btn_ai_identify.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_identify.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_ai_identify.setToolTip("立即使用当前提亮效果运行离线 AI 识鸟（如有框选则识别框选区域）")
        self.btn_ai_identify.clicked.connect(self.ai_identify_requested.emit)
        self.btn_ai_identify.setVisible(False)
        footer.addWidget(self.btn_ai_identify, 2)

        root.addLayout(footer)
        self._sync_value_labels()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        # Absorb wheel events on the floating card so scrolling does not zoom the canvas underneath
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()

    def hideEvent(self, event) -> None:  # noqa: N802
        # Always release original-compare bypass if the panel is hidden while holding the button
        self.compare_toggled.emit(False)
        super().hideEvent(event)

    def set_ai_available(self, available: bool) -> None:
        self._ai_available = bool(available)
        self.chk_sync_ai.setVisible(self._ai_available)
        self.btn_ai_identify.setVisible(self._ai_available)
        self.adjustSize()

    def ai_sync_enabled(self) -> bool:
        return bool(self.chk_sync_ai.isChecked())

    def keep_across_photos(self) -> bool:
        return bool(self.btn_keep.isChecked())

    def set_keep_across_photos(self, keep: bool) -> None:
        self.btn_keep.setChecked(bool(keep))

    def current_params(self) -> ExposureBoostParams:
        return ExposureBoostParams(
            exposure_ev=self.slider_ev.value() / 10.0,
            shadows=self.slider_shadows.value(),
        ).clamped()

    def set_params(self, params: ExposureBoostParams, *, emit: bool = False) -> None:
        c = params.clamped()
        self._updating_ui = True
        try:
            self.slider_ev.setValue(int(round(c.exposure_ev * 10)))
            self.slider_shadows.setValue(int(c.shadows))
            self._sync_value_labels()
        finally:
            self._updating_ui = False
        if emit:
            self.params_changed.emit(c, True)

    def reset_params(self) -> None:
        self.set_params(IDENTITY_EXPOSURE, emit=True)

    def _reset_ev_only(self) -> None:
        cur = self.current_params()
        self.set_params(ExposureBoostParams(0.0, cur.shadows), emit=True)

    def _reset_shadows_only(self) -> None:
        cur = self.current_params()
        self.set_params(ExposureBoostParams(cur.exposure_ev, 0), emit=True)

    def _sync_value_labels(self) -> None:
        p = self.current_params()
        if abs(p.exposure_ev) < 1e-3:
            self.lbl_ev_val.setText("0.0 EV")
        else:
            self.lbl_ev_val.setText(f"{p.exposure_ev:+.1f} EV")
        self.lbl_sh_val.setText(f"+{p.shadows}" if p.shadows > 0 else "0")
        has_boost = not p.is_identity
        self.btn_compare.setEnabled(has_boost)
        self.btn_reset.setEnabled(has_boost)

    def _on_slider_changed(self, _value: int) -> None:
        self._sync_value_labels()
        if self._updating_ui:
            return
        is_dragging = self.slider_ev.isSliderDown() or self.slider_shadows.isSliderDown()
        self.params_changed.emit(self.current_params(), not is_dragging)

    def _on_slider_released(self) -> None:
        if self._updating_ui:
            return
        self.params_changed.emit(self.current_params(), True)

    def apply_theme(self) -> None:
        tok = get_active_theme()
        self.lbl_icon.setPixmap(get_svg_icon("sun", color=tok.primary, size=15).pixmap(QSize(15, 15)))
        if tok.is_dark:
            panel_bg = "rgba(18, 24, 32, 232)"
            panel_border = "rgba(255, 255, 255, 34)"
            pill_bg = "rgba(255, 255, 255, 16)"
            pill_hover = "rgba(255, 255, 255, 28)"
            groove_bg = "rgba(255, 255, 255, 28)"
            hint_bg = "rgba(255, 255, 255, 14)"
        else:
            panel_bg = "rgba(252, 251, 248, 242)"
            panel_border = "rgba(24, 37, 32, 34)"
            pill_bg = "rgba(24, 37, 32, 12)"
            pill_hover = "rgba(24, 37, 32, 22)"
            groove_bg = "rgba(24, 37, 32, 24)"
            hint_bg = "rgba(24, 37, 32, 10)"

        self.setStyleSheet(
            f"""
            QFrame#ExposureBoostOverlay {{
                background-color: {panel_bg};
                border: 1px solid {panel_border};
                border-radius: 13px;
            }}
            QLabel#ExposureOverlayTitle {{
                color: {tok.text_primary};
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#ExposureOverlayHintPill {{
                color: {tok.text_muted};
                background-color: {hint_bg};
                border-radius: 6px;
                padding: 1px 6px;
                font-size: 10px;
                font-weight: 600;
            }}
            QLabel#ExposureFieldLabel {{
                color: {tok.text_secondary};
                font-size: 11px;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#ExposureValueBadge {{
                color: {tok.text_primary};
                background-color: {pill_bg};
                border-radius: 6px;
                padding: 1px 7px;
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton#ExposureCloseBtn {{
                color: {tok.text_muted};
                background: transparent;
                border: none;
                border-radius: 6px;
                font-size: 15px;
                font-weight: 700;
                padding: 0px;
            }}
            QPushButton#ExposureCloseBtn:hover {{
                color: {tok.text_primary};
                background-color: {pill_hover};
            }}
            QPushButton#ExposureMiniToggleBtn {{
                color: {tok.text_secondary};
                background-color: {pill_bg};
                border: 1px solid transparent;
                border-radius: 7px;
                padding: 2px 7px;
                font-size: 10px;
                font-weight: 600;
            }}
            QPushButton#ExposureMiniToggleBtn:hover {{
                background-color: {pill_hover};
                color: {tok.text_primary};
            }}
            QPushButton#ExposureMiniToggleBtn:checked {{
                color: {tok.on_primary};
                background-color: {tok.primary};
                border-color: {tok.primary};
            }}
            QPushButton#ExposurePresetBtn, QPushButton#ExposureFooterBtn {{
                color: {tok.text_primary};
                background-color: {pill_bg};
                border: 1px solid {panel_border};
                border-radius: 8px;
                padding: 4px 4px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#ExposurePresetBtn:hover, QPushButton#ExposureFooterBtn:hover {{
                background-color: {pill_hover};
            }}
            QPushButton#ExposureFooterBtn:disabled {{
                color: {tok.text_muted};
                opacity: 0.45;
            }}
            QPushButton#ExposurePresetPrimaryBtn, QPushButton#ExposureAiRunBtn {{
                color: {tok.on_primary};
                background-color: {tok.primary};
                border: 1px solid {tok.primary};
                border-radius: 8px;
                padding: 4px 8px;
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton#ExposurePresetPrimaryBtn:hover, QPushButton#ExposureAiRunBtn:hover {{
                background-color: {tok.primary_hover};
                border-color: {tok.primary_hover};
            }}
            QCheckBox#ExposureAiSyncCheck {{
                color: {tok.text_secondary};
                font-size: 11px;
                spacing: 6px;
                background: transparent;
            }}
            QSlider::groove:horizontal {{
                height: 4px;
                background: {groove_bg};
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {tok.primary};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 7px;
                background: {tok.primary};
                border: 2px solid {tok.card_bg};
            }}
            QSlider::handle:horizontal:hover {{
                background: {tok.primary_hover};
            }}
            """
        )
