"""Dedicated Preferences / Settings studio dialog for stacking, gallery display, theme, and updates."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, QThread, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.birdtrace_ai import (
    BIRDTRACE_LICENSE_LABEL,
    download_birdtrace_model,
    get_birdtrace_status,
    import_birdtrace_from_folder,
    uninstall_birdtrace_model,
)
from bird_gallery.external_editor import (
    AUTO_SYNC_EDITED_SETTING_KEY,
    ExternalEditorConfig,
    detect_installed_editors,
    load_external_editors,
    save_external_editors,
)
from bird_gallery.focus_point import (
    FOCUS_SIZE_LARGE,
    FOCUS_SIZE_MEDIUM,
    FOCUS_SIZE_SMALL,
    FOCUS_STYLE_AUTO,
    FOCUS_STYLE_CANON,
    FOCUS_STYLE_NIKON,
    FOCUS_STYLE_SONY,
    normalize_focus_point_size,
    normalize_focus_point_style,
)
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.theme import (
    THEME_CYCLE_ORDER,
    apply_window_theme_chrome,
    get_active_theme,
    get_theme_display_name,
    normalize_skin_mode,
)
from bird_gallery.gui.update_dialog import UpdateCheckWorker
from bird_gallery.stacking import DEFAULT_BURST_GAP_MS
from bird_gallery.taxonomy import (
    TAXONOMY_STANDARD_AVILIST,
    TAXONOMY_STANDARD_ZHENG4,
    normalize_taxonomy_standard,
)
from bird_gallery.updater import APP_VERSION, UpdateCheckResult


def _make_toggle_button(initial: bool) -> QPushButton:
    """Create a high-contrast pill toggle button that explicitly displays ✓ 已开启 / 已关闭."""
    btn = QPushButton()
    btn.setObjectName("SettingToggleBtn")
    btn.setCheckable(True)
    btn.setChecked(bool(initial))
    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _sync_text(checked: bool) -> None:
        btn.setText("✓ 已开启" if checked else "已关闭")

    _sync_text(bool(initial))
    btn.toggled.connect(_sync_text)
    return btn


class _BirdTraceDownloadWorker(QThread):
    """Downloads BirdTrace-FastViT-MA36-10K ONNX + classes.json off the UI thread."""

    progress_changed = Signal(str, int, int)  # (file_label, downloaded_bytes, total_bytes)
    finished_ok = Signal(object)              # BirdTraceModelStatus
    failed = Signal(str)

    def __init__(self, data_dir: Path | None, mirror: str = "hf", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data_dir = data_dir
        self._mirror = mirror
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            status = download_birdtrace_model(
                data_dir=self._data_dir,
                mirror=self._mirror,
                on_progress=lambda label, done, total: self.progress_changed.emit(label, done, total),
                should_cancel=lambda: self._cancelled,
            )
            self.finished_ok.emit(status)
        except Exception as exc:
            self.failed.emit(str(exc))


class SettingsDialog(QDialog):
    """Unified Settings module for stacking rules, gallery presentation, themes, AI models, and updates."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        stack_bursts: bool = True,
        burst_gap_ms: int = DEFAULT_BURST_GAP_MS,
        ui_skin: str = "studio",
        ui_mode: str = "dark",
        ui_style_preset: str = "classic",
        taxonomy_standard: str = TAXONOMY_STANDARD_AVILIST,
        show_focus_point: bool = False,
        focus_point_style: str = FOCUS_STYLE_AUTO,
        focus_point_size: str = FOCUS_SIZE_SMALL,
        auto_check_updates: bool = True,
        skipped_update_tag: str = "",
        ai_model_data_dir: Path | None = None,
        on_toggle_bursts: Callable[[bool], None] | None = None,
        on_change_burst_gap_ms: Callable[[int], None] | None = None,
        on_rescan_burst_meta: Callable[[], None] | None = None,
        on_select_theme: Callable[[str, str], None] | None = None,
        on_select_ui_style_preset: Callable[[str], None] | None = None,
        on_select_taxonomy_standard: Callable[[str], None] | None = None,
        on_toggle_show_focus_point: Callable[[bool], None] | None = None,
        on_select_focus_point_style: Callable[[str], None] | None = None,
        on_select_focus_point_size: Callable[[str], None] | None = None,
        on_toggle_auto_check_updates: Callable[[bool], None] | None = None,
        on_clear_skipped_update: Callable[[], None] | None = None,
        on_update_check_result: Callable[[UpdateCheckResult], bool] | None = None,
        on_ai_model_changed: Callable[[], None] | None = None,
        db=None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._on_toggle_bursts = on_toggle_bursts
        self._on_change_burst_gap_ms = on_change_burst_gap_ms
        self._on_rescan_burst_meta = on_rescan_burst_meta
        self._on_select_theme = on_select_theme
        self._on_select_ui_style_preset = on_select_ui_style_preset
        self._on_select_taxonomy_standard = on_select_taxonomy_standard
        self._on_toggle_show_focus_point = on_toggle_show_focus_point
        self._on_select_focus_point_style = on_select_focus_point_style
        self._on_select_focus_point_size = on_select_focus_point_size
        self._on_toggle_auto_check_updates = on_toggle_auto_check_updates
        self._on_clear_skipped_update = on_clear_skipped_update
        self._on_update_check_result = on_update_check_result
        self._on_ai_model_changed = on_ai_model_changed
        self._ai_model_data_dir = ai_model_data_dir

        self._skipped_update_tag = (skipped_update_tag or "").strip()
        self._cur_skin, self._cur_mode = normalize_skin_mode(ui_skin, ui_mode)
        self._cur_style_preset = (ui_style_preset or "classic").strip().lower()
        self._cur_taxonomy_standard = normalize_taxonomy_standard(taxonomy_standard)
        self._cur_focus_style = normalize_focus_point_style(focus_point_style)
        self._cur_focus_size = normalize_focus_point_size(focus_point_size)
        self._manual_update_worker: UpdateCheckWorker | None = None
        self._ai_download_worker: _BirdTraceDownloadWorker | None = None

        self.setWindowTitle("偏好设置 · 鸟羽集")
        self.setMinimumSize(660, 520)
        self.resize(700, 580)
        apply_window_theme_chrome(self)

        self._build_ui(
            stack_bursts=stack_bursts,
            burst_gap_ms=burst_gap_ms,
            ui_style_preset=self._cur_style_preset,
            taxonomy_standard=self._cur_taxonomy_standard,
            show_focus_point=show_focus_point,
            focus_point_style=self._cur_focus_style,
            focus_point_size=self._cur_focus_size,
            auto_check_updates=auto_check_updates,
        )
        self._refresh_icons()

    def _build_section_card(self, icon_name: str, title: str, subtitle: str) -> tuple[QFrame, QVBoxLayout, QLabel]:
        card = QFrame()
        card.setObjectName("InspectorCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(18, 18)
        icon_lbl.setProperty("iconName", icon_name)
        hdr.addWidget(icon_lbl)

        title_lbl = QLabel(title)
        title_lbl.setObjectName("CardTitle")
        hdr.addWidget(title_lbl)

        sub_lbl = QLabel(subtitle)
        sub_lbl.setObjectName("MutedHintLabel")
        hdr.addWidget(sub_lbl)
        hdr.addStretch(1)
        v.addLayout(hdr)
        return card, v, icon_lbl

    def _add_divider(self, layout: QVBoxLayout) -> None:
        div = QFrame()
        div.setObjectName("SettingRowDivider")
        layout.addWidget(div)

    def _add_setting_row(
        self,
        layout: QVBoxLayout,
        title: str,
        description: str,
        control: QWidget,
    ) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(14)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        lbl_t = QLabel(title)
        lbl_t.setObjectName("SecondaryBodyLabel")
        lbl_t.setStyleSheet("font-weight: 600; background: transparent;")
        left.addWidget(lbl_t)

        lbl_d = QLabel(description)
        lbl_d.setObjectName("MutedHintLabel")
        lbl_d.setWordWrap(True)
        left.addWidget(lbl_d)

        row.addLayout(left, 1)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(row)
        return row

    def _build_ui(
        self,
        *,
        stack_bursts: bool,
        burst_gap_ms: int,
        ui_style_preset: str,
        taxonomy_standard: str,
        show_focus_point: bool,
        focus_point_style: str,
        focus_point_size: str,
        auto_check_updates: bool,
    ) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        # Scrollable cards body
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_v = QVBoxLayout(body)
        body_v.setContentsMargins(0, 0, 6, 0)
        body_v.setSpacing(14)

        self._section_icon_labels: list[QLabel] = []

        # ---- Card 1: 连拍堆叠与浏览 ----
        card_stack, v_stack, ic_stack = self._build_section_card(
            "layers",
            "连拍堆叠与浏览",
            "管理相机连拍堆叠与存量连拍信息扫描规则",
        )
        self._section_icon_labels.append(ic_stack)

        self.btn_stack_bursts = _make_toggle_button(stack_bursts)
        self.btn_stack_bursts.toggled.connect(self._handle_bursts_toggled)
        self._add_setting_row(
            v_stack,
            "合并连拍照片堆叠",
            "对已导入图库的照片，优先依据相机原生连拍组（如索尼 BurstUUID）及毫秒间隔折叠连拍卡片（不拖慢浏览磁盘速度）；按 S 展开/收起，按 C 同步对比整组。",
            self.btn_stack_bursts,
        )

        self._add_divider(v_stack)

        self.spin_burst_gap_ms = QSpinBox()
        self.spin_burst_gap_ms.setRange(300, 5000)
        self.spin_burst_gap_ms.setSingleStep(100)
        self.spin_burst_gap_ms.setSuffix(" ms")
        clamped_gap = max(300, min(5000, int(burst_gap_ms or DEFAULT_BURST_GAP_MS)))
        self.spin_burst_gap_ms.setValue(clamped_gap)
        self.spin_burst_gap_ms.setFixedWidth(108)
        self.spin_burst_gap_ms.setEnabled(bool(stack_bursts))
        self.spin_burst_gap_ms.valueChanged.connect(self._handle_burst_gap_changed)
        self._add_setting_row(
            v_stack,
            "连拍时间间隔阈值（兜底判定）",
            "当照片未写入相机原生连拍组标签时，同机相邻照片拍摄间隔小于此值自动归为同组连拍（默认 1000 ms）。",
            self.spin_burst_gap_ms,
        )

        self._add_divider(v_stack)

        self.btn_rescan_burst_meta = QPushButton("立即扫描")
        self.btn_rescan_burst_meta.setObjectName("SubtleActionBtn")
        self.btn_rescan_burst_meta.setIconSize(QSize(14, 14))
        self.btn_rescan_burst_meta.setMinimumWidth(96)
        self.btn_rescan_burst_meta.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rescan_burst_meta.clicked.connect(self._handle_rescan_burst_clicked)
        self._add_setting_row(
            v_stack,
            "补刷存量照片相机连拍信息",
            "为图库中已导入的旧照片后台补读相机原生连拍组 UUID、连拍序号与毫秒时间，无需重新导入。",
            self.btn_rescan_burst_meta,
        )

        self.lbl_rescan_hint = QLabel("")
        self.lbl_rescan_hint.setObjectName("AccentSecondaryLabel")
        self.lbl_rescan_hint.setVisible(False)
        v_stack.addWidget(self.lbl_rescan_hint)

        body_v.addWidget(card_stack)

        # ---- Card 2: 画廊显示与外观 ----
        card_display, v_display, ic_display = self._build_section_card(
            "theme",
            "画廊显示与外观",
            "自定义宋韵配色主题与网格照片墙风格",
        )
        self._section_icon_labels.append(ic_display)

        theme_wrap = QWidget()
        theme_h = QHBoxLayout(theme_wrap)
        theme_h.setContentsMargins(0, 0, 0, 0)
        theme_h.setSpacing(6)
        self.theme_btn_group = QButtonGroup(self)
        self.theme_btn_group.setExclusive(True)
        self.theme_buttons: dict[tuple[str, str], QPushButton] = {}
        for idx, (skin, mode) in enumerate(THEME_CYCLE_ORDER):
            label = get_theme_display_name(skin, mode)
            btn = QPushButton(label)
            btn.setObjectName("ThemeChoiceBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setChecked((skin, mode) == (self._cur_skin, self._cur_mode))
            btn.clicked.connect(lambda _chk=False, s=skin, m=mode: self._handle_theme_selected(s, m))
            self.theme_btn_group.addButton(btn, idx)
            self.theme_buttons[(skin, mode)] = btn
            theme_h.addWidget(btn)

        self._add_setting_row(
            v_display,
            "宋韵配色主题",
            "提供「青瓷 / 宣纸」双浅色与「松烟 / 玄墨」双深色高对比主题，实时生效。",
            theme_wrap,
        )

        self._add_divider(v_display)

        from bird_gallery.gui.liquid_glass import is_liquid_glass_supported

        glass_supported = is_liquid_glass_supported()
        effective_preset = ui_style_preset
        if effective_preset == "liquid_glass" and not glass_supported:
            effective_preset = "softo"

        style_wrap = QWidget()
        style_h = QHBoxLayout(style_wrap)
        style_h.setContentsMargins(0, 0, 0, 0)
        style_h.setSpacing(6)
        self.style_btn_group = QButtonGroup(self)
        self.style_btn_group.setExclusive(True)
        self.style_preset_buttons: dict[str, QPushButton] = {}
        style_choices: list[tuple[str, str]] = [
            ("classic", "原版经典"),
            ("softo", "Softo 柔浮岛"),
        ]
        if glass_supported:
            style_choices.append(("liquid_glass", "琉璃 · 液态玻璃"))
        for idx, (preset_key, preset_label) in enumerate(style_choices):
            sbtn = QPushButton(preset_label)
            sbtn.setObjectName("ThemeChoiceBtn")
            sbtn.setCheckable(True)
            sbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            sbtn.setChecked(preset_key == effective_preset)
            sbtn.clicked.connect(lambda _chk=False, pk=preset_key: self._handle_style_preset_selected(pk))
            self.style_btn_group.addButton(sbtn, idx)
            self.style_preset_buttons[preset_key] = sbtn
            style_h.addWidget(sbtn)

        self._add_setting_row(
            v_display,
            "界面材质风格" if glass_supported else "界面控件风格",
            (
                "macOS 原生「琉璃 · 液态玻璃」为顶栏、侧栏、浮岛胶囊与卡片启用系统级原生通透毛玻璃折射，同时保持照片画布 100% 实底色准。"
                if glass_supported
                else "在「原版经典」与「Softo 柔浮岛」圆角控件风格间即时切换；可在「工具箱 → UI 控件设计工坊」中深度微调圆角与间距。"
            ),
            style_wrap,
        )

        self._add_divider(v_display)

        tax_wrap = QWidget()
        tax_h = QHBoxLayout(tax_wrap)
        tax_h.setContentsMargins(0, 0, 0, 0)
        tax_h.setSpacing(6)
        self.taxonomy_btn_group = QButtonGroup(self)
        self.taxonomy_btn_group.setExclusive(True)
        self.taxonomy_buttons: dict[str, QPushButton] = {}
        for idx, (std_key, std_label) in enumerate(
            (
                (TAXONOMY_STANDARD_AVILIST, "AviList（默认）"),
                (TAXONOMY_STANDARD_ZHENG4, "郑四版"),
            )
        ):
            tbtn = QPushButton(std_label)
            tbtn.setObjectName("ThemeChoiceBtn")
            tbtn.setCheckable(True)
            tbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            tbtn.setChecked(std_key == taxonomy_standard)
            tbtn.clicked.connect(lambda _chk=False, s=std_key: self._handle_taxonomy_selected(s))
            self.taxonomy_btn_group.addButton(tbtn, idx)
            self.taxonomy_buttons[std_key] = tbtn
            tax_h.addWidget(tbtn)

        self._add_setting_row(
            v_display,
            "鸟种名录显示体系",
            "同步控制鸟种图鉴（1508种）、地区统计、左侧鸟种树与右侧信息栏的鸟名显示；观鸟记录导出仍按「观鸟记录中心=郑四版 / eBird=AviList」输出。",
            tax_wrap,
        )

        self._add_divider(v_display)

        self.btn_show_focus_point = _make_toggle_button(show_focus_point)
        self.btn_show_focus_point.toggled.connect(self._handle_show_focus_point_toggled)
        self._add_setting_row(
            v_display,
            "查看界面显示相机对焦点",
            "在单图查看界面叠加显示相机原始对焦框（兼容索尼 ARW/JPG、佳能 CR3/CR2/JPG、尼康 NEF/JPG、富士 RAF、奥林巴斯 ORF、松下 RW2 原片；放大至 1:1 数毛时自动跟随缩放）。",
            self.btn_show_focus_point,
        )

        self._add_divider(v_display)

        fstyle_wrap = QWidget()
        fstyle_h = QHBoxLayout(fstyle_wrap)
        fstyle_h.setContentsMargins(0, 0, 0, 0)
        fstyle_h.setSpacing(6)
        self.focus_style_btn_group = QButtonGroup(self)
        self.focus_style_btn_group.setExclusive(True)
        self.focus_style_buttons: dict[str, QPushButton] = {}
        for idx, (st_key, st_label) in enumerate(
            (
                (FOCUS_STYLE_AUTO, "自动按机身"),
                (FOCUS_STYLE_SONY, "索尼绿框"),
                (FOCUS_STYLE_NIKON, "尼康红框"),
                (FOCUS_STYLE_CANON, "佳能蓝括弧"),
            )
        ):
            fbtn = QPushButton(st_label)
            fbtn.setObjectName("ThemeChoiceBtn")
            fbtn.setCheckable(True)
            fbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            fbtn.setChecked(st_key == focus_point_style)
            fbtn.setEnabled(bool(show_focus_point))
            fbtn.clicked.connect(lambda _chk=False, k=st_key: self._handle_focus_style_selected(k))
            self.focus_style_btn_group.addButton(fbtn, idx)
            self.focus_style_buttons[st_key] = fbtn
            fstyle_h.addWidget(fbtn)

        self._add_setting_row(
            v_display,
            "对焦点外观样式",
            "默认「自动按机身」会根据 EXIF 品牌自动匹配（索尼翠绿方框 / 尼康朱红方框 / 佳能青蓝四角括弧），也可手动固定喜欢的相机取景器风格。",
            fstyle_wrap,
        )

        self._add_divider(v_display)

        fsize_wrap = QWidget()
        fsize_h = QHBoxLayout(fsize_wrap)
        fsize_h.setContentsMargins(0, 0, 0, 0)
        fsize_h.setSpacing(6)
        self.focus_size_btn_group = QButtonGroup(self)
        self.focus_size_btn_group.setExclusive(True)
        self.focus_size_buttons: dict[str, QPushButton] = {}
        for idx, (sz_key, sz_label) in enumerate(
            (
                (FOCUS_SIZE_SMALL, "小（鸟眼极简）"),
                (FOCUS_SIZE_MEDIUM, "中（精巧）"),
                (FOCUS_SIZE_LARGE, "大（标准）"),
            )
        ):
            zbtn = QPushButton(sz_label)
            zbtn.setObjectName("ThemeChoiceBtn")
            zbtn.setCheckable(True)
            zbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            zbtn.setChecked(sz_key == focus_point_size)
            zbtn.setEnabled(bool(show_focus_point))
            zbtn.clicked.connect(lambda _chk=False, k=sz_key: self._handle_focus_size_selected(k))
            self.focus_size_btn_group.addButton(zbtn, idx)
            self.focus_size_buttons[sz_key] = zbtn
            fsize_h.addWidget(zbtn)

        self._add_setting_row(
            v_display,
            "对焦点框大小",
            "调整对焦框的显示尺寸，默认「小（精巧）」居中镂空设计，方便远景小鸟与数毛时看清鸟眼细节。",
            fsize_wrap,
        )

        body_v.addWidget(card_display)

        # ---- Card 3: 离线 AI 识鸟模型（可选，不安装不占空间、不显示右侧识鸟区） ----
        card_ai, v_ai, ic_ai = self._build_section_card(
            "sparkles",
            "离线 AI 识鸟模型（可选）",
            "BirdTrace-FastViT-MA36-10K · 约 222 MB",
        )
        self._section_icon_labels.append(ic_ai)

        self.lbl_ai_model_status = QLabel("")
        self.lbl_ai_model_status.setObjectName("SecondaryBodyLabel")
        self.lbl_ai_model_status.setWordWrap(True)
        v_ai.addWidget(self.lbl_ai_model_status)

        ai_ctrl_row = QHBoxLayout()
        ai_ctrl_row.setSpacing(8)

        self.combo_ai_mirror = QComboBox()
        self.combo_ai_mirror.addItem("Hugging Face 官方源", "hf")
        self.combo_ai_mirror.addItem("HF-Mirror 国内镜像", "hf_mirror")
        self.combo_ai_mirror.setMinimumWidth(148)
        ai_ctrl_row.addWidget(self.combo_ai_mirror)

        self.btn_ai_download = QPushButton("在线下载模型包")
        self.btn_ai_download.setObjectName("PrimaryButton")
        self.btn_ai_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_download.clicked.connect(self._handle_ai_download_clicked)
        ai_ctrl_row.addWidget(self.btn_ai_download)

        self.btn_ai_import = QPushButton("从本地目录导入...")
        self.btn_ai_import.setObjectName("SubtleActionBtn")
        self.btn_ai_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_import.setToolTip("选择包含 model.onnx 与 classes.json 的本地文件夹")
        self.btn_ai_import.clicked.connect(self._handle_ai_import_clicked)
        ai_ctrl_row.addWidget(self.btn_ai_import)

        self.btn_ai_uninstall = QPushButton("卸载模型")
        self.btn_ai_uninstall.setObjectName("DangerSubtleBtn")
        self.btn_ai_uninstall.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_uninstall.clicked.connect(self._handle_ai_uninstall_clicked)
        ai_ctrl_row.addWidget(self.btn_ai_uninstall)
        ai_ctrl_row.addStretch(1)
        v_ai.addLayout(ai_ctrl_row)

        self.ai_download_progress = QProgressBar()
        self.ai_download_progress.setRange(0, 100)
        self.ai_download_progress.setValue(0)
        self.ai_download_progress.setFixedHeight(8)
        self.ai_download_progress.setVisible(False)
        v_ai.addWidget(self.ai_download_progress)

        self.lbl_ai_download_hint = QLabel("")
        self.lbl_ai_download_hint.setObjectName("MutedHintLabel")
        self.lbl_ai_download_hint.setWordWrap(True)
        self.lbl_ai_download_hint.setVisible(False)
        v_ai.addWidget(self.lbl_ai_download_hint)

        lbl_ai_note = QLabel(
            f"说明：安装模型后，仅在「查看界面」右侧栏自动显示独立「离线 AI 识鸟」卡片（支持整图与自定义框选区域识别）；"
            f"未安装时界面零打扰。模型权重协议：{BIRDTRACE_LICENSE_LABEL}。"
        )
        lbl_ai_note.setObjectName("MutedHintLabel")
        lbl_ai_note.setWordWrap(True)
        v_ai.addWidget(lbl_ai_note)

        self._refresh_ai_model_status_ui()
        body_v.addWidget(card_ai)

        # ---- Card 3.5: 外部后期软件直连与精修成片回流 (Ctrl+E) ----
        card_ext, v_ext, ic_ext = self._build_section_card(
            "external_edit",
            "外部后期软件直连（Ctrl+E）",
            "一键送入 PS / DxO / Lightroom，精修导出后自动继承鸟种与地点",
        )
        self._section_icon_labels.append(ic_ext)

        ext_row = QWidget()
        ext_h = QHBoxLayout(ext_row)
        ext_h.setContentsMargins(0, 0, 0, 0)
        ext_h.setSpacing(6)

        self.combo_external_editors = QComboBox()
        self.combo_external_editors.setMinimumWidth(190)
        ext_h.addWidget(self.combo_external_editors, 1)

        self.btn_ext_set_default = QPushButton("设为默认")
        self.btn_ext_set_default.setObjectName("SubtleActionBtn")
        self.btn_ext_set_default.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ext_set_default.clicked.connect(self._handle_ext_set_default)
        ext_h.addWidget(self.btn_ext_set_default)

        self.btn_ext_add = QPushButton("+ 添加")
        self.btn_ext_add.setObjectName("SubtleActionBtn")
        self.btn_ext_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ext_add.clicked.connect(self._handle_ext_add_custom)
        ext_h.addWidget(self.btn_ext_add)

        self.btn_ext_remove = QPushButton("移除")
        self.btn_ext_remove.setObjectName("SubtleActionBtn")
        self.btn_ext_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ext_remove.clicked.connect(self._handle_ext_remove)
        ext_h.addWidget(self.btn_ext_remove)

        self.btn_ext_rescan = QPushButton("自动探测")
        self.btn_ext_rescan.setObjectName("SubtleActionBtn")
        self.btn_ext_rescan.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ext_rescan.clicked.connect(self._handle_ext_rescan)
        ext_h.addWidget(self.btn_ext_rescan)

        self._add_setting_row(
            v_ext,
            "已绑定后期软件",
            "选中照片按 Ctrl+E 或右键即可直接打开默认后期软件（支持添加任意 .exe / .app）。",
            ext_row,
        )

        self._add_divider(v_ext)
        auto_sync_on = True
        if self._db is not None:
            auto_sync_on = self._db.get_setting(AUTO_SYNC_EDITED_SETTING_KEY, "1") != "0"
        self.btn_ext_auto_sync = _make_toggle_button(auto_sync_on)
        self.btn_ext_auto_sync.toggled.connect(self._handle_ext_auto_sync_toggled)
        self._add_setting_row(
            v_ext,
            "切回窗口自动识别并继承精修成片",
            "在外部软件导出同主名成片（如 _DxO / -Edit / _精修）后切回鸟羽集，自动继承原片鸟种、地点、标签与相册。",
            self.btn_ext_auto_sync,
        )
        self._refresh_external_editors_ui()
        body_v.addWidget(card_ext)

        # ---- Card 4: 软件更新与维护 ----
        card_upd, v_upd, ic_upd = self._build_section_card(
            "refresh",
            "软件更新与维护",
            f"当前版本 v{APP_VERSION}",
        )
        self._section_icon_labels.append(ic_upd)

        self.btn_auto_check_updates = _make_toggle_button(auto_check_updates)
        self.btn_auto_check_updates.toggled.connect(self._handle_auto_update_toggled)
        self._add_setting_row(
            v_upd,
            "启动时自动检查 GitHub 新版本",
            "启动程序后静默检测新版本，发现新版本时在顶栏展示蓝色「立即更新」按钮。",
            self.btn_auto_check_updates,
        )

        self._add_divider(v_upd)

        upd_actions = QWidget()
        upd_h = QHBoxLayout(upd_actions)
        upd_h.setContentsMargins(0, 0, 0, 0)
        upd_h.setSpacing(8)

        self.btn_clear_skipped = QPushButton()
        self.btn_clear_skipped.setObjectName("SubtleActionBtn")
        self.btn_clear_skipped.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_skipped.clicked.connect(self._handle_clear_skipped_clicked)
        upd_h.addWidget(self.btn_clear_skipped)

        self.btn_check_update_now = QPushButton("立即检查更新")
        self.btn_check_update_now.setObjectName("SubtleActionBtn")
        self.btn_check_update_now.setIconSize(QSize(14, 14))
        self.btn_check_update_now.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_update_now.clicked.connect(self.check_for_updates_now)
        upd_h.addWidget(self.btn_check_update_now)

        self._add_setting_row(
            v_upd,
            f"当前版本：v{APP_VERSION}",
            "手动联网检测 GitHub Releases 最新版本；若已跳过某个版本，可点击恢复提醒。",
            upd_actions,
        )

        self.lbl_update_status = QLabel("")
        self.lbl_update_status.setObjectName("MutedHintLabel")
        self.lbl_update_status.setWordWrap(True)
        self.lbl_update_status.setVisible(False)
        v_upd.addWidget(self.lbl_update_status)

        self._sync_skipped_button()
        body_v.addWidget(card_upd)
        body_v.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # Bottom footer bar
        footer = QHBoxLayout()
        footer.setSpacing(10)
        lbl_auto_save = QLabel("所有设置更改即时生效并自动保存")
        lbl_auto_save.setObjectName("MutedHintLabel")
        footer.addWidget(lbl_auto_save)
        footer.addStretch(1)

        self.btn_close = QPushButton("完成")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.setMinimumWidth(92)
        self.btn_close.setMinimumHeight(32)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)

        root.addLayout(footer)

    def _refresh_icons(self) -> None:
        tok = get_active_theme()
        fg = tok.text_primary
        accent = tok.primary
        for lbl in self._section_icon_labels:
            name = str(lbl.property("iconName") or "sliders")
            lbl.setPixmap(get_svg_icon(name, color=accent, size=16).pixmap(16, 16))
        self.btn_rescan_burst_meta.setIcon(get_svg_icon("refresh", color=fg, size=14))
        self.btn_check_update_now.setIcon(get_svg_icon("refresh", color=fg, size=14))

    def _sync_skipped_button(self) -> None:
        if self._skipped_update_tag:
            self.btn_clear_skipped.setText(f"恢复提醒 ({self._skipped_update_tag})")
            self.btn_clear_skipped.setVisible(True)
        else:
            self.btn_clear_skipped.setVisible(False)

    # ---------------- Handlers ----------------

    def _handle_bursts_toggled(self, checked: bool) -> None:
        self.spin_burst_gap_ms.setEnabled(bool(checked))
        if self._on_toggle_bursts is not None:
            self._on_toggle_bursts(bool(checked))

    def _handle_burst_gap_changed(self, value: int) -> None:
        if self._on_change_burst_gap_ms is not None:
            self._on_change_burst_gap_ms(int(value))

    def _handle_rescan_burst_clicked(self) -> None:
        if self._on_rescan_burst_meta is not None:
            self._on_rescan_burst_meta()
        self.lbl_rescan_hint.setText("已触发后台相机连拍组信息扫描，可在主窗口底部状态栏查看进度。")
        self.lbl_rescan_hint.setVisible(True)

    def _handle_theme_selected(self, skin: str, mode: str) -> None:
        self._cur_skin, self._cur_mode = normalize_skin_mode(skin, mode)
        if self._on_select_theme is not None:
            self._on_select_theme(self._cur_skin, self._cur_mode)
        apply_window_theme_chrome(self)
        self._refresh_icons()

    def _handle_style_preset_selected(self, preset_key: str) -> None:
        self._cur_style_preset = preset_key
        if self._on_select_ui_style_preset is not None:
            self._on_select_ui_style_preset(preset_key)
        apply_window_theme_chrome(self)
        self._refresh_icons()

    def _handle_taxonomy_selected(self, standard: str) -> None:
        self._cur_taxonomy_standard = normalize_taxonomy_standard(standard)
        if self._on_select_taxonomy_standard is not None:
            self._on_select_taxonomy_standard(self._cur_taxonomy_standard)

    def _handle_show_focus_point_toggled(self, checked: bool) -> None:
        for b in self.focus_style_buttons.values():
            b.setEnabled(bool(checked))
        for b in self.focus_size_buttons.values():
            b.setEnabled(bool(checked))
        if self._on_toggle_show_focus_point is not None:
            self._on_toggle_show_focus_point(bool(checked))

    def _handle_focus_style_selected(self, style_key: str) -> None:
        self._cur_focus_style = normalize_focus_point_style(style_key)
        if self._on_select_focus_point_style is not None:
            self._on_select_focus_point_style(self._cur_focus_style)

    def _handle_focus_size_selected(self, size_key: str) -> None:
        self._cur_focus_size = normalize_focus_point_size(size_key)
        if self._on_select_focus_point_size is not None:
            self._on_select_focus_point_size(self._cur_focus_size)

    def _handle_auto_update_toggled(self, checked: bool) -> None:
        if self._on_toggle_auto_check_updates is not None:
            self._on_toggle_auto_check_updates(bool(checked))

    def _handle_clear_skipped_clicked(self) -> None:
        old_tag = self._skipped_update_tag
        self._skipped_update_tag = ""
        self._sync_skipped_button()
        if self._on_clear_skipped_update is not None:
            self._on_clear_skipped_update()
        self.lbl_update_status.setObjectName("AccentSecondaryLabel")
        self.lbl_update_status.setText(f"已恢复版本 {old_tag} 的更新提醒。")
        self.lbl_update_status.setVisible(True)
        self._repolish(self.lbl_update_status)

    def check_for_updates_now(self) -> None:
        """Trigger a non-blocking manual update check from inside the Settings dialog."""
        if self._manual_update_worker is not None and self._manual_update_worker.isRunning():
            return
        self.btn_check_update_now.setEnabled(False)
        self.btn_check_update_now.setText("正在检查…")
        self.lbl_update_status.setObjectName("MutedHintLabel")
        self.lbl_update_status.setText("正在连接 GitHub Releases 检查最新版本…")
        self.lbl_update_status.setVisible(True)
        self._repolish(self.lbl_update_status)

        worker = UpdateCheckWorker(current_version=APP_VERSION, parent=self)
        worker.check_finished.connect(self._on_manual_update_finished)
        self._manual_update_worker = worker
        worker.start()

    def _on_manual_update_finished(self, result_obj: object) -> None:
        self._manual_update_worker = None
        self.btn_check_update_now.setEnabled(True)
        self.btn_check_update_now.setText("立即检查更新")
        if not isinstance(result_obj, UpdateCheckResult):
            self.lbl_update_status.setText("检查更新返回结果异常，请稍后重试。")
            self.lbl_update_status.setVisible(True)
            return
        self.apply_manual_update_result(result_obj)

    def apply_manual_update_result(self, result: UpdateCheckResult) -> None:
        """Render manual check outcome and forward update prompt to MainWindow when newer version exists."""
        if result.error:
            self.lbl_update_status.setObjectName("MutedHintLabel")
            self.lbl_update_status.setText(f"检查失败：{result.error}")
            self.lbl_update_status.setVisible(True)
            self._repolish(self.lbl_update_status)
            return

        if result.has_update and result.release is not None:
            self.lbl_update_status.setObjectName("AccentPrimaryLabel")
            self.lbl_update_status.setText(
                f"发现新版本 {result.release.tag_name}（当前 v{result.current_version}），已弹出更新窗口。"
            )
            self.lbl_update_status.setVisible(True)
            self._repolish(self.lbl_update_status)
            if self._on_update_check_result is not None:
                self._on_update_check_result(result)
            return

        self.lbl_update_status.setObjectName("AccentSecondaryLabel")
        self.lbl_update_status.setText(f"✓ 当前已是最新版本（v{result.current_version}）。")
        self.lbl_update_status.setVisible(True)
        self._repolish(self.lbl_update_status)
        if self._on_update_check_result is not None:
            self._on_update_check_result(result)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        st = widget.style()
        if st is not None:
            st.unpolish(widget)
            st.polish(widget)
        widget.update()

    def _refresh_ai_model_status_ui(self) -> None:
        st = get_birdtrace_status(self._ai_model_data_dir)
        downloading = self._ai_download_worker is not None and self._ai_download_worker.isRunning()
        if st.installed:
            self.lbl_ai_model_status.setObjectName("AccentPrimaryLabel")
            self.lbl_ai_model_status.setText(
                f"✓ 已安装 · BirdTrace-FastViT-MA36-10K（{st.species_count:,} 种 · {st.model_size_mb:.1f} MB · 本地离线可用）"
            )
            self.btn_ai_download.setText("重新下载模型")
            self.btn_ai_uninstall.setVisible(not downloading)
        elif not st.onnxruntime_available:
            self.lbl_ai_model_status.setObjectName("MutedHintLabel")
            self.lbl_ai_model_status.setText("当前环境未检测到 onnxruntime 推理引擎，无法启用离线 AI 识鸟。")
            self.btn_ai_download.setEnabled(False)
            self.btn_ai_import.setEnabled(False)
            self.btn_ai_uninstall.setVisible(False)
            self._repolish(self.lbl_ai_model_status)
            return
        else:
            self.lbl_ai_model_status.setObjectName("MutedHintLabel")
            self.lbl_ai_model_status.setText("状态：未安装（按需下载或导入后，将在「查看界面」右侧栏启用离线 AI 识鸟）")
            self.btn_ai_download.setText("在线下载模型包")
            self.btn_ai_uninstall.setVisible(False)

        self.btn_ai_download.setEnabled(True)
        self.btn_ai_import.setEnabled(not downloading)
        self.combo_ai_mirror.setEnabled(not downloading)
        if downloading:
            self.btn_ai_download.setText("取消下载")
        self._repolish(self.lbl_ai_model_status)

    def _handle_ai_download_clicked(self) -> None:
        if self._ai_download_worker is not None and self._ai_download_worker.isRunning():
            self._ai_download_worker.cancel()
            self.lbl_ai_download_hint.setText("正在取消下载…")
            return

        mirror = str(self.combo_ai_mirror.currentData() or "hf")
        self.ai_download_progress.setValue(0)
        self.ai_download_progress.setVisible(True)
        self.lbl_ai_download_hint.setText("正在连接下载源获取模型文件…")
        self.lbl_ai_download_hint.setVisible(True)

        worker = _BirdTraceDownloadWorker(self._ai_model_data_dir, mirror=mirror, parent=self)
        worker.progress_changed.connect(self._on_ai_download_progress)
        worker.finished_ok.connect(self._on_ai_download_finished)
        worker.failed.connect(self._on_ai_download_failed)
        self._ai_download_worker = worker
        self._refresh_ai_model_status_ui()
        worker.start()

    def _on_ai_download_progress(self, file_label: str, downloaded: int, total: int) -> None:
        mb_done = downloaded / (1024.0 * 1024.0)
        if total > 0:
            mb_tot = total / (1024.0 * 1024.0)
            pct = max(0, min(100, int(round(downloaded * 100.0 / total))))
            self.ai_download_progress.setValue(pct)
            self.lbl_ai_download_hint.setText(f"正在下载 {file_label}：{mb_done:.1f} / {mb_tot:.1f} MB ({pct}%)")
        else:
            self.lbl_ai_download_hint.setText(f"正在下载 {file_label}：{mb_done:.1f} MB…")

    def _on_ai_download_finished(self, _status: object) -> None:
        self._ai_download_worker = None
        self.ai_download_progress.setValue(100)
        self.ai_download_progress.setVisible(False)
        self.lbl_ai_download_hint.setText("✓ 模型包安装完成！现在打开任意照片进入「查看界面」，右侧栏即可使用离线 AI 识鸟与框选识别。")
        self.lbl_ai_download_hint.setVisible(True)
        self._refresh_ai_model_status_ui()
        if self._on_ai_model_changed is not None:
            self._on_ai_model_changed()

    def _on_ai_download_failed(self, err: str) -> None:
        self._ai_download_worker = None
        self.ai_download_progress.setVisible(False)
        self.lbl_ai_download_hint.setText(f"下载未完成：{err}（可切换镜像源，或手动下载 model.onnx 与 classes.json 后点击「从本地目录导入」）")
        self.lbl_ai_download_hint.setVisible(True)
        self._refresh_ai_model_status_ui()

    def _handle_ai_import_clicked(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "选择包含 BirdTrace model.onnx 与 classes.json 的文件夹",
            str(self._ai_model_data_dir or Path.home()),
        )
        if not folder:
            return
        try:
            import_birdtrace_from_folder(folder, data_dir=self._ai_model_data_dir)
            self.lbl_ai_download_hint.setText("✓ 已成功导入本地 BirdTrace 模型包，查看界面右侧栏已自动启用离线 AI 识鸟。")
            self.lbl_ai_download_hint.setVisible(True)
            self._refresh_ai_model_status_ui()
            if self._on_ai_model_changed is not None:
                self._on_ai_model_changed()
        except Exception as exc:
            QMessageBox.warning(self, "导入模型失败", str(exc))

    def _handle_ai_uninstall_clicked(self) -> None:
        uninstall_birdtrace_model(data_dir=self._ai_model_data_dir)
        self.lbl_ai_download_hint.setText("已卸载本地模型文件，查看界面右侧栏已隐藏 AI 识鸟区域。")
        self.lbl_ai_download_hint.setVisible(True)
        self._refresh_ai_model_status_ui()
        if self._on_ai_model_changed is not None:
            self._on_ai_model_changed()

    def _refresh_external_editors_ui(self) -> None:
        self.combo_external_editors.blockSignals(True)
        self.combo_external_editors.clear()
        editors = load_external_editors(self._db) if self._db is not None else detect_installed_editors()
        if not editors:
            self.combo_external_editors.addItem("暂未检测到后期软件（点击「+ 添加」）", "")
            self.btn_ext_set_default.setEnabled(False)
            self.btn_ext_remove.setEnabled(False)
        else:
            def_idx = 0
            for idx, ed in enumerate(editors):
                tag = " ★默认" if ed.is_default else ""
                miss = "" if ed.exists() else " [路径缺失]"
                self.combo_external_editors.addItem(f"{ed.name}{tag}{miss}", ed.editor_id)
                if ed.is_default:
                    def_idx = idx
            self.combo_external_editors.setCurrentIndex(def_idx)
            self.btn_ext_set_default.setEnabled(True)
            self.btn_ext_remove.setEnabled(True)
        self.combo_external_editors.blockSignals(False)

    def _handle_ext_set_default(self) -> None:
        if self._db is None:
            return
        eid = str(self.combo_external_editors.currentData() or "")
        editors = load_external_editors(self._db)
        for ed in editors:
            ed.is_default = (ed.editor_id == eid)
        save_external_editors(self._db, editors)
        self._refresh_external_editors_ui()

    def _handle_ext_add_custom(self) -> None:
        if self._db is None:
            return
        flt = "应用程序 (*.exe);;所有文件 (*.*)" if sys.platform.startswith("win") else "应用程序 (*.app *);;所有文件 (*)"
        chosen, _ = QFileDialog.getOpenFileName(self, "选择外部后期软件可执行程序", "", flt)
        if not chosen:
            return
        p = Path(chosen)
        editors = load_external_editors(self._db)
        new_id = f"custom_{len(editors) + 1}_{p.stem.lower()}"
        for ed in editors:
            ed.is_default = False
        editors.append(
            ExternalEditorConfig(editor_id=new_id, name=p.stem, executable_path=str(p), is_default=True)
        )
        save_external_editors(self._db, editors)
        self._refresh_external_editors_ui()

    def _handle_ext_remove(self) -> None:
        if self._db is None:
            return
        eid = str(self.combo_external_editors.currentData() or "")
        editors = [ed for ed in load_external_editors(self._db) if ed.editor_id != eid]
        save_external_editors(self._db, editors)
        self._refresh_external_editors_ui()

    def _handle_ext_rescan(self) -> None:
        if self._db is None:
            return
        existing = load_external_editors(self._db)
        existing_paths = {os.path.normcase(os.path.abspath(e.executable_path)) for e in existing}
        added = 0
        for det in detect_installed_editors():
            norm = os.path.normcase(os.path.abspath(det.executable_path))
            if norm not in existing_paths:
                det.is_default = (len(existing) == 0)
                existing.append(det)
                existing_paths.add(norm)
                added += 1
        save_external_editors(self._db, existing)
        self._refresh_external_editors_ui()
        QMessageBox.information(
            self,
            "自动探测完成",
            f"新发现 {added} 款外部后期软件（当前共 {len(existing)} 款已绑定）。",
        )

    def _handle_ext_auto_sync_toggled(self, checked: bool) -> None:
        if self._db is not None:
            self._db.set_setting(AUTO_SYNC_EDITED_SETTING_KEY, "1" if checked else "0")

    def _stop_workers(self) -> None:
        if self._manual_update_worker is not None and self._manual_update_worker.isRunning():
            self._manual_update_worker.cancel()
            self._manual_update_worker.wait(1500)
        if self._ai_download_worker is not None and self._ai_download_worker.isRunning():
            self._ai_download_worker.cancel()
            self._ai_download_worker.wait(1500)

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_workers()
        super().closeEvent(event)
