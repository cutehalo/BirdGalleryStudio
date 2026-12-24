"""Standalone & embedded PySide6 UI Widget Design Showcase & Live Tuner ('鸟羽集 UI 控件设计工坊').

Renders the ACTUAL PySide6 controls used throughout BirdGalleryStudio (buttons, pills, segmented
capsules, spotlight search, inputs, spinboxes, checkboxes, toggles, navigator tree, inspector
cards, optical EXIF plaque, photo/field-guide cards, and sortable pixel-aligned tables).
Users can switch between the 4 original palettes (宣纸 / 青瓷 / 松烟 / 玄墨), toggle between
Softo tactile controls and Classic controls, fine-tune every widget parameter live, export/import
JSON presets, and one-click apply directly to BirdGalleryStudio (`ui_style_override.json`).
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.gui.table_utils import (
    SortableTableWidgetItem,
    configure_modern_table,
)
from bird_gallery.gui.theme import (
    THEME_CYCLE_ORDER,
    apply_theme_to_app,
    apply_window_theme_chrome,
    get_active_theme,
    get_active_ui_style,
    get_base_theme,
    get_theme_display_name,
    render_photo_card_from_qimage,
    render_species_guide_pixmap,
)
from bird_gallery.gui.ui_style_profile import (
    CLASSIC_STYLE_PROFILE,
    LIQUID_GLASS_STYLE_PROFILE,
    SOFTO_STYLE_PROFILE,
    UIStyleProfile,
    load_ui_style_profile,
    reset_ui_style_profile,
    resolve_ui_style_override_path,
    save_ui_style_profile,
)


def _detect_default_target_dir() -> Path:
    """Locate the portable BirdGalleryStudio app directory when running UI Studio standalone."""
    repo_root = Path(__file__).resolve().parents[3]
    dist_onedir = repo_root / "dist" / "BirdGalleryStudio"
    if dist_onedir.is_dir():
        return dist_onedir
    return resolve_ui_style_override_path().parent


def _make_sample_bird_qimage(color_a: str, color_b: str, bird_c: str, wing_c: str) -> QImage:
    """Paint a crisp offline sample bird card QImage for real PhotoGrid/FieldGuide rendering."""
    w, h = 320, 240
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(0, 0, w, h)
    grad.setColorAt(0.0, QColor(color_a))
    grad.setColorAt(1.0, QColor(color_b))
    p.fillRect(0, 0, w, h, grad)

    # Soft bokeh highlights
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 28))
    p.drawEllipse(QPointF(245, 58), 44, 44)
    p.setBrush(QColor(255, 255, 255, 16))
    p.drawEllipse(QPointF(72, 180), 58, 58)

    # Subtle perch branch
    branch = QPainterPath()
    branch.moveTo(20, 198)
    branch.quadTo(155, 165, 300, 188)
    p.setPen(QColor(255, 255, 255, 58))
    p.drawPath(branch)

    # Stylized bird body + wing
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(bird_c))
    p.drawEllipse(QRectF(112, 92, 84, 46))
    p.drawEllipse(QRectF(94, 72, 34, 34))

    wing = QPainterPath()
    wing.moveTo(132, 108)
    wing.quadTo(176, 82, 224, 114)
    wing.quadTo(178, 134, 132, 120)
    wing.closeSubpath()
    p.setBrush(QColor(wing_c))
    p.drawPath(wing)

    beak = QPainterPath()
    beak.moveTo(96, 84)
    beak.lineTo(72, 91)
    beak.lineTo(97, 96)
    beak.closeSubpath()
    p.setBrush(QColor("#202426"))
    p.drawPath(beak)

    p.setBrush(QColor("#111111"))
    p.drawEllipse(QPointF(107, 85), 3.2, 3.2)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(106, 84), 1.1, 1.1)
    p.end()
    return img


class _LabeledSlider(QWidget):
    """Compact horizontal slider row with live `px` readout."""

    valueChanged = Signal(int)

    def __init__(self, label: str, lo: int, hi: int, value: int, suffix: str = "px") -> None:
        super().__init__()
        self._suffix = suffix
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(label)
        lbl.setObjectName("SecondaryBodyLabel")
        self.lbl_val = QLabel(f"{value}{suffix}")
        self.lbl_val.setObjectName("AccentPrimaryLabel")
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(self.lbl_val)
        lay.addLayout(top)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setValue(value)
        self.slider.valueChanged.connect(self._on_changed)
        lay.addWidget(self.slider)

    def _on_changed(self, v: int) -> None:
        self.lbl_val.setText(f"{v}{self._suffix}")
        self.valueChanged.emit(v)

    def set_value_silent(self, v: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(v)
        self.lbl_val.setText(f"{v}{self._suffix}")
        self.slider.blockSignals(False)

    def value(self) -> int:
        return self.slider.value()


class UIStyleStudioWindow(QDialog):
    """Live PySide6 UI widget showcase & tuner that exports/applies `ui_style_override.json`."""

    profile_applied = Signal(object, str, str)  # (UIStyleProfile, skin, mode)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        target_dir: Path | None = None,
        initial_skin: str | None = None,
        initial_mode: str | None = None,
        initial_profile: UIStyleProfile | None = None,
        on_applied: Callable[[UIStyleProfile, str, str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("鸟羽集 · UI 控件设计展示工坊（Softo 风格调校器）")
        self.resize(1240, 790)
        self.setMinimumSize(980, 660)

        self._target_dir = (target_dir or _detect_default_target_dir()).resolve()
        self._on_applied = on_applied
        self._syncing_controls = False

        # Remember caller's original state so closing without Apply restores main app cleanly
        cur_tok = get_active_theme()
        self._orig_skin = cur_tok.skin
        self._orig_mode = cur_tok.mode
        self._orig_profile = get_active_ui_style()
        self._applied_to_app = False

        self._preview_skin = initial_skin or ("nordic" if parent is None else self._orig_skin)
        self._preview_mode = initial_mode or ("light" if parent is None else self._orig_mode)

        # Load existing override if present; otherwise open directly on the Softo preset so user sees it right away
        if initial_profile is not None:
            self._profile = initial_profile
        else:
            existing = load_ui_style_profile(data_dir=self._target_dir)
            self._profile = existing if not existing.is_classic_default else SOFTO_STYLE_PROFILE

        self._sample_images = [
            ("DSC09925.JPG", "栗喉蜂虎", "Merops philippinus", "蜂虎科", 182, "JPG+RAW", 5,
             _make_sample_bird_qimage("#1F4E47", "#B0904A", "#F2C663", "#248F85")),
            ("DSC09351.JPG", "海南蓝仙鹟", "Cyornis hainanus", "鹟科", 64, "JPG+RAW", 3,
             _make_sample_bird_qimage("#1B2E44", "#426B5C", "#64A7EB", "#26538A")),
            ("DSC04309.JPG", "普通翠鸟", "Alcedo atthis", "翠鸟科", 95, "JPG", 6,
             _make_sample_bird_qimage("#183D40", "#54825F", "#E8843C", "#29BCD0")),
            ("DSC07118.JPG", "黑脸琵鹭", "Platalea minor", "鹮科", 47, "JPG+RAW", 4,
             _make_sample_bird_qimage("#3A4F5E", "#C8B9A0", "#F7F5EF", "#2C3138")),
        ]

        self._build_ui()
        self._load_profile_into_controls(self._profile)
        self._apply_live_preview()

    # ---------------- UI Construction ----------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Top studio header
        header = QFrame()
        header.setObjectName("GuideHeroBanner")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(16, 12, 16, 12)
        h_lay.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_t = QLabel("鸟羽集 · UI 控件设计展示工坊")
        lbl_t.setObjectName("GuideHeroTitle")
        lbl_sub = QLabel("保持现有布局不变 · 完整沿用原有「宣纸 / 青瓷 / 松烟 / 玄墨」四套配色 · 逐部件实机调校并一键应用到本体")
        lbl_sub.setObjectName("MutedHintLabel")
        title_col.addWidget(lbl_t)
        title_col.addWidget(lbl_sub)
        h_lay.addLayout(title_col, 1)

        # Palette switcher right in top bar (Original 4 palettes)
        pal_cap = QFrame()
        pal_cap.setObjectName("SegmentedCapsule")
        pal_lay = QHBoxLayout(pal_cap)
        pal_lay.setContentsMargins(3, 3, 3, 3)
        pal_lay.setSpacing(2)
        self._palette_btns: dict[tuple[str, str], QPushButton] = {}
        self._palette_group = QButtonGroup(self)
        self._palette_group.setExclusive(True)
        for idx, pair in enumerate(THEME_CYCLE_ORDER):
            sk, md = pair
            btn = QPushButton(get_theme_display_name(sk, md))
            btn.setObjectName("SegmentBtn")
            btn.setCheckable(True)
            btn.setChecked(pair == (self._preview_skin, self._preview_mode))
            btn.clicked.connect(lambda _c=False, s=sk, m=md: self._on_palette_switched(s, m))
            pal_lay.addWidget(btn)
            self._palette_group.addButton(btn, idx)
            self._palette_btns[pair] = btn
        h_lay.addWidget(pal_cap)
        root.addWidget(header)

        # Main splitter: Left live tuner + Right real PySide6 widget showcase
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(6)

        splitter.addWidget(self._build_tuner_panel())
        splitter.addWidget(self._build_showcase_panel())
        splitter.setSizes([350, 860])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        # Bottom action footer
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.lbl_target = QLabel(f"本体应用目标：{self._target_dir / 'ui_style_override.json'}")
        self.lbl_target.setObjectName("MutedHintLabel")
        footer.addWidget(self.lbl_target, 1)

        btn_import = QPushButton("导入 JSON...")
        btn_import.setObjectName("SubtleActionBtn")
        btn_import.clicked.connect(self._on_import_json)
        footer.addWidget(btn_import)

        btn_export = QPushButton("导出 JSON...")
        btn_export.setObjectName("SubtleActionBtn")
        btn_export.clicked.connect(self._on_export_json)
        footer.addWidget(btn_export)

        btn_reset = QPushButton("恢复原版经典")
        btn_reset.setObjectName("SubtleActionBtn")
        btn_reset.clicked.connect(self._on_reset_classic)
        footer.addWidget(btn_reset)

        self.btn_apply = QPushButton("✓ 保存并应用到鸟羽集本体")
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setMinimumHeight(34)
        self.btn_apply.clicked.connect(self._on_apply_to_app)
        footer.addWidget(self.btn_apply)

        root.addLayout(footer)

    def _build_tuner_panel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(315)

        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(2, 2, 8, 8)
        lay.setSpacing(10)

        # Card 1: Preset Style Basis
        c_preset = QFrame()
        c_preset.setObjectName("InspectorCard")
        cp_l = QVBoxLayout(c_preset)
        cp_l.setContentsMargins(12, 10, 12, 12)
        cp_l.setSpacing(8)
        lbl_p = QLabel("① 控件风格基底")
        lbl_p.setObjectName("CardSectionTitle")
        cp_l.addWidget(lbl_p)

        from bird_gallery.gui.liquid_glass import is_liquid_glass_supported

        self._glass_supported = is_liquid_glass_supported()

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self.btn_preset_liquid_glass: QPushButton | None = None
        if self._glass_supported:
            self.btn_preset_liquid_glass = QPushButton("琉璃 · 液态玻璃")
            self.btn_preset_liquid_glass.setObjectName("ThemeChoiceBtn")
            self.btn_preset_liquid_glass.setCheckable(True)
            self.btn_preset_liquid_glass.clicked.connect(lambda: self._apply_preset(LIQUID_GLASS_STYLE_PROFILE))

        self.btn_preset_softo = QPushButton("Softo 柔浮岛控件")
        self.btn_preset_softo.setObjectName("ThemeChoiceBtn")
        self.btn_preset_softo.setCheckable(True)
        self.btn_preset_softo.clicked.connect(lambda: self._apply_preset(SOFTO_STYLE_PROFILE))

        self.btn_preset_classic = QPushButton("原版经典控件")
        self.btn_preset_classic.setObjectName("ThemeChoiceBtn")
        self.btn_preset_classic.setCheckable(True)
        self.btn_preset_classic.clicked.connect(lambda: self._apply_preset(CLASSIC_STYLE_PROFILE))

        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        if self.btn_preset_liquid_glass is not None:
            self._preset_group.addButton(self.btn_preset_liquid_glass, 0)
            preset_row.addWidget(self.btn_preset_liquid_glass)
        self._preset_group.addButton(self.btn_preset_softo, 1)
        self._preset_group.addButton(self.btn_preset_classic, 2)
        preset_row.addWidget(self.btn_preset_softo)
        preset_row.addWidget(self.btn_preset_classic)
        cp_l.addLayout(preset_row)
        lay.addWidget(c_preset)

        # Card 2: Softo Tactile Craft Choices
        c_craft = QFrame()
        c_craft.setObjectName("InspectorCard")
        cc_l = QFormLayout(c_craft)
        cc_l.setContentsMargins(12, 10, 12, 12)
        cc_l.setSpacing(8)

        lbl_c = QLabel("② Softo 部件质感选项")
        lbl_c.setObjectName("CardSectionTitle")
        cc_l.addRow(lbl_c)

        self.combo_material: QComboBox | None = None
        if self._glass_supported:
            self.combo_material = QComboBox()
            self.combo_material.addItem("琉璃 · 液态玻璃（macOS 原生）", "liquid_glass")
            self.combo_material.addItem("纯色哑光（标准）", "solid")
            self.combo_material.currentIndexChanged.connect(self._on_any_control_changed)
            cc_l.addRow("表面材质:", self.combo_material)

        self.combo_nav = QComboBox()
        self.combo_nav.addItem("Softo 浮面胶囊（推荐）", "floating_pill")
        self.combo_nav.addItem("柔和主色底（原版）", "tonal")
        self.combo_nav.currentIndexChanged.connect(self._on_any_control_changed)
        cc_l.addRow("导航选中态:", self.combo_nav)

        self.combo_seg = QComboBox()
        self.combo_seg.addItem("Softo 浮面胶囊（推荐）", "floating_pill")
        self.combo_seg.addItem("原版分段高亮", "standard")
        self.combo_seg.currentIndexChanged.connect(self._on_any_control_changed)
        cc_l.addRow("顶部胶囊选中:", self.combo_seg)

        self.combo_cta = QComboBox()
        self.combo_cta.addItem("沿用原主题主色", "primary")
        self.combo_cta.addItem("Softo 墨黑 / 反白主按钮", "softo_ink")
        self.combo_cta.currentIndexChanged.connect(self._on_any_control_changed)
        cc_l.addRow("主按钮风格:", self.combo_cta)

        self.combo_border = QComboBox()
        self.combo_border.addItem("柔和细线（Softo）", "soft")
        self.combo_border.addItem("无边极简（纯色阶分层）", "borderless")
        self.combo_border.addItem("清晰描边（原版）", "crisp")
        self.combo_border.currentIndexChanged.connect(self._on_any_control_changed)
        cc_l.addRow("边框质感:", self.combo_border)

        self.combo_density = QComboBox()
        self.combo_density.addItem("Softo 舒朗留白", "airy")
        self.combo_density.addItem("均衡适中", "balanced")
        self.combo_density.addItem("紧凑专业", "compact")
        self.combo_density.currentIndexChanged.connect(self._on_any_control_changed)
        cc_l.addRow("控件排布密度:", self.combo_density)

        # Optional primary accent override row
        accent_row = QHBoxLayout()
        accent_row.setSpacing(6)
        self.btn_pick_accent = QPushButton("微调主色...")
        self.btn_pick_accent.setObjectName("CompactActionBtn")
        self.btn_pick_accent.clicked.connect(self._on_pick_accent)
        self.btn_clear_accent = QPushButton("用原主题色")
        self.btn_clear_accent.setObjectName("CompactActionBtn")
        self.btn_clear_accent.clicked.connect(self._on_clear_accent)
        accent_row.addWidget(self.btn_pick_accent)
        accent_row.addWidget(self.btn_clear_accent)
        cc_l.addRow("主色点缀:", accent_row)

        lay.addWidget(c_craft)

        # Card 3: Fine-Grained Geometry & Typography Sliders
        c_geo = QFrame()
        c_geo.setObjectName("InspectorCard")
        cg_l = QVBoxLayout(c_geo)
        cg_l.setContentsMargins(12, 10, 12, 12)
        cg_l.setSpacing(6)
        lbl_g = QLabel("③ 逐部件圆角与字号微调")
        lbl_g.setObjectName("CardSectionTitle")
        cg_l.addWidget(lbl_g)

        self.sl_card = _LabeledSlider("面板 / 检视卡片圆角", 4, 24, 18)
        self.sl_btn = _LabeledSlider("普通按钮圆角", 2, 20, 14)
        self.sl_pill = _LabeledSlider("主按钮 / 胶囊芯片圆角", 4, 22, 16)
        self.sl_input = _LabeledSlider("输入框 / 下拉框圆角", 2, 20, 14)
        self.sl_search = _LabeledSlider("顶部搜索框圆角", 4, 22, 16)
        self.sl_item = _LabeledSlider("导航树 / 列表选中圆角", 2, 18, 13)
        self.sl_grid = _LabeledSlider("画廊 / 图鉴照片卡片圆角", 0, 22, 14)
        self.sl_popup = _LabeledSlider("右键菜单 / 弹窗圆角", 4, 22, 14)
        self.sl_font = _LabeledSlider("全局基准字号", 11, 15, 13)
        self.sl_table_pad = _LabeledSlider("表格单元格上下留白", 3, 12, 8)

        for sl in (
            self.sl_card,
            self.sl_btn,
            self.sl_pill,
            self.sl_input,
            self.sl_search,
            self.sl_item,
            self.sl_grid,
            self.sl_popup,
            self.sl_font,
            self.sl_table_pad,
        ):
            sl.valueChanged.connect(self._on_any_control_changed)
            cg_l.addWidget(sl)

        lay.addWidget(c_geo)
        lay.addStretch(1)

        scroll.setWidget(host)
        return scroll

    def _build_showcase_panel(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._build_tab_buttons(), "① 按钮、胶囊与开关")
        tabs.addTab(self._build_tab_inputs(), "② 输入、搜索与表单")
        tabs.addTab(self._build_tab_nav_inspector(), "③ 导航树与检视卡片")
        tabs.addTab(self._build_tab_gallery_guide(), "④ 画廊卡片与图鉴")
        tabs.addTab(self._build_tab_table(), "⑤ 排序数据表格")
        self.showcase_tabs = tabs
        return tabs

    def _build_tab_buttons(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # Card A: Action Buttons
        card_a = QFrame()
        card_a.setObjectName("InspectorCard")
        ca = QVBoxLayout(card_a)
        ca.setContentsMargins(16, 14, 16, 14)
        ca.setSpacing(10)
        t1 = QLabel("核心按钮层级（与主界面顶栏 / 弹窗完全一致）")
        t1.setObjectName("CardSectionTitle")
        ca.addWidget(t1)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        for text, obj in (
            ("+ 导入照片", "PrimaryButton"),
            ("工具箱 ▾", "HeaderMenuBtn"),
            ("偏好设置", "SubtleActionBtn"),
            ("紧凑按钮", "CompactActionBtn"),
            ("轻按钮", "GhostButton"),
            ("移入回收站", "DangerSubtleBtn"),
        ):
            b = QPushButton(text)
            b.setObjectName(obj)
            row1.addWidget(b)
        row1.addStretch(1)
        ca.addLayout(row1)
        lay.addWidget(card_a)

        # Card B: Segmented Capsules & Theme Switches
        card_b = QFrame()
        card_b.setObjectName("InspectorCard")
        cb = QVBoxLayout(card_b)
        cb.setContentsMargins(16, 14, 16, 14)
        cb.setSpacing(10)
        t2 = QLabel("分段导航胶囊 & 偏好开关（SegmentedCapsule / SettingToggleBtn）")
        t2.setObjectName("CardSectionTitle")
        cb.addWidget(t2)

        row2 = QHBoxLayout()
        row2.setSpacing(14)

        cap = QFrame()
        cap.setObjectName("SegmentedCapsule")
        cap_l = QHBoxLayout(cap)
        cap_l.setContentsMargins(3, 3, 3, 3)
        cap_l.setSpacing(2)
        grp = QButtonGroup(cap)
        grp.setExclusive(True)
        for i, name in enumerate(("网格视图", "大图看片", "鸟种图鉴")):
            sb = QPushButton(name)
            sb.setObjectName("SegmentBtn")
            sb.setCheckable(True)
            sb.setChecked(i == 0)
            grp.addButton(sb, i)
            cap_l.addWidget(sb)
        row2.addWidget(cap)

        tog_on = QPushButton("✓ 已开启")
        tog_on.setObjectName("SettingToggleBtn")
        tog_on.setCheckable(True)
        tog_on.setChecked(True)
        tog_on.toggled.connect(lambda c, b=tog_on: b.setText("✓ 已开启" if c else "已关闭"))
        row2.addWidget(tog_on)

        tog_off = QPushButton("已关闭")
        tog_off.setObjectName("SettingToggleBtn")
        tog_off.setCheckable(True)
        tog_off.setChecked(False)
        tog_off.toggled.connect(lambda c, b=tog_off: b.setText("✓ 已开启" if c else "已关闭"))
        row2.addWidget(tog_off)
        row2.addStretch(1)
        cb.addLayout(row2)
        lay.addWidget(card_b)

        # Card C: Tags, Stars & Flag Pills
        card_c = QFrame()
        card_c.setObjectName("InspectorCard")
        cc = QVBoxLayout(card_c)
        cc.setContentsMargins(16, 14, 16, 14)
        cc.setSpacing(10)
        t3 = QLabel("特征标签胶囊、星级评分与留片旗标")
        t3.setObjectName("CardSectionTitle")
        cc.addWidget(t3)

        tag_row = QHBoxLayout()
        tag_row.setSpacing(6)
        for idx, tag in enumerate(("飞行版", "繁殖羽", "衔虫", "数毛特写", "水面倒影")):
            chip = QPushButton(tag)
            chip.setObjectName("TagFilterChip")
            chip.setCheckable(True)
            chip.setChecked(idx < 2)
            tag_row.addWidget(chip)
        sp_pill = QPushButton("栗喉蜂虎 ×")
        sp_pill.setObjectName("SpeciesTagPill")
        tag_row.addWidget(sp_pill)
        tag_row.addStretch(1)
        cc.addLayout(tag_row)

        star_row = QHBoxLayout()
        star_row.setSpacing(6)
        for n in range(1, 6):
            st = QPushButton(f"★ {n}")
            st.setObjectName("StarPill")
            st.setCheckable(True)
            st.setChecked(n <= 4)
            st.setMinimumWidth(46)
            star_row.addWidget(st)
        star_row.addSpacing(12)
        for lbl, obj, chk in (("✓ 留片", "FlagPickBtn", True), ("未标记", "FlagNeutralBtn", False), ("✕ 淘汰", "FlagRejectBtn", False)):
            fb = QPushButton(lbl)
            fb.setObjectName(obj)
            fb.setCheckable(True)
            fb.setChecked(chk)
            star_row.addWidget(fb)
        star_row.addStretch(1)
        cc.addLayout(star_row)
        lay.addWidget(card_c)

        lay.addStretch(1)
        return page

    def _build_tab_inputs(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        card = QFrame()
        card.setObjectName("InspectorCard")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        search = QLineEdit()
        search.setObjectName("SpotlightSearch")
        search.setPlaceholderText("输入鸟名 / 拼音首字母（如 lhfhh 栗喉蜂虎、ptcn 普通翠鸟）...")
        search.setClearButtonEnabled(True)
        form.addRow("顶部搜索框:", search)

        edit = QLineEdit("福建 · 厦门五缘湾湿地公园")
        form.addRow("观鸟地点输入:", edit)

        combo = QComboBox()
        combo.addItems(["全部目", "佛法僧目", "雀形目", "鹈形目", "鸻形目"])
        form.addRow("分类下拉选择:", combo)

        spin = QSpinBox()
        spin.setRange(300, 5000)
        spin.setSingleStep(100)
        spin.setValue(1200)
        spin.setSuffix(" ms")
        form.addRow("连拍时间阈值:", spin)

        chk_row = QHBoxLayout()
        for txt, st in (("启用相机原生连拍堆叠", True), ("开启自动检查更新", True), ("仅看已点亮鸟种", False)):
            cb = QCheckBox(txt)
            cb.setChecked(st)
            chk_row.addWidget(cb)
        chk_row.addStretch(1)
        form.addRow("复选开关:", chk_row)

        pbar = QProgressBar()
        pbar.setRange(0, 100)
        pbar.setValue(68)
        pbar.setTextVisible(False)
        pbar.setFixedHeight(8)
        form.addRow("图鉴点亮进度:", pbar)

        lay.addWidget(card)

        # Toast & Feedback preview
        fb = QLabel("✓ 已将「DSC09925.JPG」设为「栗喉蜂虎」图鉴封面（支持 Ctrl+Z 撤销）")
        fb.setObjectName("FeedbackBanner")
        lay.addWidget(fb)

        toast = QFrame()
        toast.setObjectName("FloatingToast")
        tl = QHBoxLayout(toast)
        tl.setContentsMargins(16, 10, 16, 10)
        tl_lbl = QLabel("已切换至 Softo 柔浮岛控件样式 · 保留原有布局")
        tl_lbl.setObjectName("FloatingToastText")
        tl.addWidget(tl_lbl)
        lay.addWidget(toast)

        lay.addStretch(1)
        return page

    def _build_tab_nav_inspector(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # Left simulated navigator tree
        nav_card = QFrame()
        nav_card.setObjectName("InspectorCard")
        nv = QVBoxLayout(nav_card)
        nv.setContentsMargins(10, 10, 10, 10)
        nv.setSpacing(6)
        lbl_n = QLabel("左侧导航树（点击可看选中胶囊态）")
        lbl_n.setObjectName("CardSectionTitle")
        nv.addWidget(lbl_n)

        from bird_gallery.gui.navigator_panel import _CleanNavTreeWidget, _ModernNavTreeDelegate

        tree = _CleanNavTreeWidget()
        tree.setHeaderHidden(True)
        tree.setIndentation(14)
        tree.setItemDelegate(_ModernNavTreeDelegate(tree))
        root_smart = QTreeWidgetItem(["智能视图"])
        QTreeWidgetItem(root_smart, ["全部已收录照片 (1316)"])
        it_sel = QTreeWidgetItem(root_smart, ["精选五星片 (148)"])
        QTreeWidgetItem(root_smart, ["待入仓照片 (24)"])
        root_sp = QTreeWidgetItem(["按鸟种查看"])
        QTreeWidgetItem(root_sp, ["栗喉蜂虎 (182)"])
        QTreeWidgetItem(root_sp, ["海南蓝仙鹟 (64)"])
        QTreeWidgetItem(root_sp, ["普通翠鸟 (95)"])
        QTreeWidgetItem(root_sp, ["黑脸琵鹭 (47)"])
        tree.addTopLevelItem(root_smart)
        tree.addTopLevelItem(root_sp)
        tree.expandAll()
        tree.setCurrentItem(it_sel)
        nv.addWidget(tree, 1)
        lay.addWidget(nav_card, 1)

        # Right simulated inspector cards
        insp_col = QVBoxLayout()
        insp_col.setSpacing(10)

        hero = QFrame()
        hero.setObjectName("SelectionHeroCard")
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(14, 12, 14, 12)
        hl.setSpacing(4)
        h_t = QLabel("栗喉蜂虎 · Merops philippinus")
        h_t.setObjectName("SelectionTitleLabel")
        h_s = QLabel("佛法僧目 > 蜂虎科 · 已选 1 组（JPG+RAW · 5 张连拍）")
        h_s.setObjectName("SecondaryBodyLabel")
        hl.addWidget(h_t)
        hl.addWidget(h_s)
        insp_col.addWidget(hero)

        exif_card = QFrame()
        exif_card.setObjectName("InspectorCard")
        el = QVBoxLayout(exif_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(8)
        btn_col = QPushButton("▾  光学参数铭牌")
        btn_col.setObjectName("CardCollapseBtn")
        el.addWidget(btn_col)

        plaque = QFrame()
        plaque.setObjectName("ExifPlaque")
        pl = QVBoxLayout(plaque)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(6)
        cam = QLabel("SONY ILCE-1")
        cam.setObjectName("ExifCameraLine")
        lens = QLabel("FE 600mm F4 GM OSS")
        lens.setObjectName("ExifLensLine")
        pl.addWidget(cam)
        pl.addWidget(lens)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for m in ("600mm", "f/4.0", "1/3200s", "ISO 640"):
            ml = QLabel(m)
            ml.setObjectName("ExifMetricChip")
            chips.addWidget(ml)
        chips.addStretch(1)
        pl.addLayout(chips)
        el.addWidget(plaque)
        insp_col.addWidget(exif_card)

        insp_col.addStretch(1)
        lay.addLayout(insp_col, 1)
        return page

    def _build_tab_gallery_guide(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        lbl_g1 = QLabel("画廊照片卡片（PhotoGrid）")
        lbl_g1.setObjectName("CardSectionTitle")
        lay.addWidget(lbl_g1)

        self.preview_photo_grid = QListWidget()
        self.preview_photo_grid.setObjectName("PhotoGrid")
        self.preview_photo_grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.preview_photo_grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.preview_photo_grid.setMovement(QListWidget.Movement.Static)
        self.preview_photo_grid.setIconSize(QSize(172, 134))
        self.preview_photo_grid.setGridSize(QSize(192, 166))
        self.preview_photo_grid.setMaximumHeight(200)
        lay.addWidget(self.preview_photo_grid)

        lbl_g2 = QLabel("鸟种图鉴卡片（FieldGuideGrid）")
        lbl_g2.setObjectName("CardSectionTitle")
        lay.addWidget(lbl_g2)

        self.preview_guide_grid = QListWidget()
        self.preview_guide_grid.setObjectName("FieldGuideGrid")
        self.preview_guide_grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.preview_guide_grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.preview_guide_grid.setMovement(QListWidget.Movement.Static)
        self.preview_guide_grid.setIconSize(QSize(208, 196))
        self.preview_guide_grid.setGridSize(QSize(222, 210))
        self.preview_guide_grid.setSpacing(2)
        from bird_gallery.gui.motion import RippleGridDelegate
        self._preview_guide_delegate = RippleGridDelegate(self.preview_guide_grid)
        self.preview_guide_grid.setItemDelegate(self._preview_guide_delegate)
        lay.addWidget(self.preview_guide_grid, 1)

        return page

    def _build_tab_table(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        lbl = QLabel("观鸟记录数据表（无表头外圈线 · 竖线像素对齐 · 点击表头排序 & 拖拽列宽）")
        lbl.setObjectName("CardSectionTitle")
        lay.addWidget(lbl)

        table = QTableWidget(5, 5)
        table.setHorizontalHeaderLabels(["观测日期", "观鸟点", "鸟种数", "照片数", "来源"])
        self._table_sorter = configure_modern_table(
            table,
            column_types=("date", "text", "number", "number", "text"),
            initial_widths=(120, 260, 90, 90, 140),
        )
        rows = [
            ("2026-05-18", "福建 · 厦门五缘湾湿地公园", 34, 182, "观鸟记录中心"),
            ("2026-04-26", "海南 · 尖峰岭国家森林公园", 41, 216, "观鸟记录中心"),
            ("2026-03-15", "深圳 · 深圳湾红树林保护区", 29, 147, "本地手动记录"),
            ("2026-02-09", "北京 · 圆明园福海湿地", 22, 95, "eBird 导入"),
            ("2025-11-21", "云南 · 高黎贡山百花岭", 58, 364, "观鸟记录中心"),
        ]
        for r_idx, (dt, loc, sp_n, ph_n, src) in enumerate(rows):
            table.setItem(r_idx, 0, SortableTableWidgetItem(dt, sort_type="date"))
            table.setItem(r_idx, 1, SortableTableWidgetItem(loc, sort_type="text"))
            table.setItem(r_idx, 2, SortableTableWidgetItem(f"{sp_n} 种", sort_type="number", sort_value=sp_n))
            table.setItem(r_idx, 3, SortableTableWidgetItem(f"{ph_n} 张", sort_type="number", sort_value=ph_n))
            table.setItem(r_idx, 4, SortableTableWidgetItem(src, sort_type="text"))
        lay.addWidget(table, 1)
        return page

    # ---------------- State Sync & Live Preview ----------------

    def _refresh_card_previews(self) -> None:
        self.preview_photo_grid.clear()
        self.preview_guide_grid.clear()
        sample_dir = Path(tempfile.gettempdir()) / "bird_gallery_ui_studio_samples"
        sample_dir.mkdir(parents=True, exist_ok=True)
        for idx, (fname, sp_cn, latin, fam, count, badge, stack_n, qimg) in enumerate(self._sample_images):
            pix = render_photo_card_from_qimage(
                qimg,
                box_size=156,
                is_raw=False,
                species_cn=sp_cn,
                pair_badge=badge if "+" in badge else "",
                burst_badge=f"⧉ {stack_n}" if stack_n > 1 else "",
                burst_collapsed=stack_n > 1,
                pick_flag=1 if idx % 2 == 0 else 0,
                rating=5 if idx < 3 else 4,
                crop_fill=True,
            )
            it = QListWidgetItem(QIcon(pix), f"{sp_cn}")
            self.preview_photo_grid.addItem(it)
            if idx == 0:
                it.setSelected(True)

            cover_file: Path | None = None
            if idx < 3:
                cover_file = sample_dir / f"sample_{idx}.png"
                if not cover_file.exists():
                    qimg.save(str(cover_file), "PNG")
            g_pix = render_species_guide_pixmap(
                cover_file,
                width=208,
                height=196,
                is_lit=(idx < 3),
                photo_count=count if idx < 3 else 0,
                species_cn=sp_cn,
                scientific_name=latin,
                family_cn=fam,
            )
            g_it = QListWidgetItem(QIcon(g_pix), "")
            self.preview_guide_grid.addItem(g_it)

    def _load_profile_into_controls(self, prof: UIStyleProfile) -> None:
        self._syncing_controls = True
        try:
            if self.btn_preset_liquid_glass is not None:
                self.btn_preset_liquid_glass.setChecked(prof.preset_id == "liquid_glass")
            self.btn_preset_softo.setChecked(prof.preset_id == "softo")
            self.btn_preset_classic.setChecked(prof.preset_id == "classic")

            def _set_combo(combo: QComboBox, val: str) -> None:
                idx = combo.findData(val)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

            if self.combo_material is not None:
                _set_combo(self.combo_material, "liquid_glass" if prof.is_liquid_glass else "solid")
            _set_combo(self.combo_nav, prof.nav_active_style)
            _set_combo(self.combo_seg, prof.segment_active_style)
            _set_combo(self.combo_cta, prof.cta_style)
            _set_combo(self.combo_border, prof.border_softness)
            _set_combo(self.combo_density, prof.control_density)

            self.sl_card.set_value_silent(prof.radius_card)
            self.sl_btn.set_value_silent(prof.radius_btn)
            self.sl_pill.set_value_silent(prof.radius_pill_btn)
            self.sl_input.set_value_silent(prof.radius_input)
            self.sl_search.set_value_silent(prof.radius_search)
            self.sl_item.set_value_silent(prof.radius_item)
            self.sl_grid.set_value_silent(prof.radius_grid_card)
            self.sl_popup.set_value_silent(prof.radius_popup)
            self.sl_font.set_value_silent(prof.font_size_base)
            self.sl_table_pad.set_value_silent(prof.table_row_padding)

            self.btn_pick_accent.setText(f"主色 {prof.accent_override}" if prof.accent_override else "微调主色...")
        finally:
            self._syncing_controls = False

    def _collect_profile_from_controls(self) -> UIStyleProfile:
        r_pill = self.sl_pill.value()
        r_seg = max(4, r_pill - 3)
        return UIStyleProfile(
            preset_id="custom",
            display_name="自定义控件方案",
            radius_card=self.sl_card.value(),
            radius_btn=self.sl_btn.value(),
            radius_pill_btn=r_pill,
            radius_input=self.sl_input.value(),
            radius_search=self.sl_search.value(),
            radius_capsule=r_pill,
            radius_segment=r_seg,
            radius_item=self.sl_item.value(),
            radius_grid_card=self.sl_grid.value(),
            radius_popup=self.sl_popup.value(),
            card_border_px=0 if str(self.combo_border.currentData()) == "borderless" else 1,
            border_softness=str(self.combo_border.currentData() or "soft"),
            surface_material=(
                str(self.combo_material.currentData() or "solid")
                if self.combo_material is not None
                else "solid"
            ),
            nav_active_style=str(self.combo_nav.currentData() or "floating_pill"),
            segment_active_style=str(self.combo_seg.currentData() or "floating_pill"),
            cta_style=str(self.combo_cta.currentData() or "primary"),
            control_density=str(self.combo_density.currentData() or "airy"),
            font_size_base=self.sl_font.value(),
            table_row_padding=self.sl_table_pad.value(),
            accent_override=self._profile.accent_override,
        )

    def _apply_live_preview(self) -> None:
        apply_theme_to_app(
            QApplication.instance(),
            skin=self._preview_skin,
            mode=self._preview_mode,
            style_profile=self._profile,
        )
        apply_window_theme_chrome(self)
        self._refresh_card_previews()

    def _on_palette_switched(self, skin: str, mode: str) -> None:
        self._preview_skin = skin
        self._preview_mode = mode
        self._apply_live_preview()

    def _apply_preset(self, preset: UIStyleProfile) -> None:
        self._profile = preset
        self._load_profile_into_controls(preset)
        self._apply_live_preview()

    def _on_any_control_changed(self) -> None:
        if self._syncing_controls:
            return
        self._profile = self._collect_profile_from_controls()
        self._syncing_controls = True
        if self.btn_preset_liquid_glass is not None:
            self.btn_preset_liquid_glass.setChecked(False)
        self.btn_preset_softo.setChecked(False)
        self.btn_preset_classic.setChecked(False)
        self._syncing_controls = False
        self._apply_live_preview()

    def _on_pick_accent(self) -> None:
        base = get_base_theme(self._preview_skin, self._preview_mode)
        init_color = QColor(self._profile.accent_override or base.primary)
        chosen = QColorDialog.getColor(init_color, self, "选择主色点缀（留空则沿用原主题色）")
        if chosen.isValid():
            self._profile = replace(
                self._collect_profile_from_controls(),
                accent_override=chosen.name().upper(),
            )
            self.btn_pick_accent.setText(f"主色 {self._profile.accent_override}")
            self._apply_live_preview()

    def _on_clear_accent(self) -> None:
        self._profile = replace(self._profile, accent_override="")
        self.btn_pick_accent.setText("微调主色...")
        self._apply_live_preview()

    # ---------------- Persistence & Apply to Main App ----------------

    def _on_export_json(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出 UI 控件样式配置",
            str(self._target_dir / "bird_gallery_ui_style.json"),
            "JSON 配置文件 (*.json)",
        )
        if not path_str:
            return
        save_ui_style_profile(self._profile, Path(path_str))
        QMessageBox.information(self, "导出成功", f"已将当前 UI 控件样式导出到：\n{path_str}")

    def _on_import_json(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "导入 UI 控件样式配置",
            str(self._target_dir),
            "JSON 配置文件 (*.json)",
        )
        if not path_str:
            return
        try:
            raw = json.loads(Path(path_str).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("JSON 根节点必须是对象")
            self._profile = UIStyleProfile.from_dict(raw)
            self._load_profile_into_controls(self._profile)
            self._apply_live_preview()
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", f"无法解析样式配置文件：\n{exc}")

    def _on_reset_classic(self) -> None:
        self._profile = CLASSIC_STYLE_PROFILE
        self._load_profile_into_controls(self._profile)
        reset_ui_style_profile(data_dir=self._target_dir)
        self._applied_to_app = True
        self._apply_live_preview()
        if self._on_applied is not None:
            self._on_applied(self._profile, self._preview_skin, self._preview_mode)
        self.profile_applied.emit(self._profile, self._preview_skin, self._preview_mode)
        QMessageBox.information(self, "已恢复默认", "已清除自定义控件覆盖，恢复为鸟羽集原版经典控件样式。")

    def _on_apply_to_app(self) -> None:
        saved_path = save_ui_style_profile(self._profile, data_dir=self._target_dir)
        self._applied_to_app = True
        self._apply_live_preview()
        if self._on_applied is not None:
            self._on_applied(self._profile, self._preview_skin, self._preview_mode)
        self.profile_applied.emit(self._profile, self._preview_skin, self._preview_mode)
        QMessageBox.information(
            self,
            "已应用到鸟羽集本体",
            f"已将「{self._profile.display_name}」保存并应用到：\n{saved_path}\n\n"
            f"鸟羽集本体下次启动（或当前窗口）将自动加载这套 UI 控件风格，且原有布局与四套配色完全保留。",
        )

    def reject(self) -> None:
        # Restore main app's previous theme if embedded dialog was closed without applying
        if self.parent() is not None and not self._applied_to_app:
            apply_theme_to_app(
                QApplication.instance(),
                skin=self._orig_skin,
                mode=self._orig_mode,
                style_profile=self._orig_profile,
            )
        super().reject()


def launch_ui_studio(target_dir: Path | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("鸟羽集 UI 设计工坊")
    win = UIStyleStudioWindow(None, target_dir=target_dir)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(launch_ui_studio())
