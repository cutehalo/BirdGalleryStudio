"""Right-side Lightroom-style Inspector Panel for EXIF, Bird Species, Location, Date, and Multi-Albums.

Supports both already-imported catalog photos AND un-imported disk-browser photos via seamless
on-demand SQLite indexing (`catalog.ensure_indexed`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QElapsedTimer, QEvent, QRectF, QSize, QStringListModel, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.birdtrace_ai import (
    BIRDTRACE_LICENSE_LABEL,
    BirdTraceInferenceResult,
    BirdTracePrediction,
    get_cached_classifier,
    get_province_species_count,
    is_birdtrace_installed,
)
from bird_gallery.catalog import CatalogService
from bird_gallery.gui.motion import (
    SpringAccordionController,
    install_tactile_button_motion,
    sync_timer_to_screen,
)
from bird_gallery.china_regions import (
    infer_province_city,
    list_cities,
    list_provinces,
    normalize_province_name,
)
from bird_gallery.ebird import EBirdLocationService, suggest_short_spot_name
from bird_gallery.exposure_boost import ExposureBoostParams
from bird_gallery.gui.icons import get_svg_icon
from bird_gallery.gui.map_picker import MapPickerDialog
from bird_gallery.gui.region_selector import ChinaRegionComboLinker
from bird_gallery.gui.species_picker_dialog import (
    ChecklistSpeciesPickerDialog,
    QuickAddSpeciesDialog,
)
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import DatePickerLineEdit, ThemeTokens, get_active_theme, style_completer_popup
from bird_gallery.image_io import derive_taken_date, extract_exif
from bird_gallery.models import BirdingChecklist, ChecklistItem, PhotoRecord
from bird_gallery.undo import UndoManager


def _mix_qcolor(c1: QColor, c2: QColor, t: float) -> QColor:
    """Linearly interpolate between two QColors with factor *t* in [0, 1]."""
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * k)),
        int(round(c1.green() + (c2.green() - c1.green()) * k)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * k)),
    )


class _FloatingOverlayScrollBar(QWidget):
    """Zero-layout-width macOS-style floating vertical scrollbar that fades in only while scrolling."""

    STRIP_WIDTH = 12
    MARGIN_Y = 4
    MIN_THUMB_H = 34.0

    def __init__(self, area: QScrollArea) -> None:
        super().__init__(area)
        self._area = area
        self.setObjectName("InspectorOverlayScrollBar")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setVisible(False)

        self._alpha = 0.0
        self._target_alpha = 0.0
        self._hovered = False
        self._dragging = False
        self._drag_offset_y = 0.0

        self._clock = QElapsedTimer()
        self._fade_timer = QTimer(self)
        self._fade_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._fade_timer.setInterval(12)
        self._fade_timer.timeout.connect(self._tick_fade)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(1100)
        self._hide_timer.timeout.connect(self._start_fade_out)

        sb = area.verticalScrollBar()
        sb.valueChanged.connect(self._on_scroll_activity)
        sb.rangeChanged.connect(self._on_range_changed)
        area.installEventFilter(self)
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        aw = self._area.width()
        ah = self._area.height()
        x = max(0, aw - self.STRIP_WIDTH)
        h = max(0, ah - self.MARGIN_Y * 2)
        self.setGeometry(x, self.MARGIN_Y, self.STRIP_WIDTH, h)
        if self.isVisible():
            self.raise_()

    def _has_overflow(self) -> bool:
        sb = self._area.verticalScrollBar()
        return sb is not None and sb.maximum() > sb.minimum()

    def _thumb_geometry(self) -> tuple[float, float]:
        sb = self._area.verticalScrollBar()
        track_h = max(1.0, float(self.height()) - 4.0)
        rng = max(1, sb.maximum() - sb.minimum())
        page = max(1, sb.pageStep())
        thumb_h = max(self.MIN_THUMB_H, min(track_h, track_h * (page / float(rng + page))))
        travel = max(0.0, track_h - thumb_h)
        ratio = max(0.0, min(1.0, (sb.value() - sb.minimum()) / float(rng)))
        thumb_y = 2.0 + travel * ratio
        return thumb_y, thumb_h

    def reveal(self) -> None:
        if not self._has_overflow():
            self._hide_immediate()
            return
        self._sync_geometry()
        if not self.isVisible():
            self.setVisible(True)
        self.raise_()
        self._target_alpha = 1.0
        if not self._hovered and not self._dragging:
            self._hide_timer.start()
        else:
            self._hide_timer.stop()
        if not self._fade_timer.isActive() and self._alpha < 0.995:
            sync_timer_to_screen(self._fade_timer, self)
            self._clock.start()
            self._fade_timer.start()
        self.update()

    def _hide_immediate(self) -> None:
        self._fade_timer.stop()
        self._hide_timer.stop()
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._dragging = False
        self._hovered = False
        if self.isVisible():
            self.setVisible(False)

    def _start_fade_out(self) -> None:
        if self._hovered or self._dragging:
            return
        self._target_alpha = 0.0
        if not self._fade_timer.isActive():
            sync_timer_to_screen(self._fade_timer, self)
            self._clock.start()
            self._fade_timer.start()

    def _tick_fade(self) -> None:
        dt = max(0.001, min(0.034, self._clock.nsecsElapsed() * 1e-9)) if self._clock.isValid() else 0.012
        self._clock.restart()
        if self._target_alpha > self._alpha:
            self._alpha = min(1.0, self._alpha + dt * 8.5)
            if self._alpha >= 0.995:
                self._alpha = 1.0
                self._fade_timer.stop()
        else:
            self._alpha = max(0.0, self._alpha - dt * 4.2)
            if self._alpha <= 0.01:
                self._alpha = 0.0
                self._fade_timer.stop()
                self.setVisible(False)
                return
        self.update()

    def _on_scroll_activity(self, _value: int) -> None:
        self.reveal()

    def _on_range_changed(self, min_v: int, max_v: int) -> None:
        if max_v <= min_v:
            self._hide_immediate()
        elif self.isVisible():
            self._sync_geometry()
            self.update()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._area and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._sync_geometry()
            if not self._has_overflow():
                self._hide_immediate()
        return False

    def wheelEvent(self, event) -> None:  # noqa: N802
        vp = self._area.viewport()
        if vp is not None:
            QApplication.sendEvent(vp, event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._hide_timer.stop()
        self.reveal()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        if not self._dragging:
            self._hide_timer.start(800)
        self.update()
        super().leaveEvent(event)

    def _scroll_to_y(self, y: float) -> None:
        sb = self._area.verticalScrollBar()
        rng = sb.maximum() - sb.minimum()
        if rng <= 0:
            return
        _ty, thumb_h = self._thumb_geometry()
        track_h = max(1.0, float(self.height()) - 4.0)
        travel = max(1.0, track_h - thumb_h)
        ratio = max(0.0, min(1.0, (y - 2.0) / travel))
        sb.setValue(int(round(sb.minimum() + ratio * rng)))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._has_overflow():
            y = float(event.position().y())
            thumb_y, thumb_h = self._thumb_geometry()
            self._dragging = True
            self._hide_timer.stop()
            if thumb_y <= y <= thumb_y + thumb_h:
                self._drag_offset_y = y - thumb_y
            else:
                self._drag_offset_y = thumb_h * 0.5
                self._scroll_to_y(y - self._drag_offset_y)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._scroll_to_y(float(event.position().y()) - self._drag_offset_y)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if not self._hovered:
                self._hide_timer.start(800)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._alpha <= 0.01 or not self._has_overflow():
            return
        tok = get_active_theme()
        thumb_y, thumb_h = self._thumb_geometry()
        bar_w = 7.0 if (self._hovered or self._dragging) else 4.5
        bar_x = float(self.width()) - bar_w - 2.5
        rect = QRectF(bar_x, thumb_y, bar_w, thumb_h)
        radius = bar_w * 0.5

        base_alpha = 148 if (self._hovered or self._dragging) else 96
        if tok.is_dark:
            col = QColor(232, 238, 245, int(round(base_alpha * self._alpha)))
        else:
            col = QColor(28, 38, 33, int(round(base_alpha * self._alpha)))

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(rect, radius, radius)
        p.end()


def compute_ai_prediction_card_colors(
    confidence: float,
    *,
    is_checklist_match: bool,
    tok: ThemeTokens,
) -> tuple[str, str, str]:
    """Compute `(border_hex, bg_css, badge_fg_hex)` for an AI prediction card.

    - Standard mode: border color depth scales smoothly & monotonically with *confidence*
      (higher probability -> deeper/richer border stroke).
    - Checklist-match mode: overrides the probability border with a high-contrast highlight
      stroke using the exact same border style.
    """
    if is_checklist_match:
        if tok.is_dark:
            return ("#FFA726", "rgba(255, 167, 38, 0.14)", "#1A1205")
        return ("#E07000", "rgba(224, 112, 0, 0.08)", "#FFFFFF")

    conf = max(0.0, min(1.0, float(confidence)))
    # Perceptual gamma curve makes 5% / 30% / 65% / 95% depth steps clearly distinguishable
    u = conf ** 0.70
    base_surface = QColor(tok.card_bg)
    pri = QColor(tok.primary)
    if tok.is_dark:
        low_col = _mix_qcolor(base_surface, pri, 0.16)
        high_col = pri.lighter(115)
        bg_css = tok.sub_header_bg
    else:
        low_col = _mix_qcolor(base_surface, pri, 0.14)
        high_col = pri.darker(130)
        bg_css = tok.stage_bg

    border_col = _mix_qcolor(low_col, high_col, u)
    return (border_col.name().upper(), bg_css, tok.on_primary)


class _ElidedLabel(QLabel):
    """Single-line label that elides overflowing text cleanly with '...' without inflating minWidth."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        super().setText(text)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width()))
        self.style().drawItemText(
            painter,
            self.rect(),
            int(self.alignment() | Qt.AlignmentFlag.AlignVCenter),
            self.palette(),
            self.isEnabled(),
            elided,
            self.foregroundRole(),
        )


class _BirdTraceInferWorker(QThread):
    """Runs BirdTrace-FastViT-MA36 ONNX inference off the UI thread."""

    finished_ok = Signal(int, str, object)  # (request_id, photo_path, BirdTraceInferenceResult)
    failed = Signal(int, str, str)          # (request_id, photo_path, error_message)

    def __init__(
        self,
        request_id: int,
        photo_path: str,
        data_dir: Path,
        taxonomy,
        *,
        crop_box_norm: tuple[float, float, float, float] | None = None,
        region: str = "china",
        exposure_boost: ExposureBoostParams | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._request_id = request_id
        self._photo_path = photo_path
        self._data_dir = data_dir
        self._taxonomy = taxonomy
        self._crop_box_norm = crop_box_norm
        self._region = region
        self._exposure_boost = exposure_boost

    def run(self) -> None:
        try:
            clf = get_cached_classifier(self._data_dir, taxonomy=self._taxonomy)
            result = clf.predict_path(
                self._photo_path,
                crop_box_norm=self._crop_box_norm,
                top_k=5,
                region=self._region,
                exposure_boost=self._exposure_boost,
            )
            self.finished_ok.emit(self._request_id, self._photo_path, result)
        except Exception as exc:
            self.failed.emit(self._request_id, self._photo_path, str(exc))


class InspectorPanel(QScrollArea):
    """Right sidebar supporting single-photo inspection and multi-photo batch classification."""

    photos_modified = Signal(str)  # Emits human-readable status message after modification
    albums_modified = Signal()  # Emitted when albums are created or membership changes
    open_location_manager_requested = Signal()  # Opens Favorite Spots & eBird Hotspot dialog
    open_checklist_manager_requested = Signal(str, str)  # (obs_date, location_name)
    edit_tags_requested = Signal()  # Opens multi-select bird trait tagging dialog
    ai_crop_mode_toggled = Signal(bool)  # Toggles custom box-selection mode on Loupe canvas
    ai_clear_crop_requested = Signal()   # Clears drawn box on Loupe canvas
    lifer_unlocked = Signal(str, str)    # Emitted when a previously unlit species is lit for the first time (cn, sci)

    def __init__(self, catalog: CatalogService, undo_manager: UndoManager | None = None) -> None:
        super().__init__()
        self.catalog = catalog
        self.undo_manager = undo_manager if undo_manager is not None else UndoManager(catalog.db)
        self.ebird_svc = EBirdLocationService(catalog.db)
        self._selected_photos: list[PhotoRecord] = []
        self._recent_species: list[str] = []
        self._current_ebird_loc_id: str | None = None
        self._active_date_str: str = ""
        self._active_date_checklists: list[BirdingChecklist] = []
        self._active_date_items: list[ChecklistItem] = []
        self._updating_checks = False
        self._syncing_loc_admin = False
        self._admin_combos_edited_by_user = False
        self._in_loupe_mode = False
        self._ai_model_installed = is_birdtrace_installed(self.catalog.db.db_path.parent)
        self._ai_crop_box_norm: tuple[float, float, float, float] | None = None
        self._ai_exposure_boost: ExposureBoostParams | None = None
        self._ai_exposure_sync: bool = True
        self._ai_last_boost_label: str = ""
        self._ai_request_id = 0
        self._ai_last_photo_path: str = ""
        self._ai_last_predictions: list[BirdTracePrediction] = []
        self._session_ai_provider = None
        self._session_ai_saver = None
        self._ai_worker: _BirdTraceInferWorker | None = None
        self._ai_workers: list[_BirdTraceInferWorker] = []
        self._stickers: StickerIconProvider | None = None
        self._last_modified_ids: list[int] = []
        self._last_modified_kind: str = ""

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(300)
        self.setMaximumWidth(380)

        self._overlay_scrollbar = _FloatingOverlayScrollBar(self)

        container = QFrame()
        container.setObjectName("InspectorScrollRoot")
        container.setMinimumWidth(0)
        self.setWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(10, 10, 10, 14)
        root.setSpacing(10)

        self._collapsible_cards: list[tuple[QPushButton, QWidget, str]] = []
        self._accordion_ctrls: dict[str, SpringAccordionController] = {}

        def _make_card(
            title: str,
            hint: str = "",
            right_widget: QWidget | None = None,
            *,
            collapse_key: str = "",
            default_collapsed: bool = False,
        ) -> tuple[QFrame, QVBoxLayout]:
            card = QFrame()
            card.setObjectName("InspectorCard")
            card.setMinimumWidth(0)
            outer = QVBoxLayout(card)
            outer.setContentsMargins(12, 11, 12, 12)
            outer.setSpacing(6)
            hdr = QHBoxLayout()
            hdr.setSpacing(6)
            if collapse_key:
                btn_t = QPushButton(title)
                btn_t.setObjectName("CardCollapseBtn")
                btn_t.setIconSize(QSize(13, 13))
                btn_t.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_t.setToolTip("点击折叠或展开此区域")
                hdr.addWidget(btn_t)
            else:
                lbl_t = QLabel(title)
                lbl_t.setObjectName("CardSectionTitle")
                hdr.addWidget(lbl_t)
                btn_t = None
            hdr.addStretch(1)
            if hint:
                lbl_h = QLabel(hint)
                lbl_h.setObjectName("CardSectionHint")
                hdr.addWidget(lbl_h)
            if right_widget is not None:
                hdr.addWidget(right_widget)
            outer.addLayout(hdr)

            body = QWidget()
            body.setObjectName("TransparentContainer")
            v = QVBoxLayout(body)
            v.setContentsMargins(0, 2, 0, 0)
            v.setSpacing(8)
            outer.addWidget(body)

            if btn_t is not None and collapse_key:
                saved = self.catalog.db.get_setting(
                    f"inspector_collapse_{collapse_key}",
                    "1" if default_collapsed else "0",
                )
                is_collapsed = saved == "1"
                acc_ctrl = SpringAccordionController(
                    btn_t,
                    body,
                    expanded=(not is_collapsed),
                    icon_size=13,
                )
                self._accordion_ctrls[collapse_key] = acc_ctrl
                self._collapsible_cards.append((btn_t, body, collapse_key))

                def _toggle(_c: bool = False, ctrl=acc_ctrl, k=collapse_key) -> None:
                    now_vis = ctrl.toggle(animate=self.isVisible())
                    self.catalog.db.set_setting(f"inspector_collapse_{k}", "0" if now_vis else "1")

                btn_t.clicked.connect(_toggle)

            return card, v

        # Selection Hero Card + Toast Feedback
        hero_card = QFrame()
        hero_card.setObjectName("SelectionHeroCard")
        hero_v = QVBoxLayout(hero_card)
        hero_v.setContentsMargins(12, 10, 12, 10)
        hero_v.setSpacing(4)
        self.lbl_selection = QLabel("未选中照片")
        self.lbl_selection.setWordWrap(True)
        self.lbl_selection.setObjectName("SelectionTitleLabel")
        hero_v.addWidget(self.lbl_selection)
        root.addWidget(hero_card)

        self.lbl_feedback = QLabel("")
        self.lbl_feedback.setWordWrap(True)
        self.lbl_feedback.setVisible(False)
        self.lbl_feedback.setObjectName("FeedbackBanner")
        root.addWidget(self.lbl_feedback)

        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(lambda: self.lbl_feedback.setVisible(False))

        # ---- 1. Optical Parameters Plaque & EXIF Studio Card (Topmost Card) ----
        self.card_exif, exif_v = _make_card("光学参数与原片", "EXIF", collapse_key="exif")

        plaque = QFrame()
        plaque.setObjectName("ExifPlaque")
        plaque_v = QVBoxLayout(plaque)
        plaque_v.setContentsMargins(10, 9, 10, 9)
        plaque_v.setSpacing(6)

        self.lbl_exif_cam = QLabel("-")
        self.lbl_exif_cam.setObjectName("ExifCameraLine")
        self.lbl_exif_cam.setMinimumWidth(10)
        plaque_v.addWidget(self.lbl_exif_cam)

        self.lbl_exif_lens = QLabel("-")
        self.lbl_exif_lens.setObjectName("ExifLensLine")
        self.lbl_exif_lens.setWordWrap(True)
        self.lbl_exif_lens.setMinimumWidth(10)
        plaque_v.addWidget(self.lbl_exif_lens)

        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 2, 0, 0)
        chips_row.setSpacing(5)
        self.lbl_exif_focal = QLabel("-")
        self.lbl_exif_ap = QLabel("-")
        self.lbl_exif_shutter = QLabel("-")
        self.lbl_exif_iso = QLabel("-")
        for chip in (self.lbl_exif_focal, self.lbl_exif_ap, self.lbl_exif_shutter, self.lbl_exif_iso):
            chip.setObjectName("ExifMetricChip")
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chips_row.addWidget(chip, 1)
        plaque_v.addLayout(chips_row)
        exif_v.addWidget(plaque)

        # Keep hidden combined label for backward compatibility
        self.lbl_exif_exp = QLabel("-")
        self.lbl_exif_exp.setVisible(False)

        exif_form = QFormLayout()
        exif_form.setContentsMargins(0, 2, 0, 2)
        exif_form.setSpacing(4)
        exif_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.lbl_exif_dim = QLabel("-")
        self.lbl_exif_time = QLabel("-")
        self.lbl_exif_path = QLabel("-")
        self.lbl_exif_path.setWordWrap(True)
        self.lbl_exif_path.setMinimumWidth(10)
        self.lbl_exif_path.setObjectName("MutedHintLabel")

        for val_w in (self.lbl_exif_dim, self.lbl_exif_time):
            val_w.setMinimumWidth(10)
            val_w.setObjectName("SecondaryBodyLabel")

        def _exif_key(txt: str) -> QLabel:
            k = QLabel(txt)
            k.setObjectName("MutedHintLabel")
            return k

        exif_form.addRow(_exif_key("画幅大小"), self.lbl_exif_dim)
        exif_form.addRow(_exif_key("快门时刻"), self.lbl_exif_time)
        exif_form.addRow(_exif_key("存储路径"), self.lbl_exif_path)
        exif_v.addLayout(exif_form)

        self.btn_reveal = QPushButton("在资源管理器中定位原图")
        self.btn_reveal.setObjectName("SubtleActionBtn")
        self.btn_reveal.setMinimumWidth(0)
        self.btn_reveal.setIconSize(QSize(14, 14))
        self.btn_reveal.clicked.connect(self._reveal_in_explorer)
        exif_v.addWidget(self.btn_reveal)

        root.addWidget(self.card_exif)

        # ---- 2. Bird Species Classification (Streamlined Single-Row Input + Multi-Species + Same-Date Reports) ----
        self.card_species, sp_layout = _make_card("鸟种图鉴归类", collapse_key="species")

        self.lbl_current_species = QLabel("当前鸟种：-")
        self.lbl_current_species.setWordWrap(True)
        self.lbl_current_species.setObjectName("SpeciesStatusLabel")
        sp_layout.addWidget(self.lbl_current_species)

        self.current_species_tags_box = QWidget()
        self.current_species_tags_box.setObjectName("TransparentContainer")
        self.current_species_tags_layout = QGridLayout(self.current_species_tags_box)
        self.current_species_tags_layout.setContentsMargins(0, 0, 0, 2)
        self.current_species_tags_layout.setSpacing(5)
        self.current_species_tags_box.setVisible(False)
        sp_layout.addWidget(self.current_species_tags_box)

        self.sp_input_row = QHBoxLayout()
        self.sp_input_row.setSpacing(5)

        self.edit_species = QLineEdit()
        self.edit_species.setPlaceholderText("输入鸟名 / 拼音(如 ptcn) / 学名，回车归类")
        self.edit_species.setClearButtonEnabled(True)
        self.edit_species.textEdited.connect(self._on_species_text_edited)
        self.edit_species.returnPressed.connect(self._apply_species)
        self._species_completer_model = QStringListModel(self)
        self._species_completer = QCompleter(self._species_completer_model, self)
        self._species_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._species_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._species_completer.setMaxVisibleItems(14)
        self._species_completer.activated.connect(self._on_species_completer_activated)
        style_completer_popup(self._species_completer)
        self.edit_species.setCompleter(self._species_completer)
        self.sp_input_row.addWidget(self.edit_species, 1)

        self.btn_plus_species = QPushButton("＋")
        self.btn_plus_species.setObjectName("PlusSpeciesBtn")
        self.btn_plus_species.setFixedSize(32, 30)
        self.btn_plus_species.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_plus_species.setToolTip("支持多鸟共存：输入框已填鸟名时直接追加到当前照片，未填时弹出多选搜索框")
        self.btn_plus_species.clicked.connect(self._on_plus_add_species)
        self.sp_input_row.addWidget(self.btn_plus_species)
        sp_layout.addLayout(self.sp_input_row)

        # Recent recommendation: strictly ONLY the 1 most recently selected species
        self.recent_species_box = QWidget()
        self.recent_species_box.setObjectName("TransparentContainer")
        self.recent_species_layout = QHBoxLayout(self.recent_species_box)
        self.recent_species_layout.setContentsMargins(0, 1, 0, 1)
        self.recent_species_layout.setSpacing(5)
        sp_layout.addWidget(self.recent_species_box)

        # Same-Date Personal Birding Report Section (hidden unless photo's date has reports!)
        sep_cl = QFrame()
        sep_cl.setObjectName("SectionDivider")
        sep_cl.setFixedHeight(1)
        sp_layout.addWidget(sep_cl)

        self.cl_priority_box = QWidget()
        self.cl_priority_box.setObjectName("TransparentContainer")
        cl_box_v = QVBoxLayout(self.cl_priority_box)
        cl_box_v.setContentsMargins(0, 2, 0, 0)
        cl_box_v.setSpacing(5)

        cl_hdr_row = QHBoxLayout()
        cl_hdr_row.setSpacing(4)
        self.lbl_cl_banner = QLabel("观鸟报告")
        self.lbl_cl_banner.setWordWrap(True)
        self.lbl_cl_banner.setObjectName("MutedHintLabel")
        cl_hdr_row.addWidget(self.lbl_cl_banner, 1)

        self.btn_apply_cl_loc = QPushButton("套用地点")
        self.btn_apply_cl_loc.setVisible(False)
        self.btn_apply_cl_loc.clicked.connect(self._apply_checklist_location_to_photos)

        self.btn_open_cl_mgr = QPushButton("＋ 添加报告")
        self.btn_open_cl_mgr.setObjectName("CompactActionBtn")
        self.btn_open_cl_mgr.setToolTip("手动添加或输入观鸟记录中心报告ID/链接获取该日期观鸟报告")
        self.btn_open_cl_mgr.clicked.connect(self._request_open_checklist_manager)
        cl_hdr_row.addWidget(self.btn_open_cl_mgr)
        cl_box_v.addLayout(cl_hdr_row)

        self.cl_report_area = QWidget()
        self.cl_report_area.setObjectName("ClReportArea")
        self.cl_report_buttons_layout = QVBoxLayout(self.cl_report_area)
        self.cl_report_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.cl_report_buttons_layout.setSpacing(5)
        self.cl_report_area.setVisible(False)
        cl_box_v.addWidget(self.cl_report_area)

        sp_layout.addWidget(self.cl_priority_box)

        # Feature Tags summary + popup trigger (kept clean: no extra badges on grid cards)
        sep_tags = QFrame()
        sep_tags.setObjectName("SectionDivider")
        sep_tags.setFixedHeight(1)
        sp_layout.addWidget(sep_tags)

        tag_row = QHBoxLayout()
        tag_row.setSpacing(6)
        self.lbl_trait_tags = QLabel("特征标签：未设置")
        self.lbl_trait_tags.setWordWrap(True)
        self.lbl_trait_tags.setObjectName("MutedHintLabel")
        tag_row.addWidget(self.lbl_trait_tags, 1)

        self.btn_edit_trait_tags = QPushButton("设置标签...")
        self.btn_edit_trait_tags.setObjectName("CompactActionBtn")
        self.btn_edit_trait_tags.setIconSize(QSize(13, 13))
        self.btn_edit_trait_tags.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_trait_tags.setToolTip("打开多选弹窗设置鸟类行为/羽态/氛围或自定义特征标签")
        self.btn_edit_trait_tags.clicked.connect(self.edit_tags_requested.emit)
        tag_row.addWidget(self.btn_edit_trait_tags)
        sp_layout.addLayout(tag_row)

        root.addWidget(self.card_species)

        # ---- 2B. Dedicated Offline AI Bird ID Card (Strictly Loupe-mode & only when BirdTrace model is installed) ----
        self.card_ai_id, ai_layout = _make_card(
            "离线 AI 识鸟",
            hint="BirdTrace",
            collapse_key="ai_birdtrace",
        )
        self.card_ai_id.setMinimumWidth(0)
        self.card_ai_id.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        # Row 1: Two balanced compact buttons (never overflows 300px sidebar even in Softo airy density)
        ai_btn_row = QHBoxLayout()
        ai_btn_row.setSpacing(6)

        self.btn_ai_identify = QPushButton("识别整图")
        self.btn_ai_identify.setObjectName("PrimaryButton")
        self.btn_ai_identify.setMinimumWidth(0)
        self.btn_ai_identify.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_ai_identify.setStyleSheet("padding: 6px 10px; border-radius: 10px; min-height: 20px;")
        self.btn_ai_identify.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_identify.setToolTip("使用本地 BirdTrace-FastViT-MA36 模型离线识别当前照片（或框选区域）")
        self.btn_ai_identify.clicked.connect(self.trigger_ai_identify)
        install_tactile_button_motion(self.btn_ai_identify, primary=True)
        from bird_gallery.gui.motion_preview_18 import attach_morphing_button_state

        self._ai_btn_morph = attach_morphing_button_state(self.btn_ai_identify)
        ai_btn_row.addWidget(self.btn_ai_identify, 3)

        self.btn_ai_crop = QPushButton("框选区域")
        self.btn_ai_crop.setObjectName("SubtleActionBtn")
        self.btn_ai_crop.setCheckable(True)
        self.btn_ai_crop.setMinimumWidth(0)
        self.btn_ai_crop.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_ai_crop.setStyleSheet("padding: 6px 8px; border-radius: 10px; min-height: 20px;")
        self.btn_ai_crop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_crop.setToolTip("开启后直接在左侧大图上拖拽框选目标小鸟，松手即自动识别该区域")
        self.btn_ai_crop.toggled.connect(self._on_ai_crop_btn_toggled)
        install_tactile_button_motion(self.btn_ai_crop, primary=False)
        ai_btn_row.addWidget(self.btn_ai_crop, 2)
        ai_layout.addLayout(ai_btn_row)

        # Row 2: Regional distribution selector (全国 / 全球 / 34 省市自治区)
        region_row = QHBoxLayout()
        region_row.setSpacing(6)
        lbl_reg = QLabel("所在地区")
        lbl_reg.setObjectName("MutedHintLabel")
        region_row.addWidget(lbl_reg)

        self.combo_ai_region = QComboBox()
        self.combo_ai_region.setMinimumWidth(0)
        self.combo_ai_region.setMinimumContentsLength(4)
        self.combo_ai_region.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_ai_region.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        if self.combo_ai_region.view() is not None:
            self.combo_ai_region.view().setMinimumWidth(200)
        self.combo_ai_region.setToolTip("根据所选地区的真实鸟种分布调整候选排序与分布标记（本省分布 / 国内其他 / 域外）")
        self.combo_ai_region.addItem("全国（中国名录）", "china")
        self.combo_ai_region.addItem("全球（不限地区）", "world")
        for prov in list_provinces():
            cnt = get_province_species_count(prov)
            label = f"{prov}（{cnt} 种）" if cnt > 0 else prov
            self.combo_ai_region.addItem(label, prov)
        saved_region = (self.catalog.db.get_setting("ai_birdtrace_region", "china") or "china").strip()
        reg_idx = self.combo_ai_region.findData(saved_region)
        if reg_idx >= 0:
            self.combo_ai_region.setCurrentIndex(reg_idx)
        self.combo_ai_region.currentIndexChanged.connect(self._on_ai_region_changed)
        region_row.addWidget(self.combo_ai_region, 1)
        ai_layout.addLayout(region_row)

        # Row 3: Status line + Clear Crop button
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.lbl_ai_status = QLabel("点击「识别整图」或「框选区域」开始识别")
        self.lbl_ai_status.setObjectName("MutedHintLabel")
        self.lbl_ai_status.setWordWrap(True)
        self.lbl_ai_status.setMinimumWidth(0)
        self.lbl_ai_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        status_row.addWidget(self.lbl_ai_status, 1)

        self.btn_ai_clear_crop = QPushButton("清除框选")
        self.btn_ai_clear_crop.setObjectName("CompactActionBtn")
        self.btn_ai_clear_crop.setStyleSheet("padding: 2px 8px; border-radius: 8px; min-height: 18px;")
        self.btn_ai_clear_crop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ai_clear_crop.setToolTip("清除当前自定义框选区域")
        self.btn_ai_clear_crop.setVisible(False)
        self.btn_ai_clear_crop.clicked.connect(self._on_ai_clear_crop_clicked)
        status_row.addWidget(self.btn_ai_clear_crop, 0, Qt.AlignmentFlag.AlignTop)
        ai_layout.addLayout(status_row)

        self.ai_results_box = QWidget()
        self.ai_results_box.setObjectName("TransparentContainer")
        self.ai_results_box.setMinimumWidth(0)
        self.ai_results_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.ai_results_layout = QVBoxLayout(self.ai_results_box)
        self.ai_results_layout.setContentsMargins(0, 2, 0, 0)
        self.ai_results_layout.setSpacing(5)
        self.ai_results_box.setVisible(False)
        ai_layout.addWidget(self.ai_results_box)

        lbl_ai_attr = QLabel(f"BirdTrace-FastViT-MA36 · {BIRDTRACE_LICENSE_LABEL}")
        lbl_ai_attr.setObjectName("MutedHintLabel")
        lbl_ai_attr.setWordWrap(True)
        lbl_ai_attr.setMinimumWidth(0)
        lbl_ai_attr.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ai_layout.addWidget(lbl_ai_attr)

        self.card_ai_id.setVisible(False)
        root.addWidget(self.card_ai_id)

        # ---- 3. Date & Location Studio Card ----
        self.btn_map_pick = QPushButton("地图选点")
        self.btn_map_pick.setObjectName("MapPickBtn")
        self.btn_map_pick.setToolTip("在地图上点击或拖动标记微调拍摄经纬度、省市与观鸟点")
        self.btn_map_pick.clicked.connect(self._open_map_picker_for_selection)
        card_loc, loc_layout = _make_card("时间与观鸟点", right_widget=self.btn_map_pick, collapse_key="location")

        date_row = QHBoxLayout()
        date_row.setSpacing(5)
        self.edit_date = DatePickerLineEdit()
        self.edit_date.setPlaceholderText("YYYY-MM-DD (如 2026-10-05)")
        self.edit_date.returnPressed.connect(self._apply_date)
        self.edit_date.date_picked.connect(lambda _d: self._apply_date())
        self.btn_save_date = QPushButton("保存")
        self.btn_save_date.setObjectName("SubtleActionBtn")
        self.btn_save_date.clicked.connect(self._apply_date)
        lbl_dt = QLabel("日期")
        lbl_dt.setObjectName("SecondaryBodyLabel")
        date_row.addWidget(lbl_dt)
        date_row.addWidget(self.edit_date, 1)
        date_row.addWidget(self.btn_save_date)
        loc_layout.addLayout(date_row)

        admin_row = QHBoxLayout()
        admin_row.setSpacing(5)
        self.combo_loc_prov = QComboBox()
        self.combo_loc_prov.setMinimumWidth(0)
        self.combo_loc_prov.setMinimumContentsLength(2)
        self.combo_loc_prov.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_loc_prov.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self.combo_loc_city = QComboBox()
        self.combo_loc_city.setMinimumWidth(0)
        self.combo_loc_city.setMinimumContentsLength(2)
        self.combo_loc_city.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_loc_city.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._region_linker = ChinaRegionComboLinker(
            self.combo_loc_prov,
            self.combo_loc_city,
            prov_placeholder="省(如 gd)",
            city_placeholder="市(如 sz)",
        )
        self._region_linker.region_changed.connect(self._on_admin_combos_edited_by_user)
        if self.combo_loc_prov.lineEdit() is not None:
            self.combo_loc_prov.lineEdit().textEdited.connect(self._on_admin_combos_edited_by_user)
        if self.combo_loc_city.lineEdit() is not None:
            self.combo_loc_city.lineEdit().textEdited.connect(self._on_admin_combos_edited_by_user)

        lbl_pv = QLabel("省")
        lbl_pv.setObjectName("SecondaryBodyLabel")
        lbl_ct = QLabel("市")
        lbl_ct.setObjectName("SecondaryBodyLabel")
        admin_row.addWidget(lbl_pv)
        admin_row.addWidget(self.combo_loc_prov, 1)
        admin_row.addWidget(lbl_ct)
        admin_row.addWidget(self.combo_loc_city, 1)
        loc_layout.addLayout(admin_row)

        loc_row = QHBoxLayout()
        loc_row.setSpacing(5)
        self.edit_location = QLineEdit()
        self.edit_location.setPlaceholderText("输入常用点 / 搜eBird热点(拼音如 ymy) / L码")
        self.edit_location.setClearButtonEnabled(True)
        self.edit_location.textEdited.connect(self._on_location_text_edited)
        self.edit_location.returnPressed.connect(self._apply_location)
        self._loc_completer_model = QStringListModel(self)
        self._loc_completer = QCompleter(self._loc_completer_model, self)
        self._loc_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._loc_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._loc_completer.setMaxVisibleItems(14)
        self._loc_completer.activated.connect(self._on_location_completer_activated)
        style_completer_popup(self._loc_completer)
        self.edit_location.setCompleter(self._loc_completer)

        self.btn_save_loc = QPushButton("保存")
        self.btn_save_loc.setObjectName("SubtleActionBtn")
        self.btn_save_loc.clicked.connect(self._apply_location)
        loc_row.addWidget(self.edit_location, 1)
        loc_row.addWidget(self.btn_save_loc)
        loc_layout.addLayout(loc_row)

        self.fav_spots_box = QWidget()
        self.fav_spots_box.setObjectName("TransparentContainer")
        self.fav_spots_layout = QGridLayout(self.fav_spots_box)
        self.fav_spots_layout.setContentsMargins(0, 2, 0, 0)
        self.fav_spots_layout.setSpacing(4)
        loc_layout.addWidget(self.fav_spots_box)

        self.btn_manage_locations = QPushButton("管理常用观鸟点与热点...")
        self.btn_manage_locations.setObjectName("SubtleActionBtn")
        self.btn_manage_locations.setMinimumWidth(0)
        self.btn_manage_locations.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_manage_locations.setToolTip("管理常用观鸟点与 eBird 热点关联")
        self.btn_manage_locations.clicked.connect(self.open_location_manager_requested.emit)
        loc_layout.addWidget(self.btn_manage_locations)

        root.addWidget(card_loc)

        # ---- 4. Multi-Album Membership Studio Card ----
        card_albums, alb_layout = _make_card("所属相册", "支持一图多属", collapse_key="albums")

        self.album_checks_container = QWidget()
        self.album_checks_container.setObjectName("TransparentContainer")
        self.album_checks_layout = QVBoxLayout(self.album_checks_container)
        self.album_checks_layout.setContentsMargins(2, 0, 2, 2)
        self.album_checks_layout.setSpacing(5)
        alb_layout.addWidget(self.album_checks_container)

        new_alb_row = QHBoxLayout()
        new_alb_row.setSpacing(5)
        self.edit_new_album = QLineEdit()
        self.edit_new_album.setPlaceholderText("新建相册名（如：年度飞版）")
        self.edit_new_album.returnPressed.connect(self._create_and_assign_album)
        self.btn_add_alb = QPushButton("＋ 新建")
        self.btn_add_alb.setObjectName("SubtleActionBtn")
        self.btn_add_alb.clicked.connect(self._create_and_assign_album)
        new_alb_row.addWidget(self.edit_new_album, 1)
        new_alb_row.addWidget(self.btn_add_alb)
        alb_layout.addLayout(new_alb_row)

        root.addWidget(card_albums)
        root.addStretch(1)

        self._seed_recent_species_from_db()
        self.refresh_completers()
        self._refresh_inspector_icons()
        self.set_selected_photos([])

    # ---------------- Helpers & Refreshers ----------------

    def _show_feedback(self, msg: str) -> None:
        self.lbl_feedback.setText(msg)
        self.lbl_feedback.setVisible(True)
        self._feedback_timer.start(3500)

    def _seed_recent_species_from_db(self) -> None:
        self._recent_species = []
        summary = self.catalog.db.get_photographed_species_summary()
        for item in summary[:1]:
            sp = str(item.get("species_cn") or "")
            if sp:
                self._recent_species = [sp]
                break
        self._render_recent_species_buttons()

    def refresh_completers(self) -> None:
        self._render_favorite_spot_buttons()
        self._refresh_date_checklist_priority()

    def _sync_collapse_icon(self, btn: QPushButton, is_expanded: bool) -> None:
        acc = getattr(btn, "_spring_accordion", None)
        if acc is not None:
            acc.refresh_icon(force=True)
            return
        col = get_active_theme().text_muted
        btn.setIcon(get_svg_icon("chevron_down" if is_expanded else "chevron_right", color=col, size=13))

    def _refresh_inspector_icons(self) -> None:
        tok = get_active_theme()
        for btn, body, _k in self._collapsible_cards:
            acc = getattr(btn, "_spring_accordion", None)
            if acc is not None:
                acc.refresh_icon(force=True)
            else:
                self._sync_collapse_icon(btn, body.isVisible())
        self.btn_reveal.setIcon(get_svg_icon("folder", color=tok.text_secondary, size=14))
        self.btn_edit_trait_tags.setIcon(get_svg_icon("tag", color=tok.text_primary, size=13))

    def apply_theme(self) -> None:
        """Re-apply theme palettes to QCompleter top-level popups and dynamic pills."""
        style_completer_popup(self._species_completer)
        style_completer_popup(self._loc_completer)
        self._region_linker.refresh_theme()
        self.edit_date.refresh_icon()
        self._refresh_inspector_icons()
        self._render_current_species_tags()
        self._render_recent_species_buttons()
        self._refresh_date_checklist_priority()
        if self.ai_results_box.isVisible() and self._ai_last_predictions:
            self._render_ai_predictions(self._ai_last_predictions)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        st = widget.style()
        if st is not None:
            st.unpolish(widget)
            st.polish(widget)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _render_favorite_spot_buttons(self) -> None:
        self._clear_layout(self.fav_spots_layout)

        favs = self.ebird_svc.list_favorites()[:8]
        for idx, fav in enumerate(favs):
            short = fav.name if len(fav.name) <= 9 else fav.name[:8] + "…"
            btn = QPushButton(f"★ {short}")
            btn.setObjectName("CompactActionBtn")
            admin_tip = f"\n省市: {fav.admin_label}" if fav.admin_label else ""
            ebird_tip = f"\neBird: {fav.ebird_loc_id} ({fav.ebird_loc_name})" if fav.ebird_loc_id else ""
            btn.setToolTip(f"一键设为常用观鸟点：{fav.name}{admin_tip}{ebird_tip}")
            btn.clicked.connect(
                lambda _c=False, f=fav: self.apply_external_location(
                    f.name, f.ebird_loc_id or "", f.lat, f.lng, f.province, f.city
                )
            )
            self.fav_spots_layout.addWidget(btn, idx // 2, idx % 2)

    def _on_location_text_edited(self, text: str) -> None:
        kw = text.strip()
        items: list[str] = []
        seen: set[str] = set()

        # 1. Favorite locations first
        kw_low = kw.lower()
        for fav in self.ebird_svc.list_favorites():
            if not kw or kw_low in fav.name.lower() or kw_low in (fav.ebird_loc_name or "").lower() or kw_low in (fav.ebird_loc_id or "").lower():
                tag = f" [{fav.ebird_loc_id}]" if fav.ebird_loc_id else ""
                label = f"⭐ {fav.name}{tag}"
                items.append(label)
                seen.add(fav.name)

        # 2. Cached eBird Hotspots (supports Chinese, English, Pinyin initials, L-code)
        if kw:
            for hs in self.ebird_svc.search_cached_hotspots(kw, limit=15):
                short = suggest_short_spot_name(hs.loc_name, hs.subnational1_code)
                sp_info = f" · {hs.num_species}种" if hs.num_species else ""
                items.append(f"🧭 {short} [{hs.loc_id}{sp_info}]")

        # 3. Historical location names in DB
        for hist in self.catalog.db.list_distinct_location_names():
            if hist not in seen and (not kw or kw_low in hist.lower()):
                items.append(f"📍 {hist}")
                if len(items) >= 22:
                    break

        self._loc_completer_model.setStringList(items[:22])
        if items:
            self._loc_completer.complete()

    def _set_location_text(self, text: str) -> None:
        self.edit_location.setText(text)
        self.edit_location.setCursorPosition(0)

    def _on_location_completer_activated(self, text: str) -> None:
        def _apply_picked_loc() -> None:
            self._set_location_text(text)
            self._apply_location(prefer_location_admin=True)

        QTimer.singleShot(0, _apply_picked_loc)

    def _request_open_checklist_manager(self) -> None:
        loc_hint = self.edit_location.text().strip()
        self.open_checklist_manager_requested.emit(self._active_date_str, loc_hint)

    def _apply_checklist_location_to_photos(self) -> None:
        for cl in self._active_date_checklists:
            if cl.location_name:
                self.apply_external_location(
                    cl.location_name,
                    cl.ebird_loc_id or "",
                    cl.lat,
                    cl.lng,
                    cl.province,
                    cl.city,
                )
                return

    def _refresh_date_checklist_priority(self) -> None:
        self._clear_layout(self.cl_report_buttons_layout)

        if not self._selected_photos or not self._active_date_str:
            self._active_date_checklists = []
            self._active_date_items = []
            self.lbl_cl_banner.setText("观鸟报告")
            self.lbl_cl_banner.setObjectName("MutedHintLabel")
            self._repolish(self.lbl_cl_banner)
            self.btn_open_cl_mgr.setText("＋ 添加报告")
            self.cl_report_area.setVisible(False)
            if self.ai_results_box.isVisible() and self._ai_last_predictions:
                self._render_ai_predictions(self._ai_last_predictions)
            return

        loc_pref = self.edit_location.text().strip()
        cls_list, items = self.catalog.db.get_checklist_species_for_date(
            self._active_date_str, preferred_location=loc_pref
        )
        self._active_date_checklists = cls_list
        self._active_date_items = items

        # Rule 1: If no birding report exists on this photo's date, do NOT display any report!
        if not cls_list:
            self.lbl_cl_banner.setText("当日观鸟报告：暂无")
            self.lbl_cl_banner.setObjectName("MutedHintLabel")
            self._repolish(self.lbl_cl_banner)
            self.btn_open_cl_mgr.setText("＋ 添加报告")
            self.cl_report_area.setVisible(False)
            if self.ai_results_box.isVisible() and self._ai_last_predictions:
                self._render_ai_predictions(self._ai_last_predictions)
            return

        # Rule 2: List 1 compact button per report on this date (date · location · total species count)
        self.lbl_cl_banner.setText(
            "当日观鸟报告" if len(cls_list) == 1 else f"当日观鸟报告（{len(cls_list)} 份）"
        )
        self.lbl_cl_banner.setObjectName("AccentPrimaryLabel")
        self._repolish(self.lbl_cl_banner)
        self.btn_open_cl_mgr.setText("＋ 添加")

        for cl in cls_list:
            loc_raw = (cl.location_name or cl.admin_label or "未填地点").strip()
            loc_disp = loc_raw if len(loc_raw) <= 12 else loc_raw[:11] + "…"
            sp_cnt = cl.species_count or len(cl.items)
            btn_label = f"{cl.obs_date}  ·  {loc_disp}  ·  {sp_cnt}种"
            rep_btn = QPushButton(btn_label)
            rep_btn.setObjectName("ReportItemBtn")
            rep_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rep_btn.setToolTip(
                f"点击选择该报告中的鸟种（A–Z 拼音首字母排序 · 支持多选）\n"
                f"观鸟日期：{cl.obs_date}\n"
                f"观鸟地点：{loc_raw}\n"
                f"记录鸟种：共 {sp_cnt} 种"
            )
            rep_btn.clicked.connect(
                lambda _c=False, cid=cl.checklist_id: self._open_report_species_picker(initial_checklist_id=cid)
            )
            self.cl_report_buttons_layout.addWidget(rep_btn)

        self.cl_report_area.setVisible(True)
        if self.ai_results_box.isVisible() and self._ai_last_predictions:
            self._render_ai_predictions(self._ai_last_predictions)

    def _on_species_text_edited(self, text: str) -> None:
        import re

        kw = text.strip()
        if not kw:
            # Even with empty input, offer same-date checklist birds if available
            if self._active_date_items:
                top_only = [
                    f"📋 [当日记录·{it.count_str}只] {it.common_name_cn} ({it.scientific_name})"
                    for it in self._active_date_items[:20]
                ]
                self._species_completer_model.setStringList(top_only)
            else:
                self._species_completer_model.setStringList([])
            return

        formatted: list[str] = []
        seen: set[str] = set()

        # 1. TOP PRIORITY: Match species recorded in the user's personal checklist on this photo's date!
        kw_low = kw.lower()
        alpha_kw = re.sub(r"[\s\-_·']", "", kw_low)
        py_alt = alpha_kw.replace("u:", "v").replace("ü", "v")

        if self._active_date_items:
            scored_cl: list[tuple[int, ChecklistItem, object]] = []
            for it in self._active_date_items:
                taxon = self.catalog.taxonomy.lookup_by_cn(it.common_name_cn) or self.catalog.taxonomy.lookup(it.scientific_name)
                if taxon is not None:
                    tier = self.catalog.taxonomy.score_entry(taxon, kw_low, alpha_kw, py_alt)
                    if tier is not None:
                        scored_cl.append((tier, it, taxon))
                elif kw_low in it.common_name_cn.lower() or kw_low in it.scientific_name.lower():
                    scored_cl.append((1, it, None))

            scored_cl.sort(key=lambda x: (x[0], -x[1].count_num))
            for _tier, it, taxon_obj in scored_cl:
                seen.add(it.common_name_cn)
                cnt_lbl = f"·{it.count_str}" if it.count_str else ""
                if taxon_obj is not None:
                    py_tag = f" [{taxon_obj.pinyin_initials}]" if taxon_obj.pinyin_initials else ""  # type: ignore[attr-defined]
                    fam_tag = f" · {taxon_obj.family_cn}" if taxon_obj.family_cn else ""  # type: ignore[attr-defined]
                    formatted.append(
                        f"📋 [当日记录{cnt_lbl}] {it.common_name_cn}{py_tag}{fam_tag} ({taxon_obj.scientific_name})"  # type: ignore[attr-defined]
                    )
                else:
                    formatted.append(f"📋 [当日记录{cnt_lbl}] {it.common_name_cn}")

        # 2. Global + China checklist fallback
        matches = self.catalog.taxonomy.search(kw, limit=25, prefer_china=True)
        for entry in matches:
            if entry.common_name_cn in seen:
                continue
            seen.add(entry.common_name_cn)
            prefix = "" if entry.in_china else "🌏 "
            py_tag = f" [{entry.pinyin_initials}]" if entry.pinyin_initials else ""
            fam_tag = f" · {entry.family_cn}" if entry.family_cn else ""
            formatted.append(
                f"{prefix}{entry.common_name_cn} {py_tag}{fam_tag} ({entry.scientific_name})"
            )
        self._species_completer_model.setStringList(formatted[:28])
        if formatted:
            self._species_completer.complete()

    def set_selected_photos(self, photos: list[PhotoRecord]) -> None:
        """Populate inspector for ANY selected photos (both catalog and un-imported disk photos)."""
        self._selected_photos = list(photos)
        has_sel = len(self._selected_photos) > 0

        for widget in (
            self.btn_plus_species,
            self.edit_species,
            self.btn_edit_trait_tags,
            self.btn_ai_identify,
            self.btn_ai_crop,
            self.edit_date,
            self.btn_save_date,
            self.btn_map_pick,
            self.combo_loc_prov,
            self.combo_loc_city,
            self.edit_location,
            self.btn_save_loc,
            self.btn_reveal,
        ):
            widget.setEnabled(has_sel)

        # Creating a new album is always allowed; button text adapts to whether photos are selected
        self.edit_new_album.setEnabled(True)
        self.btn_add_alb.setEnabled(True)
        self.btn_add_alb.setText("+ 新建并加入" if has_sel else "+ 新建相册")

        if not has_sel:
            self._current_ebird_loc_id = None
            self._active_date_str = ""
            self._refresh_date_checklist_priority()
            self.lbl_selection.setText("未选中照片\n（在中间网格点击或框选照片即可编辑归类）")
            self.lbl_current_species.setText("当前鸟种：-")
            self.lbl_trait_tags.setText("特征标签：-")
            self._render_current_species_tags()
            self._render_recent_species_buttons()
            self.edit_species.clear()
            self.edit_date.clear()
            self._set_inspector_admin_combos("", "")
            self.edit_location.clear()
            self.lbl_exif_dim.setText("-")
            self.lbl_exif_cam.setText("-")
            self.lbl_exif_lens.setText("-")
            self.lbl_exif_exp.setText("-")
            self.lbl_exif_focal.setText("—")
            self.lbl_exif_ap.setText("—")
            self.lbl_exif_shutter.setText("—")
            self.lbl_exif_iso.setText("—")
            self.lbl_exif_time.setText("-")
            self.lbl_exif_path.setText("-")
            self._rebuild_album_checkboxes([])
            return

        if len(self._selected_photos) == 1:
            p = self._selected_photos[0]
            # For un-indexed disk photos, lazily read lightweight header EXIF (~1ms, skips MakerNotes & pixels)
            if p.photo_id is None and p.exif.taken_at is None and p.exif.camera_model is None:
                fp = Path(p.file_path)
                if fp.exists():
                    p.exif = extract_exif(fp, include_makernotes=False)
                    p.taken_date = p.taken_date or derive_taken_date(p.exif.taken_at, p.file_mtime)
                    if (p.width == 0 or p.height == 0) and not p.is_raw:
                        try:
                            with Image.open(fp) as im:
                                p.width, p.height = im.size
                        except Exception:
                            pass

            status_badge = "" if p.photo_id is not None else " [磁盘预览·编辑即自动入库]"
            self.lbl_selection.setText(f"已选：{p.file_name}{status_badge}")

            if p.has_assigned_species:
                sp_list = [self.catalog.taxonomy.display_name_for(s) for s in p.all_species_cn]
                if len(sp_list) == 1:
                    canon_t = self.catalog.taxonomy.lookup_by_cn(sp_list[0])
                    eff_sci = canon_t.scientific_name if canon_t is not None else p.effective_scientific_name
                    sci_txt = f" ({eff_sci})" if eff_sci else ""
                    self.lbl_current_species.setText(f"当前鸟种：{sp_list[0]}{sci_txt}")
                else:
                    self.lbl_current_species.setText(
                        f"当前鸟种（共 {len(sp_list)} 种共存）：{' / '.join(sp_list)}"
                    )
            else:
                self.lbl_current_species.setText("当前鸟种：未归类")
            self.edit_species.clear()
            self._render_current_species_tags()
            self._render_recent_species_buttons()

            self.edit_date.setText(p.taken_date or "")
            self._set_location_text(p.location_name or "")
            self._active_date_str = (p.taken_date or "")[:10]
            self._refresh_date_checklist_priority()

            eff_prov = p.location_province
            eff_city = p.location_city
            if not eff_prov and (p.exif.gps_lat is not None or p.location_name):
                eff_prov, eff_city = infer_province_city(
                    p.exif.gps_lat, p.exif.gps_lon, text_hint=p.location_name
                )
            self._set_inspector_admin_combos(eff_prov, eff_city)

            # Resolve eBird ID directly from photo or matching favorite location
            ebird_id = p.ebird_loc_id
            if not ebird_id and p.location_name:
                fav = self.catalog.db.get_favorite_location_by_name(p.location_name)
                if fav and fav.ebird_loc_id:
                    ebird_id = fav.ebird_loc_id
            self._current_ebird_loc_id = ebird_id

            size_mb = p.file_size / (1024 * 1024)
            raw_tag = " [RAW]" if p.is_raw else ""
            dim_txt = f"{p.width}×{p.height} · " if (p.width and p.height) else ""
            self.lbl_exif_dim.setText(f"{dim_txt}{size_mb:.1f} MB{raw_tag}")
            cam = " ".join(x for x in (p.exif.camera_make, p.exif.camera_model) if x) or "-"
            self.lbl_exif_cam.setText(cam)
            self.lbl_exif_lens.setText(p.exif.lens_model or "-")
            exp_parts = []
            if p.exif.focal_length_mm:
                f_str = f"{p.exif.focal_length_mm:.0f}mm"
                exp_parts.append(f_str)
                self.lbl_exif_focal.setText(f_str)
            else:
                self.lbl_exif_focal.setText("—")
            if p.exif.aperture:
                a_str = f"f/{p.exif.aperture:g}"
                exp_parts.append(a_str)
                self.lbl_exif_ap.setText(a_str)
            else:
                self.lbl_exif_ap.setText("—")
            if p.exif.shutter_speed:
                s_str = f"{p.exif.shutter_speed}s"
                exp_parts.append(s_str)
                self.lbl_exif_shutter.setText(s_str)
            else:
                self.lbl_exif_shutter.setText("—")
            if p.exif.iso:
                i_str = f"ISO {p.exif.iso}"
                exp_parts.append(i_str)
                self.lbl_exif_iso.setText(i_str)
            else:
                self.lbl_exif_iso.setText("—")
            self.lbl_exif_exp.setText(" · ".join(exp_parts) or "-")
            self.lbl_exif_time.setText(p.exif.taken_at or p.taken_date or "-")
            wrappable_path = p.file_path.replace("\\", "\\\u200b").replace("/", "/\u200b")
            self.lbl_exif_path.setText(wrappable_path)
            self.lbl_exif_path.setToolTip(p.file_path)
        else:
            count = len(self._selected_photos)
            self.lbl_selection.setText(f"批量选中 {count} 张照片（点击下方操作将同步应用到全部选中项）")
            distinct_sp: list[str] = []
            seen_sp: set[str] = set()
            disp_cache: dict[str, str] = {}
            display_name_for = self.catalog.taxonomy.display_name_for
            for p in self._selected_photos:
                for s in p.all_species_cn:
                    disp_s = disp_cache.get(s)
                    if disp_s is None:
                        disp_s = display_name_for(s)
                        disp_cache[s] = disp_s
                    if disp_s not in seen_sp:
                        seen_sp.add(disp_s)
                        distinct_sp.append(disp_s)
            if len(distinct_sp) == 1:
                self.lbl_current_species.setText(f"当前鸟种：{distinct_sp[0]}")
            elif len(distinct_sp) > 1:
                self.lbl_current_species.setText(f"当前鸟种：包含 {len(distinct_sp)} 种鸟类（{' / '.join(distinct_sp[:4])}）")
            else:
                self.lbl_current_species.setText("当前鸟种：均未归类")
            self.edit_species.clear()
            self._render_current_species_tags()
            self._render_recent_species_buttons()

            distinct_dates = {p.taken_date for p in self._selected_photos if p.taken_date}
            only_date = next(iter(distinct_dates)) if len(distinct_dates) == 1 else ""
            self.edit_date.setText(only_date)
            self._active_date_str = (only_date or "")[:10]

            distinct_locs = {p.location_name for p in self._selected_photos if p.location_name}
            self._set_location_text(next(iter(distinct_locs)) if len(distinct_locs) == 1 else "")
            distinct_provs = {p.location_province for p in self._selected_photos if p.location_province}
            distinct_cities = {p.location_city for p in self._selected_photos if p.location_city}
            self._set_inspector_admin_combos(
                next(iter(distinct_provs)) if len(distinct_provs) == 1 else "",
                next(iter(distinct_cities)) if len(distinct_cities) == 1 else "",
            )
            self._current_ebird_loc_id = None
            self._refresh_date_checklist_priority()

            self.lbl_exif_dim.setText(f"共 {count} 个文件")
            self.lbl_exif_cam.setText(f"批量选中 {count} 张照片")
            self.lbl_exif_lens.setText("—")
            self.lbl_exif_exp.setText("-")
            self.lbl_exif_focal.setText("—")
            self.lbl_exif_ap.setText("—")
            self.lbl_exif_shutter.setText("—")
            self.lbl_exif_iso.setText("—")
            self.lbl_exif_time.setText("-")
            self.lbl_exif_path.setText("-")

        existing_ids = [p.photo_id for p in self._selected_photos if p.photo_id is not None]
        self._refresh_trait_tags_summary()
        self._rebuild_album_checkboxes(existing_ids, total_selected=len(self._selected_photos))
        self._refresh_selected_photo_ai_state()

    # ---------------- Dedicated Offline AI Bird ID (Loupe Right Sidebar Only) ----------------

    def _sync_ai_card_visibility(self) -> None:
        show = bool(self._in_loupe_mode and self._ai_model_installed)
        self.card_ai_id.setVisible(show)
        if not show and self.btn_ai_crop.isChecked():
            self.btn_ai_crop.blockSignals(True)
            self.btn_ai_crop.setChecked(False)
            self.btn_ai_crop.setText("框选区域")
            self.btn_ai_crop.blockSignals(False)
            self.ai_crop_mode_toggled.emit(False)

    def set_loupe_mode(self, in_loupe: bool) -> None:
        """Show AI Bird ID section strictly in Loupe (查看界面) when the model pack is installed."""
        self._in_loupe_mode = bool(in_loupe)
        self._sync_ai_card_visibility()
        if self._in_loupe_mode:
            self.sync_cached_ai_results_for_current()

    def set_session_ai_hooks(self, provider, saver=None) -> None:
        """Connect ephemeral session AI result lookup/save hooks so Grid auto-ID displays inside Loupe."""
        self._session_ai_provider = provider
        self._session_ai_saver = saver

    def sync_cached_ai_results_for_current(self) -> None:
        """If the active photo has a cached session AI result (e.g. from Grid auto-ID), display it immediately."""
        cur_path = self._selected_photos[0].file_path if self._selected_photos else ""
        if not cur_path or self._session_ai_provider is None:
            return
        cached = self._session_ai_provider(cur_path)
        if cached is None:
            return
        inf = getattr(cached, "inference", cached)
        if not isinstance(inf, BirdTraceInferenceResult):
            return
        used_bird_box = bool(getattr(cached, "used_bird_box", False))
        scope_lbl = "自动框鸟体" if used_bird_box else ("框选" if inf.used_crop else "整图")
        if inf.predictions:
            self.lbl_ai_status.setText(f"✓ {scope_lbl} · {inf.region_label} · {inf.elapsed_ms:.0f} ms")
            self._render_ai_predictions(inf.predictions)
        else:
            self._clear_ai_results_ui()
            self.lbl_ai_status.setText("未检出有效鸟种候选，可手动点击「识别整图」或「框选区域」")

    def refresh_ai_model_availability(self) -> bool:
        """Re-check whether BirdTrace ONNX model pack is installed and update sidebar visibility."""
        self._ai_model_installed = is_birdtrace_installed(self.catalog.db.db_path.parent)
        self._sync_ai_card_visibility()
        return self._ai_model_installed

    def _clear_ai_results_ui(self, *, clear_cache: bool = True) -> None:
        while self.ai_results_layout.count():
            item = self.ai_results_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.ai_results_box.setVisible(False)
        if clear_cache:
            self._ai_last_predictions = []

    def _refresh_selected_photo_ai_state(self) -> None:
        cur_path = self._selected_photos[0].file_path if self._selected_photos else ""
        if cur_path != self._ai_last_photo_path:
            self._ai_last_photo_path = cur_path
            self._ai_request_id += 1
            self._ai_crop_box_norm = None
            self.btn_ai_clear_crop.setVisible(False)
            self.btn_ai_identify.setText("识别整图")
            self._clear_ai_results_ui()
            if cur_path:
                cached = self._session_ai_provider(cur_path) if self._session_ai_provider is not None else None
                if cached is not None:
                    self.sync_cached_ai_results_for_current()
                else:
                    self.lbl_ai_status.setText("点击「识别整图」，或点「框选区域」在左侧大图框出目标鸟")
            else:
                self.lbl_ai_status.setText("请先选择一张照片")

    def set_ai_crop_mode_checked(self, enabled: bool) -> None:
        self.btn_ai_crop.blockSignals(True)
        self.btn_ai_crop.setChecked(bool(enabled))
        self.btn_ai_crop.setText("✓ 框选中" if enabled else "框选区域")
        self.btn_ai_crop.blockSignals(False)

    def _on_ai_crop_btn_toggled(self, checked: bool) -> None:
        self.btn_ai_crop.setText("✓ 框选中" if checked else "框选区域")
        if checked:
            self.lbl_ai_status.setText("请在左侧大图上按住鼠标左键框选目标小鸟，松手即开始识别…")
        elif self._ai_crop_box_norm is None:
            self.lbl_ai_status.setText("点击「识别整图」，或点「框选区域」在左侧大图框出目标鸟")
        self.ai_crop_mode_toggled.emit(checked)

    def _on_ai_clear_crop_clicked(self) -> None:
        self._ai_crop_box_norm = None
        self.btn_ai_clear_crop.setVisible(False)
        self.btn_ai_identify.setText("识别整图")
        self.lbl_ai_status.setText("已清除框选区域，点击「识别整图」或重新框选")
        self.ai_clear_crop_requested.emit()

    def set_ai_crop_region(
        self,
        box_norm: tuple[float, float, float, float] | None,
        *,
        auto_identify: bool = False,
    ) -> None:
        """Receive normalized crop box `(x1, y1, x2, y2)` drawn on Loupe canvas."""
        self._ai_crop_box_norm = box_norm
        has_box = box_norm is not None
        self.btn_ai_clear_crop.setVisible(has_box)
        self.btn_ai_identify.setText("识别框选区域" if has_box else "识别整图")
        if has_box and box_norm is not None:
            w_pct = int(round((box_norm[2] - box_norm[0]) * 100))
            h_pct = int(round((box_norm[3] - box_norm[1]) * 100))
            self.lbl_ai_status.setText(f"已框选区域（约 {w_pct}% × {h_pct}%），可直接识别或重框")
            if auto_identify and self._in_loupe_mode and self._ai_model_installed:
                self.trigger_ai_identify()

    def set_ai_exposure_boost(
        self,
        params: ExposureBoostParams | None,
        *,
        sync_enabled: bool = True,
    ) -> None:
        """Receive active Loupe preview exposure boost so offline AI bird ID sees lifted dark subjects."""
        self._ai_exposure_boost = params.clamped() if params is not None else None
        self._ai_exposure_sync = bool(sync_enabled)

    def current_ai_region(self) -> str:
        return str(self.combo_ai_region.currentData() or "china")

    def _on_ai_region_changed(self) -> None:
        region = self.current_ai_region()
        self.catalog.db.set_setting("ai_birdtrace_region", region)
        # If results are already displayed for the current photo, refresh immediately with the new regional distribution
        if self.ai_results_box.isVisible() and self._in_loupe_mode and self._ai_model_installed and self._selected_photos:
            self.trigger_ai_identify()

    def trigger_ai_identify(self, *, force_exposure_boost: bool = False) -> None:
        """Run BirdTrace-FastViT-MA36 on the active Loupe photo (whole image or custom crop box)."""
        if not self._ai_model_installed:
            return
        if not self._selected_photos:
            self.lbl_ai_status.setText("请先选择一张照片")
            return
        photo = self._selected_photos[0]
        if not photo.file_path or not os.path.exists(photo.file_path):
            self.lbl_ai_status.setText("原图文件不存在，无法识别")
            return

        self._ai_request_id += 1
        req_id = self._ai_request_id
        self.btn_ai_identify.setEnabled(False)
        if hasattr(self, "_ai_btn_morph"):
            self._ai_btn_morph.set_loading("识别中…")
        mode_lbl = "框选区域" if self._ai_crop_box_norm is not None else "整图"
        region_code = self.current_ai_region()
        active_boost = (
            self._ai_exposure_boost
            if (
                (self._ai_exposure_sync or force_exposure_boost)
                and self._ai_exposure_boost is not None
                and not self._ai_exposure_boost.is_identity
            )
            else None
        )
        self._ai_last_boost_label = active_boost.short_label() if active_boost is not None else ""
        boost_hint = f" · 提亮({self._ai_last_boost_label})" if self._ai_last_boost_label else ""
        self.lbl_ai_status.setText(f"正在离线识别{mode_lbl}{boost_hint}（首次加载约 1 秒）…")

        worker = _BirdTraceInferWorker(
            req_id,
            photo.file_path,
            self.catalog.db.db_path.parent,
            self.catalog.taxonomy,
            crop_box_norm=self._ai_crop_box_norm,
            region=region_code,
            exposure_boost=active_boost,
            parent=self,
        )
        worker.finished_ok.connect(self._on_ai_infer_finished)
        worker.failed.connect(self._on_ai_infer_failed)
        worker.finished.connect(lambda w=worker: self._ai_workers.remove(w) if w in self._ai_workers else None)
        self._ai_worker = worker
        self._ai_workers.append(worker)
        worker.start()

    def stop_background_workers(self) -> None:
        """Drain active BirdTrace inference threads cleanly before window shutdown."""
        self._ai_request_id += 1
        for w in list(self._ai_workers):
            try:
                w.wait(1500)
            except RuntimeError:
                pass
        self._ai_workers.clear()
        self._ai_worker = None

    def _on_ai_infer_finished(self, req_id: int, photo_path: str, result: BirdTraceInferenceResult) -> None:
        if req_id != self._ai_request_id:
            return
        self.btn_ai_identify.setEnabled(True)
        if hasattr(self, "_ai_btn_morph"):
            self._ai_btn_morph.set_success("✓ 识别完成")
        cur_path = self._selected_photos[0].file_path if self._selected_photos else ""
        if cur_path != photo_path:
            return

        scope_lbl = "框选" if result.used_crop else "整图"
        boost_lbl = f" · 提亮({self._ai_last_boost_label})" if self._ai_last_boost_label else ""
        self.lbl_ai_status.setText(f"✓ {scope_lbl}{boost_lbl} · {result.region_label} · {result.elapsed_ms:.0f} ms")
        if self._session_ai_saver is not None:
            self._session_ai_saver(photo_path, result, self._ai_crop_box_norm)
        self._render_ai_predictions(result.predictions)

    def _on_ai_infer_failed(self, req_id: int, _photo_path: str, err: str) -> None:
        if req_id != self._ai_request_id:
            return
        self.btn_ai_identify.setEnabled(True)
        if hasattr(self, "_ai_btn_morph"):
            self._ai_btn_morph.reset()
        self.lbl_ai_status.setText(f"识别失败：{err}")

    def _active_date_record_keys(self) -> tuple[set[str], set[str]]:
        """Collect canonical Chinese names/aliases and normalized scientific names from today's birding checklists."""
        cn_keys: set[str] = set()
        sci_keys: set[str] = set()
        if not self._active_date_items:
            return cn_keys, sci_keys
        tax = self.catalog.taxonomy
        for it in self._active_date_items:
            raw_cn = (it.common_name_cn or "").strip()
            raw_sci = (it.scientific_name or "").strip()
            if raw_cn:
                cn_keys.add(raw_cn)
                for alias in tax.aliases_for_cn(raw_cn):
                    if alias:
                        cn_keys.add(alias)
            if raw_sci:
                sci_keys.add(tax.normalize_scientific(raw_sci))
            taxon = (tax.lookup_by_cn(raw_cn) if raw_cn else None) or (tax.lookup(raw_sci) if raw_sci else None)
            if taxon is not None:
                if taxon.common_name_cn:
                    cn_keys.add(taxon.common_name_cn)
                    for alias in tax.aliases_for_cn(taxon.common_name_cn):
                        if alias:
                            cn_keys.add(alias)
                if taxon.scientific_name:
                    sci_keys.add(tax.normalize_scientific(taxon.scientific_name))
        return cn_keys, sci_keys

    def _is_prediction_in_active_date_records(
        self,
        pred: BirdTracePrediction,
        cn_keys: set[str],
        sci_keys: set[str],
    ) -> bool:
        if not cn_keys and not sci_keys:
            return False
        tax = self.catalog.taxonomy
        cand_cns = [pred.common_name_cn, pred.display_name]
        for cn in cand_cns:
            s = (cn or "").strip()
            if not s:
                continue
            if s in cn_keys:
                return True
            for alias in tax.aliases_for_cn(s):
                if alias in cn_keys:
                    return True
        if pred.scientific_name:
            norm_sci = tax.normalize_scientific(pred.scientific_name)
            if norm_sci in sci_keys:
                return True
            taxon = tax.lookup(pred.scientific_name)
            if taxon is not None:
                if taxon.common_name_cn in cn_keys:
                    return True
                if tax.normalize_scientific(taxon.scientific_name) in sci_keys:
                    return True
        return False

    def _get_ai_sticker_icon(self, pred: BirdTracePrediction, display_cn: str) -> QIcon | None:
        """Return bundled bird sticker QIcon for *pred* if present in the icon library, else None."""
        if self._stickers is None:
            self._stickers = StickerIconProvider()
        tax = self.catalog.taxonomy
        taxon = (tax.lookup_by_cn(display_cn) if display_cn else None) or (
            tax.lookup(pred.scientific_name) if pred.scientific_name else None
        )
        probes: list[tuple[str, str]] = []
        if display_cn or pred.scientific_name:
            probes.append((display_cn, pred.scientific_name))
        if pred.common_name_cn and pred.common_name_cn != display_cn:
            probes.append((pred.common_name_cn, pred.scientific_name))
        if taxon is not None:
            probes.append((taxon.common_name_cn, taxon.scientific_name))
        if display_cn:
            for alias in tax.aliases_for_cn(display_cn):
                if alias != display_cn:
                    probes.append((alias, pred.scientific_name))
        seen: set[tuple[str, str]] = set()
        for cn_probe, sci_probe in probes:
            key = (cn_probe.strip(), sci_probe.strip())
            if key in seen or (not key[0] and not key[1]):
                continue
            seen.add(key)
            icon = self._stickers.get_species_icon(key[0], key[1])
            if icon is not None and not icon.isNull():
                return icon
        return None

    def _render_ai_predictions(self, predictions: list[BirdTracePrediction]) -> None:
        self._clear_ai_results_ui(clear_cache=False)
        self._ai_last_predictions = list(predictions or [])
        visible_preds = [
            pred for pred in self._ai_last_predictions if round(float(pred.confidence) * 100.0, 1) > 0.0
        ]
        if not visible_preds:
            return

        tok = get_active_theme()
        tax = self.catalog.taxonomy
        cn_keys, sci_keys = self._active_date_record_keys()
        card_radius = max(8, tok.radius_card - 2)

        for disp_rank, pred in enumerate(visible_preds, start=1):
            is_checklist_match = self._is_prediction_in_active_date_records(pred, cn_keys, sci_keys)
            display_cn = (
                tax.display_name_for(pred.common_name_cn, pred.scientific_name)
                if (pred.common_name_cn or pred.scientific_name)
                else ""
            )
            display_label = display_cn or pred.display_name
            canon_taxon = (tax.lookup_by_cn(display_cn) if display_cn else None) or (
                tax.lookup(pred.scientific_name) if pred.scientific_name else None
            )
            eff_sci = (canon_taxon.scientific_name if canon_taxon is not None else "") or pred.scientific_name

            border_hex, bg_css, badge_fg = compute_ai_prediction_card_colors(
                pred.confidence,
                is_checklist_match=is_checklist_match,
                tok=tok,
            )

            row_card = QFrame()
            row_card.setObjectName("AiPredictionCard")
            row_card.setProperty("ai_checklist_match", is_checklist_match)
            row_card.setProperty("ai_border_color", border_hex)
            row_card.setProperty("ai_confidence", float(pred.confidence))
            row_card.setStyleSheet(
                f"QFrame#AiPredictionCard {{"
                f" background-color: {bg_css};"
                f" border: 2px solid {border_hex};"
                f" border-radius: {card_radius}px;"
                f"}}"
            )
            row_card.setMinimumWidth(0)
            row_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            rv = QVBoxLayout(row_card)
            rv.setContentsMargins(8, 6, 8, 6)
            rv.setSpacing(4)

            # Top line: rank + optional sticker icon (strictly when in icon library) + species name + badge + percentage
            top_h = QHBoxLayout()
            top_h.setContentsMargins(0, 0, 0, 0)
            top_h.setSpacing(4)

            lbl_rank = QLabel(f"{disp_rank}.")
            lbl_rank.setObjectName("MutedHintLabel")
            lbl_rank.setStyleSheet(
                f"font-size: 11px; font-weight: 700; color: {border_hex if is_checklist_match else tok.text_muted};"
                f" background: transparent; border: none;"
            )
            top_h.addWidget(lbl_rank, 0)

            sticker_icon = self._get_ai_sticker_icon(pred, display_cn)
            if sticker_icon is not None:
                lbl_icon = QLabel()
                lbl_icon.setObjectName("AiSpeciesStickerIcon")
                lbl_icon.setFixedSize(20, 20)
                lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl_icon.setStyleSheet("background: transparent; border: none;")
                lbl_icon.setPixmap(sticker_icon.pixmap(QSize(20, 20)))
                top_h.addWidget(lbl_icon, 0)

            lbl_name = _ElidedLabel(display_label)
            lbl_name.setObjectName("CardSectionTitle")
            tip_lines = [display_label]
            if eff_sci or pred.common_name_en:
                tip_lines.append(eff_sci or pred.common_name_en)
            if pred.order_cn or pred.family_cn:
                tip_lines.append(f"{pred.order_cn} · {pred.family_cn}".strip(" ·"))
            if is_checklist_match:
                tip_lines.append(
                    f"✓ 命中当日观鸟记录（{self._active_date_str}）"
                    if self._active_date_str
                    else "✓ 命中当日观鸟记录"
                )
            lbl_name.setToolTip("\n".join(tip_lines))
            top_h.addWidget(lbl_name, 1)

            if is_checklist_match:
                lbl_cl_hit = QLabel("当日记录")
                lbl_cl_hit.setObjectName("AiChecklistMatchBadge")
                lbl_cl_hit.setStyleSheet(
                    f"font-size: 10px; font-weight: 700; color: {badge_fg};"
                    f" background-color: {border_hex}; border: none; border-radius: 5px; padding: 1px 5px;"
                )
                lbl_cl_hit.setToolTip("该鸟种出现在当日观鸟记录中")
                top_h.addWidget(lbl_cl_hit, 0)
            elif pred.region_badge:
                lbl_reg_tag = QLabel(pred.region_badge)
                if pred.in_selected_region:
                    lbl_reg_tag.setStyleSheet(
                        f"font-size: 10px; font-weight: 600; color: {tok.primary}; "
                        f"background: transparent; border: none; padding: 0px 2px;"
                    )
                elif pred.in_china:
                    lbl_reg_tag.setStyleSheet(
                        f"font-size: 10px; color: {tok.text_secondary}; background: transparent; border: none; padding: 0px 2px;"
                    )
                else:
                    lbl_reg_tag.setStyleSheet(
                        f"font-size: 10px; color: {tok.text_muted}; background: transparent; border: none; padding: 0px 2px;"
                    )
                top_h.addWidget(lbl_reg_tag, 0)

            lbl_conf = QLabel(f"{pred.confidence * 100.0:.1f}%")
            lbl_conf.setObjectName("ExifMetricChip")
            lbl_conf.setStyleSheet("padding: 1px 6px; font-size: 10px; border-radius: 6px;")
            top_h.addWidget(lbl_conf, 0)
            rv.addLayout(top_h)

            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(max(8, min(1000, int(round(pred.confidence * 1000)))))
            bar.setTextVisible(False)
            bar.setFixedHeight(3)
            bar.setStyleSheet(
                f"QProgressBar {{ border: none; border-radius: 1px; background-color: {tok.border_subtle}; }}"
                f"QProgressBar::chunk {{ border-radius: 1px; background-color: {border_hex}; }}"
            )
            rv.addWidget(bar)

            # Bottom line: subtle region/Latin subtitle (elides cleanly) + compact Set / Append buttons
            bot_h = QHBoxLayout()
            bot_h.setContentsMargins(0, 0, 0, 0)
            bot_h.setSpacing(5)
            sub_base = eff_sci or pred.common_name_en or pred.family_cn
            sub_txt = f"{pred.region_badge} · {sub_base}" if (is_checklist_match and pred.region_badge and sub_base) else sub_base
            lbl_sub = _ElidedLabel(sub_txt)
            lbl_sub.setObjectName("MutedHintLabel")
            lbl_sub.setToolTip(sub_txt)
            bot_h.addWidget(lbl_sub, 1)

            target_name = display_cn or pred.common_name_cn or pred.raw_species_name
            btn_set = QPushButton("设为")
            btn_set.setObjectName("CompactActionBtn")
            btn_set.setStyleSheet("padding: 2px 8px; border-radius: 8px; min-height: 18px;")
            btn_set.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_set.setToolTip(f"将当前照片归类为「{target_name}」")
            btn_set.clicked.connect(lambda _c=False, sp=target_name: self._apply_quick_species(sp))
            bot_h.addWidget(btn_set, 0)

            btn_add = QPushButton("+追加")
            btn_add.setObjectName("CompactActionBtn")
            btn_add.setStyleSheet("padding: 2px 7px; border-radius: 8px; min-height: 18px;")
            btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_add.setToolTip(f"同框多鸟时追加「{target_name}」（不覆盖已有鸟种）")
            btn_add.clicked.connect(lambda _c=False, sp=target_name: self._append_species_list([sp]))
            bot_h.addWidget(btn_add, 0)

            rv.addLayout(bot_h)
            self.ai_results_layout.addWidget(row_card)

        self.ai_results_box.setVisible(True)
        self.ai_results_box.updateGeometry()
        self.card_ai_id.updateGeometry()
        w = self.widget()
        if w is not None:
            w.updateGeometry()
            if w.layout() is not None:
                w.layout().activate()
            # Never call w.adjustSize() here: it widens the QScrollArea child to unconstrained sizeHint()
            # and clips the right edge of the sidebar. Keep width strictly pinned to viewport width.
            vp_w = self.viewport().width()
            if vp_w > 0:
                target_h = w.heightForWidth(vp_w) if w.hasHeightForWidth() else w.sizeHint().height()
                w.resize(vp_w, max(self.viewport().height(), target_h))
        QTimer.singleShot(0, lambda: self.ensureWidgetVisible(self.ai_results_box, 0, 20))

    def _refresh_trait_tags_summary(self) -> None:
        if not self._selected_photos:
            self.lbl_trait_tags.setText("特征标签：-")
            return
        if len(self._selected_photos) == 1:
            tlist = list(self._selected_photos[0].tags)
            if tlist:
                self.lbl_trait_tags.setText("特征标签：" + " · ".join(tlist))
            else:
                self.lbl_trait_tags.setText("特征标签：未设置")
            return
        all_sets = [set(p.tags) for p in self._selected_photos]
        common = sorted(set.intersection(*all_sets)) if all_sets else []
        union = sorted(set.union(*all_sets)) if all_sets else []
        if common:
            extra = f"（另含 {len(union) - len(common)} 项部分标签）" if len(union) > len(common) else ""
            self.lbl_trait_tags.setText(f"共同标签：{' · '.join(common)}{extra}")
        elif union:
            self.lbl_trait_tags.setText(f"特征标签：部分已标（共 {len(union)} 项）")
        else:
            self.lbl_trait_tags.setText("特征标签：未设置")

    # ---------------- Internal Actions (Auto-Indexes Un-Imported Photos!) ----------------

    def _ensure_selected_ids(self) -> list[int]:
        if not self._selected_photos:
            return []
        return self.catalog.ensure_indexed(self._selected_photos)

    def consume_last_modified_meta(self) -> tuple[list[int], str]:
        """Return and clear the `(photo_ids, edit_kind)` from the most recent batch mutation."""
        ids = self._last_modified_ids
        kind = self._last_modified_kind
        self._last_modified_ids = []
        self._last_modified_kind = ""
        return ids, kind

    def _emit_photos_modified(self, msg: str, photo_ids: list[int], kind: str) -> None:
        self._last_modified_ids = list(photo_ids)
        self._last_modified_kind = kind
        self._show_feedback(msg)
        self.photos_modified.emit(msg)

    def _find_same_date_checklist_for_species(self, species_cn_list: list[str]) -> BirdingChecklist | None:
        """Find a same-date checklist containing any of `species_cn_list` that has location info."""
        if not self._active_date_checklists or not self._active_date_items or not species_cn_list:
            return None
        same_date_names = {it.common_name_cn for it in self._active_date_items}
        matched_names = set(species_cn_list) & same_date_names
        if not matched_names:
            return None

        if len(self._active_date_checklists) == 1:
            only = self._active_date_checklists[0]
            if only.location_name or only.province or only.city:
                return only
            return None

        for cl in self._active_date_checklists:
            if not (cl.location_name or cl.province or cl.city):
                continue
            full = self.catalog.db.get_checklist(cl.checklist_id)
            if full and ({it.common_name_cn for it in full.items} & matched_names):
                return full
        for cl in self._active_date_checklists:
            if cl.location_name or cl.province or cl.city:
                return cl
        return None

    def _auto_complete_location_from_checklist(
        self,
        ids: list[int],
        checklist: BirdingChecklist | None,
        *,
        explicit_from_report: bool = False,
    ) -> str:
        """Auto-fill report birding location onto photos when assigning report species.

        When `explicit_from_report=True` (selected directly from report popup or `📋` dropdown item),
        applies the report's location to all selected `ids`. When `False` (typed species matching a
        same-date report), completes location for selected photos that do not yet have a custom location.
        """
        if checklist is None or not ids:
            return ""
        loc_str = (checklist.location_name or checklist.admin_label or "").strip()
        if not loc_str and not checklist.province and not checklist.city:
            return ""

        if explicit_from_report:
            target_ids = ids
        else:
            unlocated = [
                p.photo_id
                for p in self._selected_photos
                if p.photo_id is not None and not (p.location_name or "").strip()
            ]
            # If ensure_indexed just assigned IDs to previously unindexed disk photos, batch-check DB in ONE query
            if not unlocated:
                fetched = self.catalog.db.get_photos_by_ids(ids, include_detections=False)
                for pid in ids:
                    rec = fetched.get(pid)
                    if rec is not None and not (rec.location_name or "").strip():
                        unlocated.append(pid)
            target_ids = unlocated

        if not target_ids:
            return ""

        resolved_name, _lid = self.ebird_svc.apply_location_to_photos(
            target_ids,
            loc_str,
            explicit_ebird_loc_id=checklist.ebird_loc_id or None,
            province=checklist.province,
            city=checklist.city,
            fallback_lat=checklist.lat,
            fallback_lon=checklist.lng,
            override_gps=False,
        )
        if resolved_name:
            self._set_location_text(resolved_name)
        if checklist.province or checklist.city:
            self._set_inspector_admin_combos(checklist.province, checklist.city)
        self.refresh_completers()
        return resolved_name or loc_str

    def _on_species_completer_activated(self, text: str) -> None:
        from_report_item = text.strip().startswith("📋")

        def _apply_picked() -> None:
            resolved = self.catalog.resolve_taxon(text)
            self.edit_species.setText(resolved.common_name_cn)
            self._apply_species(explicit_from_report=from_report_item)

        QTimer.singleShot(0, _apply_picked)

    def _resolve_typed_species_input(self, text: str) -> str:
        """Resolve typed text, giving top priority to same-date checklist birds for Pinyin/shorthand."""
        import re

        resolved_input = text.strip()
        if (
            self._active_date_items
            and not resolved_input.startswith("📋")
            and self.catalog.taxonomy.lookup_by_cn(resolved_input) is None
            and self.catalog.taxonomy.lookup(resolved_input) is None
        ):
            kw_low = resolved_input.lower()
            alpha_kw = re.sub(r"[\s\-_·']", "", kw_low)
            py_alt = alpha_kw.replace("u:", "v").replace("ü", "v")
            best_cl_match: tuple[int, int, str] | None = None
            for it in self._active_date_items:
                taxon = self.catalog.taxonomy.lookup_by_cn(it.common_name_cn) or self.catalog.taxonomy.lookup(
                    it.scientific_name
                )
                if taxon is not None:
                    tier = self.catalog.taxonomy.score_entry(taxon, kw_low, alpha_kw, py_alt)
                    if tier is not None:
                        cand = (tier, -it.count_num, taxon.common_name_cn)
                        if best_cl_match is None or cand < best_cl_match:
                            best_cl_match = cand
            if best_cl_match is not None:
                resolved_input = best_cl_match[2]
        return resolved_input

    def _apply_species(self, *, explicit_from_report: bool = False) -> None:
        text = self.edit_species.text().strip()
        if not text:
            from bird_gallery.gui.motion_preview_18 import trigger_gentle_shake

            trigger_gentle_shake(self.edit_species)
            self._show_feedback("请输入鸟种名称后再点击归入")
            return
        ids = self._ensure_selected_ids()
        if not ids:
            return

        if text.startswith("📋"):
            explicit_from_report = True
        resolved_input = self._resolve_typed_species_input(text)
        preview_taxon = self.catalog.resolve_taxon(resolved_input)
        was_lit = self._is_species_already_lit(preview_taxon.common_name_cn)

        with self.undo_manager.record(ids, f"归入鸟种「{preview_taxon.common_name_cn}」"):
            entry = self.catalog.assign_species(ids, resolved_input)
            matched_cl = self._find_same_date_checklist_for_species([entry.common_name_cn])
            filled_loc = self._auto_complete_location_from_checklist(
                ids, matched_cl, explicit_from_report=explicit_from_report
            )

        self.edit_species.clear()
        self._push_recent_species(entry.common_name_cn)
        loc_suffix = f"，并自动补全观鸟点「{filled_loc}」" if filled_loc else ""
        msg = f"✓ 已归入鸟种「{entry.common_name_cn}」（{len(ids)} 张）{loc_suffix}"
        self._emit_photos_modified(msg, ids, "species_and_location" if filled_loc else "species")
        if not was_lit:
            disp_cn = self.catalog.taxonomy.display_name_for(entry.common_name_cn)
            self.lifer_unlocked.emit(disp_cn, entry.scientific_name)

    def _is_species_already_lit(self, common_name_cn: str) -> bool:
        from bird_gallery.models import FilterQuery

        aliases = self.catalog.taxonomy.aliases_for_cn(common_name_cn)
        return bool(
            self.catalog.db.query_photos(
                FilterQuery(exact_species_cn=common_name_cn, exact_species_aliases=aliases)
            )
        )

    def _apply_quick_species(self, species_cn: str) -> None:
        self.edit_species.setText(species_cn)
        self._apply_species()

    def _append_species_list(
        self,
        species_inputs: list[str],
        *,
        source_checklist: BirdingChecklist | None = None,
        explicit_from_report: bool = False,
    ) -> None:
        cleaned = [s.strip() for s in species_inputs if s and s.strip()]
        if not cleaned:
            return
        ids = self._ensure_selected_ids()
        if not ids:
            return
        preview_names = [self.catalog.resolve_taxon(s).common_name_cn for s in cleaned]
        unlit_before = {cn for cn in preview_names if not self._is_species_already_lit(cn)}
        desc_names = " / ".join(preview_names[:3]) + (" 等" if len(preview_names) > 3 else "")

        filled_loc = ""
        with self.undo_manager.record(ids, f"添加共存鸟种「{desc_names}」"):
            entries = self.catalog.add_species(ids, cleaned)
            if entries:
                cn_list = [e.common_name_cn for e in entries]
                cl_to_use = source_checklist or self._find_same_date_checklist_for_species(cn_list)
                filled_loc = self._auto_complete_location_from_checklist(
                    ids, cl_to_use, explicit_from_report=explicit_from_report
                )

        self.edit_species.clear()
        if entries:
            self._push_recent_species(entries[-1].common_name_cn)
            names_str = " / ".join(e.common_name_cn for e in entries)
            loc_suffix = f"，并自动补全观鸟点「{filled_loc}」" if filled_loc else ""
            msg = f"✓ 已添加共存鸟种「{names_str}」（{len(ids)} 张）{loc_suffix}"
            self._emit_photos_modified(msg, ids, "species_and_location" if filled_loc else "species")
            newly_lit = [e for e in entries if e.common_name_cn in unlit_before]
            if newly_lit:
                e0 = newly_lit[0]
                self.lifer_unlocked.emit(
                    self.catalog.taxonomy.display_name_for(e0.common_name_cn),
                    e0.scientific_name,
                )

    def _set_exact_species_list(
        self,
        species_inputs: list[str],
        *,
        source_checklist: BirdingChecklist | None = None,
        explicit_from_report: bool = False,
    ) -> None:
        ids = self._ensure_selected_ids()
        if not ids:
            return
        preview_names = [self.catalog.resolve_taxon(s).common_name_cn for s in species_inputs if s.strip()]
        unlit_before = {cn for cn in preview_names if not self._is_species_already_lit(cn)}
        if preview_names:
            desc_lbl = " / ".join(preview_names[:3]) + (" 等" if len(preview_names) > 3 else "")
            desc = f"设置鸟种「{desc_lbl}」"
        else:
            desc = "清空鸟种标签"

        filled_loc = ""
        with self.undo_manager.record(ids, desc):
            entries = self.catalog.set_species_list(ids, species_inputs)
            if entries:
                cn_list = [e.common_name_cn for e in entries]
                cl_to_use = source_checklist or self._find_same_date_checklist_for_species(cn_list)
                filled_loc = self._auto_complete_location_from_checklist(
                    ids, cl_to_use, explicit_from_report=explicit_from_report
                )

        self.edit_species.clear()
        if entries:
            self._push_recent_species(entries[-1].common_name_cn)
            names_str = " / ".join(e.common_name_cn for e in entries)
            loc_suffix = f"，并自动补全观鸟点「{filled_loc}」" if filled_loc else ""
            msg = f"✓ 已设为鸟种「{names_str}」（{len(ids)} 张）{loc_suffix}"
        else:
            msg = f"✓ 已清除鸟种标签（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "species_and_location" if filled_loc else "species")
        if entries:
            newly_lit = [e for e in entries if e.common_name_cn in unlit_before]
            if newly_lit:
                e0 = newly_lit[0]
                self.lifer_unlocked.emit(
                    self.catalog.taxonomy.display_name_for(e0.common_name_cn),
                    e0.scientific_name,
                )

    def _remove_single_species(self, species_cn: str) -> None:
        ids = self._ensure_selected_ids()
        if not ids:
            return
        with self.undo_manager.record(ids, f"移除鸟种「{species_cn}」"):
            self.catalog.remove_species(ids, species_cn)
        msg = f"✓ 已移除照片中的鸟种「{species_cn}」（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "species")

    def _on_plus_add_species(self) -> None:
        if not self._selected_photos:
            self._show_feedback("请先在中间网格选中照片后再添加鸟种")
            return
        typed = self.edit_species.text().strip()
        if typed:
            resolved_input = self._resolve_typed_species_input(typed)
            self._append_species_list([resolved_input])
            return

        existing_sp: list[str] = []
        if len(self._selected_photos) == 1:
            existing_sp = list(self._selected_photos[0].all_species_cn)
        else:
            for p in self._selected_photos:
                for s in p.all_species_cn:
                    if s not in existing_sp:
                        existing_sp.append(s)

        dlg = QuickAddSpeciesDialog(
            self.window(),
            self.catalog,
            same_date_items=self._active_date_items,
            already_on_photo=existing_sp,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._append_species_list(dlg.species_to_add())

    def _open_report_species_picker(self, initial_checklist_id: int | None = None) -> None:
        if not self._selected_photos:
            self._show_feedback("请先在中间网格选中需要归类的照片")
            return
        # Show checklists on this photo's date first (plus any others in combo if needed)
        same_date_cls = list(self._active_date_checklists)
        all_cls = same_date_cls if same_date_cls else self.catalog.db.list_checklists(limit=200)
        if not all_cls:
            self._request_open_checklist_manager()
            return

        if len(self._selected_photos) == 1:
            existing_sp = list(self._selected_photos[0].all_species_cn)
        else:
            common_set = set(self._selected_photos[0].all_species_cn)
            for p in self._selected_photos[1:]:
                common_set &= set(p.all_species_cn)
            existing_sp = [s for s in self._selected_photos[0].all_species_cn if s in common_set]

        dlg = ChecklistSpeciesPickerDialog(
            self.window(),
            self.catalog,
            all_cls,
            preferred_date=self._active_date_str,
            initial_checklist_id=initial_checklist_id,
            existing_photo_species=existing_sp,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            picked = dlg.selected_species()
            rep_cl = dlg.matched_checklist()
            if dlg.result_mode() == "add":
                self._append_species_list(picked, source_checklist=rep_cl, explicit_from_report=True)
            else:
                self._set_exact_species_list(picked, source_checklist=rep_cl, explicit_from_report=True)

    def _render_current_species_tags(self) -> None:
        self._clear_layout(self.current_species_tags_layout)

        if not self._selected_photos:
            self.current_species_tags_box.setVisible(False)
            return

        tag_counts: dict[str, int] = {}
        ordered_tags: list[str] = []
        for p in self._selected_photos:
            for sp in p.all_species_cn:
                if sp not in tag_counts:
                    tag_counts[sp] = 0
                    ordered_tags.append(sp)
                tag_counts[sp] += 1

        if not ordered_tags:
            self.current_species_tags_box.setVisible(False)
            return

        total_sel = len(self._selected_photos)
        for idx, sp in enumerate(ordered_tags):
            disp_sp = self.catalog.taxonomy.display_name_for(sp)
            cnt_suffix = f" ({tag_counts[sp]}/{total_sel})" if total_sel > 1 else ""
            pill = QPushButton(f"● {disp_sp}{cnt_suffix}  ×")
            pill.setObjectName("SpeciesTagPill")
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.setToolTip(f"点击从选中照片中移除鸟种「{disp_sp}」")
            pill.clicked.connect(lambda _c=False, name=sp: self._remove_single_species(name))
            self.current_species_tags_layout.addWidget(pill, idx // 2, idx % 2)

        self.current_species_tags_box.setVisible(True)

    def _clear_species(self) -> None:
        ids = self._ensure_selected_ids()
        if not ids:
            return
        with self.undo_manager.record(ids, "清空鸟种标签"):
            self.catalog.clear_species(ids)
        self.edit_species.clear()
        msg = f"✓ 已清除鸟种标签（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "species")

    def _push_recent_species(self, species_cn: str) -> None:
        if not species_cn:
            return
        # Strictly keep ONLY the 1 most recently selected bird species!
        self._recent_species = [species_cn]
        self._render_recent_species_buttons()

    def _render_recent_species_buttons(self) -> None:
        self._clear_layout(self.recent_species_layout)

        if not self._recent_species:
            self.recent_species_box.setVisible(False)
            return

        sp = self.catalog.taxonomy.display_name_for(self._recent_species[0])
        has_sel = len(self._selected_photos) > 0

        lbl = QLabel("最近:")
        lbl.setObjectName("MutedHintLabel")
        self.recent_species_layout.addWidget(lbl)

        btn_set = QPushButton(f"● {sp}")
        btn_set.setObjectName("CompactActionBtn")
        btn_set.setEnabled(has_sel)
        btn_set.setToolTip(f"一键将选中照片设为最近选择的鸟种「{sp}」")
        btn_set.clicked.connect(lambda _c=False, name=sp: self._apply_quick_species(name))
        self.recent_species_layout.addWidget(btn_set, 1)

        self.recent_species_box.setVisible(True)

    def _apply_date(self) -> None:
        ids = self._ensure_selected_ids()
        if not ids:
            return
        new_date = self.edit_date.text().strip()
        with self.undo_manager.record(ids, f"修改拍摄日期 ({new_date or '恢复默认'})"):
            self.catalog.db.batch_update_attributes(ids, manual_date=new_date)
        self._active_date_str = new_date[:10]
        self._refresh_date_checklist_priority()
        msg = f"✓ 已保存拍摄日期：{new_date or '恢复默认'}（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "attr")

    def _on_admin_combos_edited_by_user(self, *_args) -> None:
        if not self._syncing_loc_admin:
            self._admin_combos_edited_by_user = True

    def _set_inspector_admin_combos(self, province: str, city: str) -> None:
        self._syncing_loc_admin = True
        try:
            self._region_linker.set_region(province, city, emit=False)
        finally:
            self._syncing_loc_admin = False
            self._admin_combos_edited_by_user = False

    def _open_map_picker_for_selection(self) -> None:
        if not self._selected_photos:
            return
        init_lat: float | None = None
        init_lng: float | None = None
        for p in self._selected_photos:
            if p.exif.gps_lat is not None and p.exif.gps_lon is not None:
                init_lat, init_lng = p.exif.gps_lat, p.exif.gps_lon
                break

        cur_loc = self.edit_location.text().strip()
        if init_lat is None and cur_loc:
            fav = self.catalog.db.get_favorite_location_by_name(cur_loc)
            if fav and fav.lat is not None and fav.lng is not None:
                init_lat, init_lng = fav.lat, fav.lng

        dlg = MapPickerDialog(
            self.window(),
            self.ebird_svc,
            initial_lat=init_lat,
            initial_lng=init_lng,
            initial_province=self.combo_loc_prov.currentText().strip(),
            initial_city=self.combo_loc_city.currentText().strip(),
            initial_spot_name=cur_loc,
            initial_ebird_id=self._current_ebird_loc_id or "",
            photo_count=len(self._selected_photos),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.picked_result()
            if res is not None:
                self.apply_external_location(
                    res.spot_name,
                    res.ebird_loc_id or "",
                    res.lat,
                    res.lng,
                    res.province,
                    res.city,
                    override_gps=True,
                )
                if res.save_as_favorite:
                    self.albums_modified.emit()

    def _apply_location(self, _checked: bool = False, *, prefer_location_admin: bool = False) -> None:
        ids = self._ensure_selected_ids()
        if not ids:
            return
        raw_loc = self.edit_location.text().strip()
        prov = self.combo_loc_prov.currentText().strip()
        city = self.combo_loc_city.currentText().strip()
        use_spot_admin = prefer_location_admin or (not self._admin_combos_edited_by_user)
        with self.undo_manager.record(ids, f"修改观鸟点「{raw_loc or '清空'}」"):
            resolved_name, resolved_lid = self.ebird_svc.apply_location_to_photos(
                ids,
                raw_loc,
                province=prov,
                city=city,
                prefer_location_admin=use_spot_admin,
            )
        self._set_location_text(resolved_name)
        eff_prov, eff_city = self.ebird_svc.last_applied_admin
        self._set_inspector_admin_combos(eff_prov, eff_city)
        self.refresh_completers()
        ebird_note = f" (关联 eBird {resolved_lid})" if resolved_lid else ""
        msg = f"✓ 已保存观鸟点：{resolved_name or '已清空'}{ebird_note}（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "location")

    def apply_external_location(
        self,
        name: str,
        ebird_loc_id: str = "",
        lat: float | None = None,
        lng: float | None = None,
        province: str = "",
        city: str = "",
        *,
        override_gps: bool = False,
    ) -> None:
        """Apply a Favorite Location, eBird Hotspot, or Map-Adjusted Point to selected photos."""
        ids = self._ensure_selected_ids()
        if not ids:
            self._show_feedback("请先选中需要设置观鸟点的照片")
            return
        with self.undo_manager.record(ids, f"设置观鸟点「{name or '清空'}」"):
            resolved_name, resolved_lid = self.ebird_svc.apply_location_to_photos(
                ids,
                name,
                explicit_ebird_loc_id=ebird_loc_id or None,
                province=province,
                city=city,
                fallback_lat=lat,
                fallback_lon=lng,
                override_gps=override_gps,
                prefer_location_admin=not (province or city),
            )
        self._set_location_text(resolved_name)
        eff_prov, eff_city = self.ebird_svc.last_applied_admin
        self._set_inspector_admin_combos(eff_prov or province, eff_city or city)
        self.refresh_completers()
        ebird_note = f" (eBird {resolved_lid})" if resolved_lid else ""
        gps_note = f" · 坐标 {lat:.4f},{lng:.4f}" if (override_gps and lat is not None and lng is not None) else ""
        msg = f"✓ 已设为观鸟点「{resolved_name}」{ebird_note}{gps_note}（{len(ids)} 张）"
        self._emit_photos_modified(msg, ids, "location")

    def _open_current_ebird_url(self) -> None:
        if self._current_ebird_loc_id:
            QDesktopServices.openUrl(QUrl(f"https://ebird.org/hotspot/{self._current_ebird_loc_id}"))

    def _rebuild_album_checkboxes(self, existing_photo_ids: list[int], total_selected: int = 0) -> None:
        self._updating_checks = True
        self._clear_layout(self.album_checks_layout)

        albums = self.catalog.list_albums()
        counts = (
            self.catalog.db.get_album_membership_counts(existing_photo_ids)
            if existing_photo_ids
            else {}
        )

        if not albums:
            lbl = QLabel("（暂无自定义相册，在下方输入名称即可新建）")
            lbl.setObjectName("MutedHintLabel")
            lbl.setWordWrap(True)
            lbl.setMinimumWidth(0)
            self.album_checks_layout.addWidget(lbl)
        else:
            for alb in albums:
                cb = QCheckBox(f"{alb.name} ({alb.photo_count})")
                cb.setEnabled(total_selected > 0)
                in_cnt = counts.get(alb.album_id, 0)
                if total_selected > 0 and in_cnt == total_selected:
                    cb.setCheckState(Qt.CheckState.Checked)
                elif in_cnt > 0:
                    cb.setTristate(True)
                    cb.setCheckState(Qt.CheckState.PartiallyChecked)
                else:
                    cb.setCheckState(Qt.CheckState.Unchecked)

                cb.clicked.connect(
                    lambda checked, aid=alb.album_id, aname=alb.name, box=cb: self._on_album_check_clicked(
                        aid, aname, checked, box
                    )
                )
                self.album_checks_layout.addWidget(cb)

        self._updating_checks = False

    def _on_album_check_clicked(self, album_id: int, album_name: str, checked: bool, box: QCheckBox) -> None:
        if self._updating_checks:
            return
        box.setTristate(False)
        ids = self._ensure_selected_ids()
        if not ids:
            return
        if checked:
            with self.undo_manager.record(ids, f"加入相册「{album_name}」"):
                self.catalog.db.add_photos_to_album(album_id, ids)
            msg = f"✓ 已加入相册「{album_name}」（{len(ids)} 张）"
        else:
            with self.undo_manager.record(ids, f"移出相册「{album_name}」"):
                self.catalog.db.remove_photos_from_album(album_id, ids)
            msg = f"✓ 已从相册「{album_name}」移出（{len(ids)} 张）"
        self._show_feedback(msg)
        self.albums_modified.emit()
        self.photos_modified.emit(msg)

    def _create_and_assign_album(self) -> None:
        name = self.edit_new_album.text().strip()
        if not name:
            return
        existed_before = any(a.name == name for a in self.catalog.list_albums())
        ids = self._ensure_selected_ids()
        before_snap = self.catalog.db.capture_photos_snapshot(ids) if ids else {}

        alb = self.catalog.db.create_album(name)
        self.edit_new_album.clear()
        if ids:
            self.catalog.db.add_photos_to_album(alb.album_id, ids)
            msg = f"✓ 已新建相册「{alb.name}」并加入 {len(ids)} 张照片"
        else:
            msg = f"✓ 已新建自定义相册「{alb.name}」"

        if not existed_before:
            self.undo_manager.push_album_creation(
                created_album_id=alb.album_id,
                photo_ids=ids,
                before_snapshot=before_snap,
                description=f"新建相册「{alb.name}」",
            )
        elif ids:
            after_snap = self.catalog.db.capture_photos_snapshot(ids)
            if after_snap != before_snap:
                from bird_gallery.undo import UndoEntry

                self.undo_manager._stack.append(
                    UndoEntry(description=f"加入相册「{alb.name}」", photo_ids=ids, before_snapshot=before_snap)
                )
                self.undo_manager._notify()

        self._show_feedback(msg)
        self.albums_modified.emit()
        self.photos_modified.emit(msg)

    def _reveal_in_explorer(self) -> None:
        if not self._selected_photos:
            return
        path = Path(self._selected_photos[0].file_path)
        if not path.exists():
            return
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
