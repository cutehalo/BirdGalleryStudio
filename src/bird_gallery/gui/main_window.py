"""Main Lightroom-style Desktop Window with 100% non-blocking async folder & thumbnail streaming."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from datetime import datetime
import os
from pathlib import Path
import uuid

from PySide6.QtCore import QEasingCurve, QEvent, QFile, QPoint, QPropertyAnimation, QRect, QRectF, QSize, QTimer, QUrl, Qt
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QIcon,
    QImage,
    QKeySequence,
    QPixmap,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.birdtrace_ai import BirdTraceInferenceResult, is_birdtrace_installed
from bird_gallery.catalog import CatalogService
from bird_gallery.catalog_maintenance import (
    CleanupResult,
    cleanup_missing_photo_records,
    is_volume_mounted,
    partition_missing_opened_records,
)
from bird_gallery.species_sorting import build_taxonomy_rank_maps, sort_photos_by_species_taxonomy
from bird_gallery.checklists import PersonalChecklistService
from bird_gallery.config import EngineConfig
from bird_gallery.db import GalleryDatabase
from bird_gallery.ebird import EBirdLocationService
from bird_gallery.exporter import ArchiveExporter
from bird_gallery.external_editor import (
    AUTO_SYNC_EDITED_SETTING_KEY,
    ExternalEditorConfig,
    get_default_external_editor,
    launch_external_editor,
    load_external_editors,
    sync_edited_derivatives,
)
from bird_gallery.focus_eval import (
    FocusEvalResult,
    PairedFocusJob,
    VERDICT_MARGINAL,
    VERDICT_NO_BIRD,
    VERDICT_OUT_OF_FOCUS,
    VERDICT_SHARP,
    find_sibling_pair_paths,
    norm_photo_key,
    plan_paired_focus_jobs,
    reclassify_result,
)
from bird_gallery.gui.archive_import_dialog import ArchiveImportDialog
from bird_gallery.gui.auto_species_dialog import (
    AutoSpeciesReviewDialog,
    SessionAutoSpeciesEntry,
    bind_species_entry_to_path,
)
from bird_gallery.gui.birding_export_dialog import BirdingRecordExportDialog
from bird_gallery.gui.checklist_dialog import ChecklistManagerDialog
from bird_gallery.gui.command_palette import CommandPaletteDialog, build_command_palette_entries
from bird_gallery.gui.compare_dialog import ComparePhotosDialog
from bird_gallery.gui.field_guide_view import FieldGuideView
from bird_gallery.gui.floating_dock import SelectionFloatingDock
from bird_gallery.gui.focus_dialog import FocusBatchDetectWorker, FocusDetectConfigDialog
from bird_gallery.gui.footprint_report_dialog import FootprintReportDialog
from bird_gallery.gui.hero_transition import HeroTransitionOverlay, compute_aspect_fit_rect
from bird_gallery.gui.icons import clear_icon_cache, get_svg_icon
from bird_gallery.gui.inspector_panel import InspectorPanel
from bird_gallery.gui.metadata_clipboard_dialog import CopyMetadataDialog
from bird_gallery.gui.missing_photos_dialog import MissingPhotosCleanupDialog
from bird_gallery.gui.species_scrubber import GridSpeciesScrubberOverlay
from bird_gallery.gui.stealth_share_dialog import StealthShareDialog
from bird_gallery.gui import liquid_glass as _liquid_glass
from bird_gallery.gui.liquid_glass import LiquidGlassBackdropFrame
from bird_gallery.gui.motion import (
    DynamicFloatingToast,
    GridFlipOverlay,
    SpringSegmentedCapsuleFrame,
    install_tactile_button_motion,
)
from bird_gallery.gui.motion_preview_18 import (
    ElasticMarqueeGridController,
    SmartMorphingTooltipController,
    attach_morphing_button_state,
    set_odometer_label_text,
)
from bird_gallery.gui.location_dialog import LocationManagerDialog
from bird_gallery.gui.navigator_panel import FastFolderPickerDialog, NavigatorPanel
from bird_gallery.gui.preview_canvas import LoupePreviewWidget
from bird_gallery.gui.repository_dialog import RepositoryDialog
from bird_gallery.gui.settings_dialog import SettingsDialog
from bird_gallery.gui.tag_dialog import PhotoTagsDialog, TagManagerDialog
from bird_gallery.gui.update_dialog import UpdateAvailableDialog, UpdateCheckWorker
from bird_gallery.gui.virtual_grid import FilmstripItemDelegate, PhotoGalleryModel, VirtualPhotoListView
from bird_gallery.gui.watermark_dialog import WatermarkStudioDialog
from bird_gallery.gui.welcome_dialog import WELCOME_COMPLETED_KEY, WelcomeGuideDialog
from bird_gallery.gui.theme import (
    apply_theme_to_app,
    apply_window_theme_chrome,
    get_active_theme,
    get_active_ui_style,
    get_theme_display_name,
    next_theme_pair,
    normalize_skin_mode,
    render_brand_logo_pixmap,
    render_photo_card_from_qimage,
    set_active_ui_style,
)
from bird_gallery.gui.ui_style_profile import (
    CLASSIC_STYLE_PROFILE,
    UI_STYLE_PRESETS,
    save_ui_style_profile,
)
from bird_gallery.gui.workers import (
    BurstMetadataBackfillWorker,
    DiskFolderScanWorker,
    ImportFolderWorker,
    LibraryGridLoadWorker,
    ThumbnailStreamWorker,
    WorkerTracker,
)
from bird_gallery.focus_point import (
    FOCUS_POINT_SIZE_SETTING_KEY,
    FOCUS_POINT_STYLE_SETTING_KEY,
    FOCUS_SIZE_SMALL,
    FOCUS_STYLE_AUTO,
    SHOW_FOCUS_POINT_SETTING_KEY,
    normalize_focus_point_size,
    normalize_focus_point_style,
)
from bird_gallery.metadata_clipboard import (
    PhotoMetadataPayload,
    apply_photo_metadata_payload,
    extract_photo_metadata_payload,
)
from bird_gallery.models import FilterQuery, PhotoRecord, ScanSummary
from bird_gallery.repository import PhotoRepositoryService, is_path_inside_dir
from bird_gallery.stacking import (
    DEFAULT_BURST_GAP_MS,
    STACK_BURST_GAP_MS_SETTING_KEY,
    STACK_BURST_SETTING_KEY,
    UNGROUPED_STACK_TOKEN,
    PhotoStack,
    build_gallery_stacks,
    expand_stacks_to_photos,
)
from bird_gallery.taxonomy import (
    TAXONOMY_STANDARD_AVILIST,
    TAXONOMY_STANDARD_SETTING_KEY,
    TAXONOMY_STANDARD_ZHENG4,
    TaxonomyMapper,
    normalize_taxonomy_standard,
)
from bird_gallery.undo import MAX_UNDO_STEPS, UndoManager
from bird_gallery.updater import (
    APP_VERSION,
    AUTO_CHECK_UPDATES_KEY,
    GITHUB_RELEASES_URL,
    ReleaseInfo,
    UPDATE_SKIPPED_TAG_KEY,
    UpdateCheckResult,
)


# Dynamic Island-style morphing toast pill (spring rise-in, width morphing, breathing orb & shimmer progress)
FloatingToast = DynamicFloatingToast


class ImportModeChoiceDialog(QDialog):
    """Unified import entry dialog letting the user pick between organized archive import and raw folder import."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.chosen_mode: str | None = None  # "organized" | "unorganized"
        self.setWindowTitle("导入照片到图库")
        self.setMinimumWidth(480)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        lbl_title = QLabel("请选择本次照片入库方式")
        lbl_title.setObjectName("CardTitle")
        root.addWidget(lbl_title)

        lbl_hint = QLabel("原图均保持在磁盘原位置不动，软件仅建立高速缩略图与索引：")
        lbl_hint.setObjectName("MutedHintLabel")
        lbl_hint.setWordWrap(True)
        root.addWidget(lbl_hint)

        # Option 1: Organized photos
        card_org = QFrame()
        card_org.setObjectName("InspectorCard")
        org_h = QHBoxLayout(card_org)
        org_h.setContentsMargins(14, 12, 14, 12)
        org_h.setSpacing(12)
        org_v = QVBoxLayout()
        org_v.setSpacing(4)
        lbl_org_t = QLabel("📦 已整理照片入库")
        lbl_org_t.setObjectName("CardTitle")
        lbl_org_d = QLabel(
            "适用于已按鸟种 / 观鸟点分类建好文件夹的照片：自动按当前或父级文件夹名补全鸟种与已登记观鸟点，一键归档入库。"
        )
        lbl_org_d.setObjectName("SecondaryBodyLabel")
        lbl_org_d.setWordWrap(True)
        org_v.addWidget(lbl_org_t)
        org_v.addWidget(lbl_org_d)
        org_h.addLayout(org_v, 1)

        self.btn_choose_organized = QPushButton("选择此项")
        self.btn_choose_organized.setObjectName("PrimaryButton")
        self.btn_choose_organized.setMinimumWidth(96)
        self.btn_choose_organized.setMinimumHeight(32)
        self.btn_choose_organized.clicked.connect(lambda: self._pick("organized"))
        org_h.addWidget(self.btn_choose_organized)
        root.addWidget(card_org)

        # Option 2: Unorganized photos
        card_raw = QFrame()
        card_raw.setObjectName("InspectorCard")
        raw_h = QHBoxLayout(card_raw)
        raw_h.setContentsMargins(14, 12, 14, 12)
        raw_h.setSpacing(12)
        raw_v = QVBoxLayout()
        raw_v.setSpacing(4)
        lbl_raw_t = QLabel("📂 未整理照片入库")
        lbl_raw_t.setObjectName("CardTitle")
        lbl_raw_d = QLabel(
            "适用于相机或存储卡刚导出的未分类照片：选择文件夹并可选设置默认观鸟点/相册，入库后再逐张归类。"
        )
        lbl_raw_d.setObjectName("SecondaryBodyLabel")
        lbl_raw_d.setWordWrap(True)
        raw_v.addWidget(lbl_raw_t)
        raw_v.addWidget(lbl_raw_d)
        raw_h.addLayout(raw_v, 1)

        self.btn_choose_unorganized = QPushButton("选择此项")
        self.btn_choose_unorganized.setObjectName("SubtleActionBtn")
        self.btn_choose_unorganized.setMinimumWidth(96)
        self.btn_choose_unorganized.setMinimumHeight(32)
        self.btn_choose_unorganized.clicked.connect(lambda: self._pick("unorganized"))
        raw_h.addWidget(self.btn_choose_unorganized)
        root.addWidget(card_raw)

        bot = QHBoxLayout()
        bot.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        bot.addWidget(btn_cancel)
        root.addLayout(bot)

    def _pick(self, mode: str) -> None:
        self.chosen_mode = mode
        self.accept()


class ImportFolderDialog(QDialog):
    """Optional metadata preset dialog when importing a folder of bird photos."""

    def __init__(self, parent: QWidget, folder: Path, catalog: CatalogService) -> None:
        super().__init__(parent)
        self.setWindowTitle("导入照片文件夹到图库")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        lbl_folder = QLabel(str(folder))
        lbl_folder.setWordWrap(True)
        lbl_folder.setObjectName("AccentSecondaryLabel")
        form.addRow("目标目录:", lbl_folder)

        self.combo_location = QComboBox()
        self.combo_location.setEditable(True)
        self.combo_location.addItem("", "")
        for fav in catalog.db.list_favorite_locations():
            admin_part = f" · {fav.admin_label}" if fav.admin_label else ""
            tag = f" [{fav.ebird_loc_id}]" if fav.ebird_loc_id else ""
            self.combo_location.addItem(f"⭐ {fav.name}{admin_part}{tag}", fav.name)
        if self.combo_location.lineEdit():
            self.combo_location.lineEdit().setPlaceholderText("可选：下拉选常用点，或手输本次观鸟点（如：北京·圆明园）")
        form.addRow("默认观鸟点:", self.combo_location)

        self.combo_album = QComboBox()
        self.combo_album.addItem("（不自动加入相册）", None)
        for alb in catalog.list_albums():
            self.combo_album.addItem(alb.name, alb.album_id)
        form.addRow("加入相册:", self.combo_album)

        layout.addLayout(form)

        note = QLabel("说明：原图保持在原磁盘位置不动，软件仅在后台提取预览缩略图与 EXIF/GPS 建立索引。")
        note.setWordWrap(True)
        note.setObjectName("MutedHintLabel")
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("开始导入")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class MainWindow(QMainWindow):
    """Primary Lightroom-inspired Bird Gallery desktop application window."""

    def __init__(
        self,
        db_path: Path = Path("bird_gallery.db"),
        thumbnail_dir: Path = Path(".bird_gallery_cache/thumbs"),
        taxonomy_csv: Path | None = None,
        *,
        db: GalleryDatabase | None = None,
        theme_already_applied: bool = False,
    ) -> None:
        super().__init__()
        self.db_path = db_path.resolve()
        self.thumbnail_dir = thumbnail_dir.resolve()
        self.config = EngineConfig(
            db_path=self.db_path,
            thumbnail_dir=self.thumbnail_dir,
            taxonomy_csv=taxonomy_csv,
        )
        self.db = db if db is not None else GalleryDatabase(self.db_path)
        self.db.relocate_stale_thumbnail_paths(self.thumbnail_dir)
        self._taxonomy_standard: str = normalize_taxonomy_standard(
            self.db.get_setting(TAXONOMY_STANDARD_SETTING_KEY, TAXONOMY_STANDARD_AVILIST)
        )
        self.taxonomy = TaxonomyMapper(taxonomy_csv, display_standard=self._taxonomy_standard)
        self._taxonomy_rank_maps = build_taxonomy_rank_maps(self.taxonomy)
        self.catalog = CatalogService(self.db, self.taxonomy, self.config)
        self.ebird_service = EBirdLocationService(self.db)
        self.checklist_service = PersonalChecklistService(self.db, self.taxonomy, self.ebird_service)
        self.repo_service = PhotoRepositoryService(self.db, self.taxonomy)
        self.undo_manager = UndoManager(self.db, max_steps=MAX_UNDO_STEPS)

        self._worker_tracker = WorkerTracker(self)
        self._active_scan_worker: DiskFolderScanWorker | None = None
        self._active_thumb_worker: ThumbnailStreamWorker | None = None
        self._active_grid_loader: LibraryGridLoadWorker | None = None
        self._import_worker: ImportFolderWorker | None = None
        self._burst_backfill_worker: BurstMetadataBackfillWorker | None = None
        self._update_check_worker: UpdateCheckWorker | None = None
        self._available_update_release: ReleaseInfo | None = None
        self._view_request_id = 0
        self._grid_loading_total: int = 0
        self._grid_is_streaming: bool = False

        self._base_query = FilterQuery()
        self._current_view_title = "全部照片"
        self._field_guide_return_state: dict[str, object] | None = None
        self._current_photos: list[PhotoRecord] = []
        self._current_stacks: list[PhotoStack] = []
        self._stack_by_primary_path: dict[str, PhotoStack] = {}
        self._photo_row_by_path: dict[str, int] = {}
        self._stack_bursts: bool = self.db.get_setting(STACK_BURST_SETTING_KEY, "1") != "0"
        try:
            raw_gap = int(
                self.db.get_setting(STACK_BURST_GAP_MS_SETTING_KEY, str(DEFAULT_BURST_GAP_MS))
                or DEFAULT_BURST_GAP_MS
            )
        except ValueError:
            raw_gap = DEFAULT_BURST_GAP_MS
        self._burst_gap_ms: int = max(300, min(5000, raw_gap))
        self._show_focus_point: bool = self.db.get_setting(SHOW_FOCUS_POINT_SETTING_KEY, "0") == "1"
        self._focus_point_style: str = normalize_focus_point_style(
            self.db.get_setting(FOCUS_POINT_STYLE_SETTING_KEY, FOCUS_STYLE_AUTO)
        )
        self._focus_point_size: str = normalize_focus_point_size(
            self.db.get_setting(FOCUS_POINT_SIZE_SETTING_KEY, FOCUS_SIZE_SMALL)
        )
        self._auto_check_updates: bool = self.db.get_setting(AUTO_CHECK_UPDATES_KEY, "1") != "0"
        self._expanded_burst_ids: set[str] = set()
        self._zen_mode_active: bool = False
        self._saved_sidebar_visibility: tuple[bool, bool] = (True, True)
        self._active_tag_filters: list[str] = []
        self._filter_untagged_only: bool = False
        self._disk_preview_mode = False
        self._disk_preview_folder: str = ""
        self._raw_disk_records: list[PhotoRecord] = []

        # Session-only ephemeral Focus Detection state (in-memory only, never persisted to DB!)
        self._focus_results: dict[str, FocusEvalResult] = {}
        self._focus_filter: str = "all"  # "all" | "sharp" | "marginal" | "out_of_focus" | "no_bird"
        self._focus_show_loupe_overlay: bool = True
        self._focus_model_key: str = "yolo11s-seg"
        self._focus_raw_mode: str = "fast"
        self._focus_sharp_threshold: float = 60.0
        self._focus_blur_threshold: float = 45.0
        self._active_focus_worker: FocusBatchDetectWorker | None = None
        self._last_unfiltered_records: list[PhotoRecord] = []
        self._session_ai_results: dict[str, SessionAutoSpeciesEntry] = {}
        self._hero_transition_enabled: bool = (self.db.get_setting("hero_transition_enabled", "1") != "0")
        self._field_guide_return_species: str = ""
        self._pending_guide_enter_hero: tuple[QRect, QPixmap] | None = None
        self._edited_to_source_ids: dict[int, int] = {}
        self._source_to_edited_ids: dict[int, list[int]] = {}
        self._pending_external_edit_sources: list[PhotoRecord] = []
        self._pending_external_edit_preexisting: set[str] = set()
        self._pending_external_editor_name: str = ""
        self._metadata_clipboard: PhotoMetadataPayload | None = None
        self._metadata_copy_preferred_fields: set[str] | None = None
        self._metadata_copy_replace_tags: bool = False
        self._metadata_copy_replace_albums: bool = False
        self._refresh_edited_version_maps()
        self._raw_disk_total_count: int = 0
        self._thumb_size = 176
        self._QIMAGE_CACHE_MAX = 2500
        self._CARD_ICON_CACHE_MAX = 900
        self._GRID_FIRST_PAGE_SIZE = 1000
        self._GRID_STREAM_CHUNK_SIZE = 4000

        # True LRU in-memory caches (never clear visible cards on overflow; never block UI thread on disk reads)
        self._qimage_cache: OrderedDict[tuple[str, int], QImage] = OrderedDict()
        self._card_icon_cache: OrderedDict[tuple, QIcon] = OrderedDict()
        self._placeholder_cache: dict[tuple, QIcon] = {}
        self._failed_thumb_paths: set[str] = set()
        self._thumb_requeue_pending: list[tuple[int, str, str | None]] = []
        self._thumb_requeue_timer = QTimer(self)
        self._thumb_requeue_timer.setSingleShot(True)
        self._thumb_requeue_timer.setInterval(16)
        self._thumb_requeue_timer.timeout.connect(self._flush_pending_thumb_requeue)

        # Debounced top search box (prevents full SQLite + stack reflow on every keystroke)
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(200)
        self._search_debounce_timer.timeout.connect(self._reload_grid)

        # Performance-guarded burst stack hover-scrub state (max 16 sampled frames, 110ms prefetch debounce)
        self._scrub_row: int = -1
        self._scrub_stack_id: str = ""
        self._scrub_frame_idx: int = -1       # index inside _scrub_sampled_frames (0..<=15)
        self._scrub_real_frame: int = -1      # 0-based real frame index inside full burst (0..burst_count-1)
        self._scrub_burst_total: int = 0
        self._scrub_sampled_frames: list[tuple[int, PhotoRecord]] = []
        self._scrub_worker: ThumbnailStreamWorker | None = None
        self._scrub_prefetch_req_id: int = 0
        self._scrub_prefetch_timer = QTimer(self)
        self._scrub_prefetch_timer.setSingleShot(True)
        self._scrub_prefetch_timer.setInterval(110)
        self._scrub_prefetch_timer.timeout.connect(self._prefetch_hovered_burst_frames)

        self._syncing_selection = False
        self._cleaning_missing_guard = False
        self._swallow_grid_burst_release: bool = False
        self._swallow_filmstrip_burst_release: bool = False

        # Restore persisted skin ('studio' | 'material') & mode ('dark' | 'light')
        self._ui_skin, self._ui_mode = normalize_skin_mode(
            self.db.get_setting("ui_skin", "studio"),
            self.db.get_setting("ui_mode", "dark"),
        )
        if not theme_already_applied:
            from bird_gallery.gui.theme import load_active_ui_style

            load_active_ui_style(data_dir=self.db_path.parent)
            apply_theme_to_app(skin=self._ui_skin, mode=self._ui_mode)

        self.setWindowTitle("鸟羽集")
        self.resize(1500, 920)

        self._build_central_workspace()
        self._build_statusbar()
        self._toast = FloatingToast(self)
        self._register_shortcuts()
        self._sync_theme_buttons_ui()
        self._refresh_vector_icons()

        self.refresh_all()
        self._burst_backfill_timer = QTimer(self)
        self._burst_backfill_timer.setSingleShot(True)
        self._burst_backfill_timer.timeout.connect(self._maybe_start_burst_backfill)
        self._burst_backfill_timer.start(2500)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_theme_chrome(self)
        QTimer.singleShot(0, self._adjust_grid_cell_spacing)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._adjust_grid_cell_spacing()
        if hasattr(self, "_grid_flip_overlay"):
            self._grid_flip_overlay.cancel()
        if hasattr(self, "_hero_overlay"):
            self._hero_overlay.cancel()
        if hasattr(self, "selection_dock"):
            self.selection_dock.reposition()
        if hasattr(self, "species_scrubber"):
            self.species_scrubber.reposition()
        if hasattr(self, "_toast") and self._toast.isVisible():
            self._toast.reposition()

    def eventFilter(self, watched, event) -> bool:
        """Allow single-clicking the burst badge on Grid cards or Loupe Filmstrip cards to toggle expand/collapse."""
        try:
            gl = getattr(self, "grid_list", None)
            vp = gl.viewport() if gl is not None else None
            fs = getattr(self, "filmstrip", None)
            fvp = fs.viewport() if fs is not None else None
        except RuntimeError:
            return False

        # 1. Grid View: burst badge click + hover horizontal scrub preview on collapsed burst stacks
        if vp is not None and watched is vp:
            ev_type = event.type()
            if ev_type == QEvent.Type.Resize:
                if hasattr(self, "selection_dock"):
                    self.selection_dock.reposition()
                if hasattr(self, "species_scrubber"):
                    self.species_scrubber.reposition()
            if self._swallow_grid_burst_release:
                if ev_type == QEvent.Type.MouseButtonRelease:
                    self._swallow_grid_burst_release = False
                    return True
                if ev_type in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonDblClick):
                    return True
            if ev_type == QEvent.Type.Leave:
                self._clear_burst_hover_scrub()
            elif ev_type == QEvent.Type.MouseMove:
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
                self._handle_grid_burst_hover_move(pos)
            elif (
                ev_type == QEvent.Type.Wheel
                and self._scrub_row >= 0
                and self._scrub_burst_total > 12
                and (event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier))
            ):
                dy = event.angleDelta().y() or event.angleDelta().x()
                if dy != 0:
                    step = 1 if dy > 0 else -1
                    self._step_burst_hover_frame(step)
                    return True
            elif (
                ev_type == QEvent.Type.MouseButtonPress
                and hasattr(event, "button")
                and event.button() == Qt.MouseButton.LeftButton
            ):
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
                item = self.grid_list.itemAt(pos)
                if item is not None:
                    idx = item.data(Qt.ItemDataRole.UserRole)
                    if isinstance(idx, int) and 0 <= idx < len(self._current_photos):
                        photo = self._current_photos[idx]
                        st = self._stack_by_primary_path.get(photo.file_path)
                        if st is None and 0 <= idx < len(self._current_stacks):
                            st = self._current_stacks[idx]
                        if st is not None and st.is_in_burst_group:
                            rect = self.grid_list.visualItemRect(item)
                            icon_x = rect.x() + max(0, (rect.width() - self._thumb_size) // 2)
                            icon_right = icon_x + self._thumb_size
                            icon_top = rect.y() + 4
                            if (icon_right - 64) <= pos.x() <= (icon_right - 2) and icon_top <= pos.y() <= (icon_top + 34):
                                self._swallow_grid_burst_release = True
                                self._clear_burst_hover_scrub()
                                self.toggle_burst_stack_expanded(st.stack_id, anchor_row=idx)
                                return True

        # 2. Loupe bottom Filmstrip clickable burst expand/collapse pill button + hover pointer feedback
        if fvp is not None and watched is fvp:
            delegate = getattr(self, "_filmstrip_delegate", None)
            ev_type = event.type()
            if self._swallow_filmstrip_burst_release:
                if ev_type == QEvent.Type.MouseButtonRelease:
                    self._swallow_filmstrip_burst_release = False
                    return True
                if ev_type in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonDblClick):
                    return True
            if delegate is not None and ev_type in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
                item = self.filmstrip.itemAt(pos)
                hit_burst_idx: int | None = None
                if item is not None:
                    idx = item.data(Qt.ItemDataRole.UserRole)
                    if isinstance(idx, int) and 0 <= idx < len(self._current_photos):
                        rect = self.filmstrip.visualItemRect(item)
                        if delegate.hit_test_burst_button(rect, idx, pos, font=self.filmstrip.font()):
                            hit_burst_idx = idx
                if ev_type == QEvent.Type.MouseMove:
                    fvp.setCursor(
                        Qt.CursorShape.PointingHandCursor
                        if hit_burst_idx is not None
                        else Qt.CursorShape.ArrowCursor
                    )
                elif (
                    ev_type == QEvent.Type.MouseButtonPress
                    and hasattr(event, "button")
                    and event.button() == Qt.MouseButton.LeftButton
                    and hit_burst_idx is not None
                ):
                    photo = self._current_photos[hit_burst_idx]
                    st = self._stack_by_primary_path.get(photo.file_path)
                    if st is None and 0 <= hit_burst_idx < len(self._current_stacks):
                        st = self._current_stacks[hit_burst_idx]
                    if st is not None and st.is_in_burst_group:
                        self._swallow_filmstrip_burst_release = True
                        self.toggle_burst_stack_expanded(
                            st.stack_id,
                            anchor_row=hit_burst_idx,
                            from_filmstrip=True,
                        )
                        return True
        return super().eventFilter(watched, event)

    def should_show_welcome(self) -> bool:
        """Return True on first launch before the user completes or dismisses the welcome guide."""
        return self.db.get_setting(WELCOME_COMPLETED_KEY, "") != "1"

    def open_welcome_guide(self) -> None:
        """Open the interactive first-launch onboarding wizard."""
        dlg = WelcomeGuideDialog(
            self,
            self.db,
            on_open_locations=self._open_location_manager_dialog,
            on_open_checklists=lambda: self._open_checklist_manager_dialog(),
            on_import_photos=self._prompt_import_folder,
        )
        dlg.exec()
        self.refresh_all()

    # ---------------- GitHub Release Update Check & Button ----------------

    def _on_check_update_clicked(self) -> None:
        if self._available_update_release is not None:
            self._show_update_dialog(self._available_update_release)

    def check_for_updates(self, *, silent: bool = True) -> None:
        """Check GitHub Releases in a background QThread without blocking the GUI."""
        if self._update_check_worker is not None and self._update_check_worker.isRunning():
            return

        worker = UpdateCheckWorker(current_version=APP_VERSION)
        worker.check_finished.connect(
            lambda res_obj, is_silent=silent: self._on_update_check_finished(res_obj, silent=is_silent)
        )
        self._update_check_worker = worker
        self._worker_tracker.start(worker)

    def _on_update_check_finished(self, result_obj: object, *, silent: bool = True) -> None:
        self._update_check_worker = None
        if not isinstance(result_obj, UpdateCheckResult):
            self._available_update_release = None
            self._sync_update_button_ui()
            return
        self.handle_update_check_result(result_obj, silent=silent, prompt_user=False)

    def handle_update_check_result(
        self,
        result: UpdateCheckResult,
        *,
        silent: bool = True,
        prompt_user: bool = False,
    ) -> bool:
        """Process a completed update check result.

        Shows the blue '立即更新' button only when a newer (non-skipped) GitHub release is found;
        hides the button completely otherwise. Returns True if an update is available and shown.
        """
        if result.has_update and result.release is not None:
            skipped_tag = self.db.get_setting(UPDATE_SKIPPED_TAG_KEY, "")
            if silent and skipped_tag == result.release.tag_name:
                self._available_update_release = None
                self._sync_update_button_ui()
                return False

            self._available_update_release = result.release
            self._sync_update_button_ui()

            if prompt_user:
                self._show_update_dialog(result.release)
            return True

        self._available_update_release = None
        self._sync_update_button_ui()
        return False

    def _show_update_dialog(self, release: ReleaseInfo) -> None:
        dlg = UpdateAvailableDialog(
            self,
            release,
            current_version=APP_VERSION,
            base_dir=self.db_path.parent,
            on_skip_version=self._skip_update_version,
            on_restart_required=self._quit_for_update,
        )
        dlg.exec()

    def should_auto_check_updates(self) -> bool:
        return self._auto_check_updates

    def set_auto_check_updates_enabled(self, enabled: bool) -> None:
        self._auto_check_updates = bool(enabled)
        self.db.set_setting(AUTO_CHECK_UPDATES_KEY, "1" if self._auto_check_updates else "0")

    def clear_skipped_update_version(self) -> None:
        self.db.set_setting(UPDATE_SKIPPED_TAG_KEY, "")

    def _skip_update_version(self, tag_name: str) -> None:
        self.db.set_setting(UPDATE_SKIPPED_TAG_KEY, tag_name)
        self._available_update_release = None
        self._sync_update_button_ui()

    def _quit_for_update(self) -> None:
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _sync_update_button_ui(self) -> None:
        if self._available_update_release is not None:
            tag = self._available_update_release.tag_name
            self.btn_check_update.setObjectName("UpdateNowBtn")
            self.btn_check_update.setText("立即更新")
            self.btn_check_update.setToolTip(
                f"发现新版本 {tag}（当前 v{APP_VERSION}），点击查看更新说明并立即更新"
            )
            self.btn_check_update.setVisible(True)
        else:
            self.btn_check_update.setVisible(False)
        st = self.btn_check_update.style()
        if st is not None:
            st.unpolish(self.btn_check_update)
            st.polish(self.btn_check_update)
        self.btn_check_update.update()

    # ---------------- UI Construction ----------------

    def _build_header_bar(self) -> QFrame:
        header = LiquidGlassBackdropFrame(variant="bar", radius=0.0)
        header.setObjectName("TopHeaderBar")
        header.setFixedHeight(52)
        self._top_header_bar = header
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(10, 7, 10, 7)
        h_layout.setSpacing(6)

        # Left Zone: Studio Brand + Primary Actions
        self.lbl_logo = QLabel()
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(26))
        self.lbl_logo.setFixedSize(26, 26)
        h_layout.addWidget(self.lbl_logo)

        lbl_brand = QLabel("鸟羽集")
        lbl_brand.setObjectName("BrandTitle")
        h_layout.addWidget(lbl_brand)

        div_left = QFrame()
        div_left.setObjectName("HeaderDivider")
        div_left.setFixedSize(1, 18)
        h_layout.addWidget(div_left)

        self.btn_import = QPushButton("导入照片")
        self.btn_import.setObjectName("PrimaryButton")
        self.btn_import.setIconSize(QSize(15, 15))
        self.btn_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import.setToolTip("导入照片到图库（支持选择「已整理照片入库」或「未整理照片入库」）")
        self.btn_import.clicked.connect(self._prompt_import_folder)
        install_tactile_button_motion(self.btn_import, primary=True)
        h_layout.addWidget(self.btn_import)

        # Collapsible secondary toolbox menu (keeps header clean & scalable for future features)
        self.btn_toolbox = QPushButton("工具箱 ▾")
        self.btn_toolbox.setObjectName("HeaderMenuBtn")
        self.btn_toolbox.setIconSize(QSize(15, 15))
        self.btn_toolbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toolbox.setToolTip("观鸟点管理、观鸟报告、导出与创作工具及新手引导")
        install_tactile_button_motion(self.btn_toolbox, primary=False)

        self.toolbox_menu = QMenu(self.btn_toolbox)
        self.act_locations = QAction("鸟点地图与常用观鸟点", self)
        self.act_locations.setToolTip("管理常用观鸟点、关联 eBird 热点与交互式地图选点")
        self.act_locations.triggered.connect(self._open_location_manager_dialog)
        self.toolbox_menu.addAction(self.act_locations)

        self.act_checklists = QAction("观鸟报告管理（记录中心 / eBird）", self)
        self.act_checklists.setToolTip("输入中国观鸟记录中心报告ID/链接或导入表格，归类时自动联动报告鸟种")
        self.act_checklists.triggered.connect(lambda: self._open_checklist_manager_dialog())
        self.toolbox_menu.addAction(self.act_checklists)

        self.act_birding_record_export = QAction("观鸟记录导出（记录中心 / eBird）...", self)
        self.act_birding_record_export.setToolTip(
            "按「日期 → 观鸟点 → 鸟种」三级筛选，一键导出中国观鸟记录中心（郑四版 .xls）或 eBird（AviList .csv）"
        )
        self.act_birding_record_export.triggered.connect(self.open_birding_record_export_dialog)
        self.toolbox_menu.addAction(self.act_birding_record_export)

        self.toolbox_menu.addSeparator()

        self.act_compare_photos = QAction("双图同步对比选片 (C)", self)
        self.act_compare_photos.setToolTip("并排联动缩放和平移对比 2 张或连拍鸟片，快速挑出最清晰的一张")
        self.act_compare_photos.triggered.connect(lambda: self.open_compare_dialog())
        self.toolbox_menu.addAction(self.act_compare_photos)

        self.act_manage_tags = QAction("管理自定义特征标签...", self)
        self.act_manage_tags.setToolTip("管理鸟类行为/羽态/氛围等特征标签与自定义分类（删除标签会自动清除已标记照片）")
        self.act_manage_tags.triggered.connect(self.open_tag_manager_dialog)
        self.toolbox_menu.addAction(self.act_manage_tags)

        self.act_repository = QAction("仓库目录设置与照片入仓...", self)
        self.act_repository.setToolTip(
            "自定义仓库目录与多级文件夹组合格式（目/科/鸟种/日期/地点），一键移动或复制目录外照片入仓，并支持随时撤销"
        )
        self.act_repository.triggered.connect(lambda: self.open_repository_dialog())
        self.toolbox_menu.addAction(self.act_repository)

        self.toolbox_menu.addSeparator()

        self.menu_create_export = QMenu("导出与创作", self.toolbox_menu)
        self.act_footprint_report = QAction("观鸟足迹地图与年度报告...", self)
        self.act_footprint_report.setToolTip("点亮全国观鸟省市足迹地图，一键生成 1080×1920 宋韵年度观鸟总结海报")
        self.act_footprint_report.triggered.connect(self.open_footprint_report_dialog)
        self.menu_create_export.addAction(self.act_footprint_report)

        self.act_watermark_export = QAction("宋韵博物志水印出图...", self)
        self.act_watermark_export.setToolTip("为选中鸟片叠加宋韵宣纸/青瓷/玄墨博物志画框、学名、朱砂印章与 EXIF 参数并导出")
        self.act_watermark_export.triggered.connect(lambda: self.open_watermark_studio())
        self.menu_create_export.addAction(self.act_watermark_export)

        self.act_stealth_share = QAction("社媒分享导出...", self)
        self.act_stealth_share.setToolTip("手工裁切、实时预览小红书/朋友圈发布效果，清除精确 GPS 并防压糊导出")
        self.act_stealth_share.triggered.connect(lambda: self.open_stealth_share_dialog())
        self.menu_create_export.addAction(self.act_stealth_share)

        self.act_sync_edited = QAction("扫描并继承外部精修成片元数据", self)
        self.act_sync_edited.setToolTip("检查当前目录中 PS / DxO / LR 导出的同主名精修成片，自动继承原片鸟种、地点与标签")
        self.act_sync_edited.triggered.connect(lambda: self.sync_edited_derivatives_now(silent_if_none=False))
        self.toolbox_menu.addAction(self.act_sync_edited)

        self.act_cleanup_missing = QAction("扫描并清理缺失原文件记录...", self)
        self.act_cleanup_missing.setToolTip("扫描图库中本地原文件已被手动删除的失效记录并一键清理（自动保护未挂载外置盘）")
        self.act_cleanup_missing.triggered.connect(self.open_missing_photos_cleanup_dialog)
        self.toolbox_menu.addAction(self.act_cleanup_missing)

        self.act_export = QAction("按鸟种归档导出", self)
        self.act_export.setToolTip("按「目 / 科 / 鸟种」目录结构自动导出已归类鸟片")
        self.act_export.triggered.connect(self._prompt_export_archive)
        self.menu_create_export.addAction(self.act_export)
        self.toolbox_menu.addMenu(self.menu_create_export)

        self.toolbox_menu.addSeparator()

        self.act_settings = QAction("偏好设置... (Ctrl+,)", self)
        self.act_settings.setToolTip("设置连拍堆叠与阈值、名录显示、宋韵主题、离线 AI 模型及自动检查更新")
        self.act_settings.triggered.connect(self.open_settings_dialog)
        self.toolbox_menu.addAction(self.act_settings)

        self.act_ui_studio = QAction("UI 控件设计工坊...", self)
        self.act_ui_studio.setToolTip("可视化调整按钮、胶囊、圆角、边框与表格控件风格，并一键应用到本体")
        self.act_ui_studio.triggered.connect(self.open_ui_studio_dialog)
        self.toolbox_menu.addAction(self.act_ui_studio)

        self.act_welcome_guide = QAction("打开新手引导", self)
        self.act_welcome_guide.setToolTip("打开新手引导（设置观鸟点、导入观鸟报告与照片）")
        self.act_welcome_guide.triggered.connect(self.open_welcome_guide)
        self.toolbox_menu.addAction(self.act_welcome_guide)

        self.btn_toolbox.setMenu(self.toolbox_menu)
        h_layout.addWidget(self.btn_toolbox)

        self.btn_undo = QPushButton("撤销")
        self.btn_undo.setObjectName("SubtleActionBtn")
        self.btn_undo.setIconSize(QSize(14, 14))
        self.btn_undo.setEnabled(False)
        self.btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_undo.clicked.connect(self.trigger_undo)
        install_tactile_button_motion(self.btn_undo, primary=False)
        h_layout.addWidget(self.btn_undo)
        self.undo_manager.add_listener(self._refresh_undo_button_ui)
        self._refresh_undo_button_ui()

        h_layout.addStretch(1)

        # Center Zone: Spring-Sliding Segmented Pill Mode Switcher
        mode_capsule = SpringSegmentedCapsuleFrame(radius=14.0)
        mode_capsule.setObjectName("SegmentedCapsule")
        mode_capsule.setProperty("springCapsule", True)
        self._mode_capsule = mode_capsule
        cap_layout = QHBoxLayout(mode_capsule)
        cap_layout.setContentsMargins(3, 3, 3, 3)
        cap_layout.setSpacing(2)

        self.btn_mode_grid = QPushButton("网格  G")
        self.btn_mode_loupe = QPushButton("查看  E")
        self.btn_mode_guide = QPushButton("图鉴  B")
        for b in (self.btn_mode_grid, self.btn_mode_loupe, self.btn_mode_guide):
            b.setObjectName("SegmentBtn")
            b.setIconSize(QSize(14, 14))
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            cap_layout.addWidget(b)
        self.btn_mode_grid.setChecked(True)
        mode_capsule.bind_segment_buttons([self.btn_mode_grid, self.btn_mode_loupe, self.btn_mode_guide])
        h_layout.addWidget(mode_capsule)

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.btn_mode_grid, 0)
        self.mode_group.addButton(self.btn_mode_loupe, 1)
        self.mode_group.addButton(self.btn_mode_guide, 2)
        self.mode_group.idClicked.connect(self._switch_center_mode)

        h_layout.addStretch(1)

        # Right Zone: Spotlight Search + Filter & Zoom Controls
        self.search_box = QLineEdit()
        self.search_box.setObjectName("SpotlightSearch")
        self.search_box.setPlaceholderText("搜索鸟种 / 拼音 / 观鸟点 / 文件名...")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setMinimumWidth(136)
        self.search_box.setMaximumWidth(230)
        self.search_box.textChanged.connect(self._on_search_text_changed)
        self.search_box.returnPressed.connect(self._on_search_return_pressed)
        h_layout.addWidget(self.search_box)

        self.btn_command_palette = QPushButton("Ctrl+K")
        self.btn_command_palette.setObjectName("SubtleActionBtn")
        self.btn_command_palette.setFixedHeight(28)
        self.btn_command_palette.setIconSize(QSize(13, 13))
        self.btn_command_palette.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_command_palette.setToolTip("打开全局命令与拼音直达浮岛 (Ctrl+K)：搜索命令、鸟种、观鸟点、相册或主题")
        self.btn_command_palette.clicked.connect(self.open_command_palette)
        install_tactile_button_motion(self.btn_command_palette, primary=False)
        h_layout.addWidget(self.btn_command_palette)

        self.combo_sort = QComboBox()
        self.combo_sort.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_sort.setMinimumContentsLength(5)
        self.combo_sort.setMaximumWidth(124)
        self.combo_sort.addItem("最新拍摄", "taken_at_desc")
        self.combo_sort.addItem("最早拍摄", "taken_at_asc")
        self.combo_sort.addItem("文件名", "name_asc")
        self.combo_sort.addItem("鸟种分类 (目·科)", "species_taxonomy")
        self.combo_sort.currentIndexChanged.connect(self._on_sort_combo_changed)
        h_layout.addWidget(self.combo_sort)

        lbl_zoom_hint = QLabel("尺寸")
        lbl_zoom_hint.setObjectName("MutedHintLabel")
        h_layout.addWidget(lbl_zoom_hint)

        self.slider_thumb = QSlider(Qt.Orientation.Horizontal)
        self.slider_thumb.setRange(120, 260)
        self.slider_thumb.setValue(self._thumb_size)
        self.slider_thumb.setFixedWidth(66)
        self.slider_thumb.setTracking(False)
        self.slider_thumb.valueChanged.connect(self._on_thumb_size_changed)
        h_layout.addWidget(self.slider_thumb)

        div_theme = QFrame()
        div_theme.setObjectName("HeaderDivider")
        div_theme.setFixedSize(1, 18)
        h_layout.addWidget(div_theme)

        self.btn_zen_mode = QPushButton()
        self.btn_zen_mode.setObjectName("HeaderIconBtn")
        self.btn_zen_mode.setCheckable(True)
        self.btn_zen_mode.setFixedSize(32, 30)
        self.btn_zen_mode.setIconSize(QSize(15, 15))
        self.btn_zen_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_zen_mode.setToolTip("沉浸看图模式 (Tab)：一键收起/展开左右侧栏（按 [ / ] 可分别折叠左/右侧栏）")
        self.btn_zen_mode.clicked.connect(self.toggle_zen_mode)
        install_tactile_button_motion(self.btn_zen_mode, primary=False)
        h_layout.addWidget(self.btn_zen_mode)

        self.btn_theme_switch = QPushButton("玄墨")
        self.btn_theme_switch.setObjectName("ThemeSwitchBtn")
        self.btn_theme_switch.setIconSize(QSize(14, 14))
        self.btn_theme_switch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_switch.clicked.connect(self.cycle_theme)
        install_tactile_button_motion(self.btn_theme_switch, primary=False)
        h_layout.addWidget(self.btn_theme_switch)

        self.btn_settings = QPushButton()
        self.btn_settings.setObjectName("HeaderIconBtn")
        self.btn_settings.setFixedSize(32, 30)
        self.btn_settings.setIconSize(QSize(15, 15))
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.setToolTip("偏好设置 (Ctrl+,)：连拍堆叠、名录与主题外观、AI 模型与更新设置")
        self.btn_settings.clicked.connect(self.open_settings_dialog)
        install_tactile_button_motion(self.btn_settings, primary=False)
        h_layout.addWidget(self.btn_settings)

        self.btn_check_update = QPushButton("立即更新")
        self.btn_check_update.setObjectName("UpdateNowBtn")
        self.btn_check_update.setFixedHeight(28)
        self.btn_check_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_update.setVisible(False)
        self.btn_check_update.clicked.connect(self._on_check_update_clicked)
        h_layout.addWidget(self.btn_check_update)

        return header

    def _build_central_workspace(self) -> None:
        root_shell = QWidget()
        root_shell.setObjectName("MainRootShell")
        shell_layout = QVBoxLayout(root_shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        shell_layout.addWidget(self._build_header_bar())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("MainWorkspaceSplitter")
        splitter.splitterMoved.connect(lambda _pos, _idx: self._on_workspace_splitter_moved())
        shell_layout.addWidget(splitter, 1)
        self.setCentralWidget(root_shell)

        # 1. Left Navigator
        self.navigator = NavigatorPanel(self.catalog)
        self.navigator.setObjectName("NavSidebarPanel")
        self.navigator.setMinimumWidth(220)
        self.navigator.setMaximumWidth(310)
        self.navigator.filter_selected.connect(self._on_nav_filter_selected)
        self.navigator.open_field_guide_requested.connect(lambda: self._switch_center_mode(2))
        self.navigator.open_location_manager_requested.connect(self._open_location_manager_dialog)
        self.navigator.open_checklist_manager_requested.connect(lambda: self._open_checklist_manager_dialog())
        self.navigator.disk_folder_selected.connect(self._on_disk_folder_preview)
        self.navigator.disk_folder_delete_requested.connect(self._delete_disk_folder_to_trash)
        self.navigator.import_disk_folder_requested.connect(self._start_import_folder_with_dialog)
        self.navigator.albums_changed.connect(self._on_albums_changed)
        splitter.addWidget(self.navigator)

        # 2. Center Workspace (Sub-Header + Stacked Views)
        center_wrapper = QWidget()
        center_layout = QVBoxLayout(center_wrapper)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        header_bar = LiquidGlassBackdropFrame(variant="bar", radius=0.0)
        header_bar.setObjectName("CenterSubHeader")
        header_bar.setFixedHeight(38)
        self._center_sub_header = header_bar
        header_layout = QHBoxLayout(header_bar)
        header_layout.setContentsMargins(16, 0, 16, 0)
        header_layout.setSpacing(8)
        self.btn_back_to_guide = QPushButton("← 返回图鉴")
        self.btn_back_to_guide.setObjectName("SubHeaderToggleBtn")
        self.btn_back_to_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back_to_guide.setToolTip("返回鸟种图鉴并停留在进入前的位置")
        self.btn_back_to_guide.setVisible(False)
        self.btn_back_to_guide.clicked.connect(self._return_to_field_guide)
        header_layout.addWidget(self.btn_back_to_guide)

        self.lbl_view_header = QLabel("全部照片")
        self.lbl_view_header.setObjectName("ViewHeaderTitle")
        self.lbl_view_count = QLabel("0 张")
        self.lbl_view_count.setObjectName("ViewCountPill")
        header_layout.addWidget(self.lbl_view_header)
        header_layout.addStretch(1)

        self.btn_focus_detect = QPushButton("🎯 对焦检测")
        self.btn_focus_detect.setObjectName("SubHeaderToggleBtn")
        self.btn_focus_detect.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_focus_detect.setToolTip(
            "手动配置模型与阈值，对当前网格照片运行本次整理临时对焦检测（同名 JPG+RAW 自动合并绑定，关闭软件不保留）"
        )
        self.btn_focus_detect.clicked.connect(self.open_focus_detect_dialog)
        header_layout.addWidget(self.btn_focus_detect)

        self.btn_auto_species_id = QPushButton("🦜 自动识鸟")
        self.btn_auto_species_id.setObjectName("SubHeaderToggleBtn")
        self.btn_auto_species_id.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_species_id.setToolTip(
            "融合鸟主体侦测 + BirdTrace 鸟种识别：先定位鸟体选区再识鸟，按概率筛查确认后填入；识别结果在查看页同步显示"
        )
        self.btn_auto_species_id.clicked.connect(self.open_auto_species_id_dialog)
        header_layout.addWidget(self.btn_auto_species_id)

        header_layout.addWidget(self.lbl_view_count)
        center_layout.addWidget(header_bar)

        # Session-only Focus Detection Filter & Progress Bar (hidden until user starts detection in Grid)
        self.focus_filter_bar = QFrame()
        self.focus_filter_bar.setObjectName("FocusFilterBar")
        self.focus_filter_bar.setFixedHeight(38)
        self.focus_filter_bar.setVisible(False)
        ff_layout = QHBoxLayout(self.focus_filter_bar)
        ff_layout.setContentsMargins(14, 0, 14, 0)
        ff_layout.setSpacing(6)

        self._focus_filter_group = QButtonGroup(self)
        self._focus_filter_group.setExclusive(True)
        self.btn_focus_filter_all = QPushButton("全部")
        self.btn_focus_filter_all.setObjectName("FocusFilterAll")
        self.btn_focus_filter_sharp = QPushButton("🟢 合焦 0")
        self.btn_focus_filter_sharp.setObjectName("FocusFilterSharp")
        self.btn_focus_filter_marginal = QPushButton("🟡 临界 0")
        self.btn_focus_filter_marginal.setObjectName("FocusFilterMarginal")
        self.btn_focus_filter_oof = QPushButton("🔴 脱焦 0")
        self.btn_focus_filter_oof.setObjectName("FocusFilterOof")
        self.btn_focus_filter_nobird = QPushButton("⚪ 无鸟 0")
        self.btn_focus_filter_nobird.setObjectName("FocusFilterNoBird")

        for f_btn, f_key in (
            (self.btn_focus_filter_all, "all"),
            (self.btn_focus_filter_sharp, VERDICT_SHARP),
            (self.btn_focus_filter_marginal, VERDICT_MARGINAL),
            (self.btn_focus_filter_oof, VERDICT_OUT_OF_FOCUS),
            (self.btn_focus_filter_nobird, VERDICT_NO_BIRD),
        ):
            f_btn.setCheckable(True)
            f_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            f_btn.setProperty("focus_filter_key", f_key)
            if f_key == "all":
                f_btn.setChecked(True)
            self._focus_filter_group.addButton(f_btn)
            ff_layout.addWidget(f_btn)
        self._focus_filter_group.buttonClicked.connect(
            lambda b: self._set_focus_filter(str(b.property("focus_filter_key") or "all"))
        )

        self.lbl_focus_summary = QLabel("")
        self.lbl_focus_summary.setObjectName("MutedHintLabel")
        ff_layout.addWidget(self.lbl_focus_summary)
        ff_layout.addStretch(1)

        self.focus_progress = QProgressBar()
        self.focus_progress.setFixedWidth(120)
        self.focus_progress.setFixedHeight(10)
        self.focus_progress.setTextVisible(False)
        self.focus_progress.setVisible(False)
        ff_layout.addWidget(self.focus_progress)

        self.btn_focus_stop = QPushButton("停止")
        self.btn_focus_stop.setObjectName("CompactActionBtn")
        self.btn_focus_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_focus_stop.setVisible(False)
        self.btn_focus_stop.clicked.connect(self._stop_focus_batch)
        ff_layout.addWidget(self.btn_focus_stop)

        self.btn_focus_reconfig = QPushButton("⚙ 调参/重测")
        self.btn_focus_reconfig.setObjectName("CompactActionBtn")
        self.btn_focus_reconfig.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_focus_reconfig.setToolTip("调整合焦/脱焦阈值（立即生效）或切换模型重新检测")
        self.btn_focus_reconfig.clicked.connect(self.open_focus_detect_dialog)
        ff_layout.addWidget(self.btn_focus_reconfig)

        self.btn_focus_clear = QPushButton("✕ 清除")
        self.btn_focus_clear.setObjectName("CompactActionBtn")
        self.btn_focus_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_focus_clear.setToolTip("清除本次临时对焦检测结果并恢复默认边框")
        self.btn_focus_clear.clicked.connect(self._clear_focus_results)
        ff_layout.addWidget(self.btn_focus_clear)

        center_layout.addWidget(self.focus_filter_bar)

        # Species-only Tag Filter Bar (hidden outside species classification views)
        self.species_tag_bar = QFrame()
        self.species_tag_bar.setObjectName("SpeciesTagBar")
        self.species_tag_bar.setFixedHeight(38)
        self.species_tag_bar.setVisible(False)
        tag_bar_layout = QHBoxLayout(self.species_tag_bar)
        tag_bar_layout.setContentsMargins(12, 0, 12, 0)
        tag_bar_layout.setSpacing(6)

        self._tag_bar_scroll = QScrollArea()
        self._tag_bar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._tag_bar_scroll.setWidgetResizable(True)
        self._tag_bar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tag_bar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tag_bar_scroll.setObjectName("TransparentContainer")
        self._tag_chips_host = QWidget()
        self._tag_chips_host.setObjectName("TransparentContainer")
        self.species_tag_chips_layout = QHBoxLayout(self._tag_chips_host)
        self.species_tag_chips_layout.setContentsMargins(0, 4, 0, 4)
        self.species_tag_chips_layout.setSpacing(6)
        self._tag_bar_scroll.setWidget(self._tag_chips_host)
        tag_bar_layout.addWidget(self._tag_bar_scroll, 1)

        self.btn_manage_species_tags = QPushButton("⚙ 管理标签")
        self.btn_manage_species_tags.setObjectName("CompactActionBtn")
        self.btn_manage_species_tags.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_manage_species_tags.setToolTip("新增、重命名或删除自定义标签与分类（删除后同步清除图片标签）")
        self.btn_manage_species_tags.clicked.connect(self.open_tag_manager_dialog)
        tag_bar_layout.addWidget(self.btn_manage_species_tags)
        center_layout.addWidget(self.species_tag_bar)

        self.center_stack = QStackedWidget()
        self.center_stack.setObjectName("CenterContentStack")
        center_layout.addWidget(self.center_stack, 1)

        # Stack Page 0: O(1) Virtualized Grid View
        self._grid_model = PhotoGalleryModel(
            is_filmstrip=False,
            icon_provider=self._provide_virtual_card_icon,
            tooltip_provider=self._provide_virtual_card_tooltip,
            parent=self,
        )
        self._grid_model.set_show_filenames(True)
        self.grid_list = VirtualPhotoListView(self._grid_model)
        self.grid_list.setObjectName("PhotoGrid")
        self.grid_list.setViewMode(VirtualPhotoListView.ViewMode.IconMode)
        self.grid_list.setResizeMode(VirtualPhotoListView.ResizeMode.Adjust)
        self.grid_list.setMovement(VirtualPhotoListView.Movement.Static)
        self.grid_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid_list.setWordWrap(True)
        self.grid_list.setUniformItemSizes(True)
        self.grid_list.setCursor(Qt.CursorShape.ArrowCursor)
        self.grid_list.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.grid_list.viewport().setMouseTracking(True)
        self._apply_grid_metrics()
        self.grid_list.itemSelectionChanged.connect(self._on_grid_selection_changed)
        self.grid_list.itemDoubleClicked.connect(lambda _item: self._switch_center_mode(1))
        self.grid_list.viewport_rows_changed.connect(self._on_grid_viewport_rows_changed)
        self.grid_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid_list.customContextMenuRequested.connect(self._on_grid_context_menu)
        self.grid_list.viewport().installEventFilter(self)
        self._elastic_marquee_ctrl = ElasticMarqueeGridController(
            self.grid_list,
            is_burst_row=self._is_grid_row_burst_stacked,
        )
        self._grid_flip_overlay = GridFlipOverlay(self.grid_list)
        self.selection_dock = SelectionFloatingDock(self.grid_list)
        self.selection_dock.auto_species_requested.connect(self.open_auto_species_id_dialog)
        self.selection_dock.focus_detect_requested.connect(self.open_focus_detect_dialog)
        self.selection_dock.compare_requested.connect(lambda: self.open_compare_dialog(from_filmstrip=False))
        self.selection_dock.repository_requested.connect(lambda: self.open_repository_dialog())
        self.selection_dock.delete_requested.connect(self._dock_delete_selection)
        self.selection_dock.clear_selection_requested.connect(self.grid_list.clearSelection)
        self.species_scrubber = GridSpeciesScrubberOverlay(
            self.grid_list.viewport(),
            stickers=getattr(self.navigator, "_stickers", None),
            taxonomy=self.taxonomy,
        )
        self.species_scrubber.jump_to_row_requested.connect(self._jump_grid_to_species_row)
        self.grid_list.verticalScrollBar().valueChanged.connect(self._on_grid_scrollbar_moved)
        self.center_stack.addWidget(self.grid_list)
        self._center_sub_header.set_bleed_source(self.center_stack)

        # Stack Page 1: Loupe Single Preview + Virtualized Bottom Filmstrip (flush layout, zero bottom whitespace)
        loupe_page = QWidget()
        loupe_layout = QVBoxLayout(loupe_page)
        loupe_layout.setContentsMargins(0, 0, 0, 0)
        loupe_layout.setSpacing(0)

        self.loupe_widget = LoupePreviewWidget()
        self.loupe_widget.set_focus_point_style(self._focus_point_style)
        self.loupe_widget.set_focus_point_size(self._focus_point_size)
        self.loupe_widget.set_show_focus_points(self._show_focus_point)
        self.loupe_widget.set_show_focus_eval_overlay(self._focus_show_loupe_overlay)
        self.loupe_widget.back_to_grid_requested.connect(lambda: self._switch_center_mode(0))
        self.loupe_widget.prev_requested.connect(lambda: self._step_photo(-1))
        self.loupe_widget.next_requested.connect(lambda: self._step_photo(1))
        self.loupe_widget.edit_tags_requested.connect(lambda: self.open_photo_tags_dialog(from_filmstrip=True))
        self.loupe_widget.focus_points_toggled.connect(self.set_show_focus_point_enabled)
        self.loupe_widget.focus_overlay_toggled.connect(self._on_loupe_focus_overlay_toggled)
        self.loupe_widget.evaluate_current_focus_requested.connect(self._evaluate_current_loupe_photo)
        loupe_layout.addWidget(self.loupe_widget, 1)

        self._filmstrip_model = PhotoGalleryModel(
            is_filmstrip=True,
            icon_provider=self._provide_virtual_card_icon,
            tooltip_provider=self._provide_virtual_card_tooltip,
            parent=self,
        )
        self.filmstrip = VirtualPhotoListView(self._filmstrip_model)
        self.filmstrip.setObjectName("FilmstripGrid")
        self.filmstrip.setViewMode(VirtualPhotoListView.ViewMode.IconMode)
        self.filmstrip.setFlow(VirtualPhotoListView.Flow.LeftToRight)
        self.filmstrip.setWrapping(False)
        self.filmstrip.setMovement(VirtualPhotoListView.Movement.Static)
        self.filmstrip.setUniformItemSizes(True)
        self.filmstrip.setWordWrap(True)
        self.filmstrip.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.filmstrip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filmstrip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.filmstrip.setIconSize(QSize(96, 62))
        self.filmstrip.setGridSize(QSize(146, 104))
        self.filmstrip.setFixedHeight(114)
        self._filmstrip_delegate = FilmstripItemDelegate(
            self.filmstrip,
            font_point_size=7.5,
            burst_info_provider=self._filmstrip_burst_button_info,
        )
        self.filmstrip.setItemDelegate(self._filmstrip_delegate)
        self.filmstrip.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.filmstrip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.filmstrip.customContextMenuRequested.connect(self._on_filmstrip_context_menu)
        self.filmstrip.setCursor(Qt.CursorShape.ArrowCursor)
        self.filmstrip.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.filmstrip.viewport().setMouseTracking(True)
        self.filmstrip.viewport().installEventFilter(self)
        self.filmstrip.currentRowChanged.connect(self._on_filmstrip_row_changed)
        self.filmstrip.itemSelectionChanged.connect(self._on_filmstrip_selection_changed)
        self.filmstrip.viewport_rows_changed.connect(self._on_grid_viewport_rows_changed)
        loupe_layout.addWidget(self.filmstrip, 0)
        self.center_stack.addWidget(loupe_page)

        # Stack Page 2: Bird Field Guide View
        self.field_guide_view = FieldGuideView(self.catalog)
        self.field_guide_view.species_selected.connect(self._jump_to_species_photos)
        self.field_guide_view.assign_selected_photos_to_species.connect(self._batch_assign_species_from_guide)
        self.field_guide_view.grid.verticalScrollBar().valueChanged.connect(
            lambda _v: self._center_sub_header.schedule_bleed_refresh()
        )
        self.center_stack.addWidget(self.field_guide_view)
        self._hero_overlay = HeroTransitionOverlay(self.center_stack)
        self.center_stack.currentChanged.connect(lambda _idx: self._center_sub_header.schedule_bleed_refresh())

        splitter.addWidget(center_wrapper)

        # 3. Right Inspector (auto-hides when no photo is selected)
        self.inspector = InspectorPanel(self.catalog, undo_manager=self.undo_manager)
        self.inspector.setObjectName("InspectorSidebarPanel")
        self.inspector.photos_modified.connect(self._on_photos_modified)
        self.inspector.albums_modified.connect(self._on_albums_changed)
        self.inspector.open_location_manager_requested.connect(self._open_location_manager_dialog)
        self.inspector.open_checklist_manager_requested.connect(self._open_checklist_manager_dialog)
        self.inspector.edit_tags_requested.connect(
            lambda: self.open_photo_tags_dialog(from_filmstrip=(self.center_stack.currentIndex() == 1))
        )
        # Wire Loupe custom crop box <-> Inspector AI Bird ID section (strictly no right-click menu entry)
        self.inspector.ai_crop_mode_toggled.connect(self.loupe_widget.set_ai_crop_mode)
        self.inspector.ai_clear_crop_requested.connect(self.loupe_widget.clear_ai_crop_region)
        self.loupe_widget.ai_crop_region_changed.connect(
            lambda box: self.inspector.set_ai_crop_region(box, auto_identify=False)
        )
        self.loupe_widget.ai_crop_region_finished.connect(
            lambda box: self.inspector.set_ai_crop_region(box, auto_identify=True)
        )
        self.loupe_widget.exposure_boost_changed.connect(
            lambda params, sync_ai: self.inspector.set_ai_exposure_boost(params, sync_enabled=sync_ai)
        )
        self.loupe_widget.exposure_ai_identify_requested.connect(
            lambda: self.inspector.trigger_ai_identify(force_exposure_boost=True)
        )
        self.loupe_widget.set_ai_identify_available(is_birdtrace_installed(self.db_path.parent))
        self.inspector.set_session_ai_hooks(
            self._get_session_ai_result,
            self._save_manual_loupe_ai_result,
        )
        splitter.addWidget(self.inspector)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([240, 1360, 320])
        splitter.splitterMoved.connect(lambda _pos, _idx: self._adjust_grid_cell_spacing())
        self.main_splitter = splitter

    def _build_statusbar(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.lbl_status = QLabel("")
        self.lbl_status.setVisible(False)
        sb.addWidget(self.lbl_status, 1)

        self.import_progress = QProgressBar()
        self.import_progress.setFixedWidth(240)
        self.import_progress.setVisible(False)
        sb.addPermanentWidget(self.import_progress)
        sb.setVisible(False)

    def _register_shortcuts(self) -> None:
        sc_undo = QShortcut(QKeySequence.StandardKey.Undo, self)
        sc_undo.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_undo.activated.connect(self._shortcut_undo)

        QShortcut(QKeySequence("G"), self).activated.connect(lambda: self._shortcut_switch_center_mode(0))
        QShortcut(QKeySequence("E"), self).activated.connect(lambda: self._shortcut_switch_center_mode(1))
        QShortcut(QKeySequence("B"), self).activated.connect(lambda: self._shortcut_switch_center_mode(2))
        QShortcut(QKeySequence("C"), self).activated.connect(self._shortcut_compare_photos)
        QShortcut(QKeySequence("S"), self).activated.connect(self._shortcut_toggle_burst_stack)
        QShortcut(QKeySequence("L"), self).activated.connect(self._shortcut_toggle_exposure_tool)
        QShortcut(QKeySequence(Qt.Key.Key_Tab), self).activated.connect(self._shortcut_toggle_zen_mode)
        QShortcut(QKeySequence("["), self).activated.connect(self._shortcut_toggle_left_sidebar)
        QShortcut(QKeySequence("]"), self).activated.connect(self._shortcut_toggle_right_sidebar)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(lambda: self._step_photo(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(lambda: self._step_photo(1))
        sc_del = QShortcut(QKeySequence(Qt.Key.Key_Delete), self)
        sc_del.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_del.activated.connect(self._shortcut_delete_photos)
        sc_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        sc_settings.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_settings.activated.connect(self.open_settings_dialog)
        sc_cmd_palette = QShortcut(QKeySequence("Ctrl+K"), self)
        sc_cmd_palette.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_cmd_palette.activated.connect(self.open_command_palette)
        sc_ext_edit = QShortcut(QKeySequence("Ctrl+E"), self)
        sc_ext_edit.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_ext_edit.activated.connect(self._shortcut_open_external_editor)
        sc_copy_meta = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        sc_copy_meta.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_copy_meta.activated.connect(self._shortcut_copy_metadata)
        sc_paste_meta = QShortcut(QKeySequence("Ctrl+Shift+V"), self)
        sc_paste_meta.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_paste_meta.activated.connect(self._shortcut_paste_metadata)

        # #33 Async morphing state capsule on Import button + #43 Smart morphing toolbar tooltips
        self._import_btn_morph = attach_morphing_button_state(self.btn_import)
        self._smart_tooltip_ctrl = SmartMorphingTooltipController(self)
        self._smart_tooltip_ctrl.register_buttons(
            self.btn_import,
            self.btn_undo,
            self.btn_mode_grid,
            self.btn_mode_loupe,
            self.btn_mode_guide,
            self.btn_command_palette,
            self.btn_zen_mode,
            self.btn_theme_switch,
            self.btn_settings,
            self.btn_focus_detect,
            self.btn_auto_species_id,
        )

    def _refresh_undo_button_ui(self) -> None:
        cnt = self.undo_manager.count
        if cnt <= 0:
            self.btn_undo.setEnabled(False)
            self.btn_undo.setText("↶ 撤销")
            self.btn_undo.setToolTip(f"暂无可撤销操作（快捷键 Ctrl+Z，最多支持连续回溯 {MAX_UNDO_STEPS} 步）")
            return

        self.btn_undo.setEnabled(True)
        self.btn_undo.setText(f"↶ 撤销 ({cnt})")
        steps_lines = "\n".join(
            f"  {idx}. {desc}" for idx, desc in enumerate(self.undo_manager.history_descriptions(), start=1)
        )
        self.btn_undo.setToolTip(
            f"点击或按 Ctrl+Z 撤销上一步：{self.undo_manager.latest_description()}\n"
            f"当前可连续回溯 {cnt} / {MAX_UNDO_STEPS} 步：\n{steps_lines}"
        )

    def _shortcut_undo(self) -> None:
        fw = self.focusWidget()
        if isinstance(fw, QLineEdit) and fw.isUndoAvailable():
            fw.undo()
            return
        if isinstance(fw, QPlainTextEdit) and fw.document().isUndoAvailable():
            fw.undo()
            return
        self.trigger_undo()

    def trigger_undo(self) -> bool:
        """Undo the most recent catalog/photo operation (up to 10 steps)."""
        entry = self.undo_manager.undo()
        if entry is None:
            self.lbl_status.setText("当前没有可撤销的操作")
            return False

        rest = self.undo_manager.count
        msg = f"↶ 已撤销：{entry.description}（剩余可回溯 {rest}/{MAX_UNDO_STEPS} 步）"

        if entry.created_album_id is not None:
            self.inspector.refresh_completers()

        self._on_photos_modified(msg)

        # Re-select the restored photo(s) in the active grid if visible
        if entry.photo_ids and self._current_photos:
            target_set = set(entry.photo_ids)
            matched_rows = [
                idx
                for idx, p in enumerate(self._current_photos)
                if p.photo_id is not None and p.photo_id in target_set
            ]
            if matched_rows:
                self._syncing_selection = True
                self.grid_list.clearSelection()
                for r_idx in matched_rows:
                    it = self.grid_list.item(r_idx)
                    if it is not None:
                        it.setSelected(True)
                first_it = self.grid_list.item(matched_rows[0])
                if first_it is not None:
                    self.grid_list.scrollToItem(first_it)
                self.filmstrip.setCurrentRow(matched_rows[0])
                self._syncing_selection = False
                self._on_grid_selection_changed()

        if self.center_stack.currentIndex() == 2:
            self.field_guide_view.refresh()

        self.inspector._show_feedback(msg)
        return True

    def _shortcut_switch_center_mode(self, mode_idx: int) -> None:
        if self._focus_in_text_editor():
            return
        self._switch_center_mode(mode_idx)

    def _focus_in_text_editor(self) -> bool:
        fw = self.focusWidget()
        return isinstance(fw, (QLineEdit, QPlainTextEdit, QComboBox))

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_focus_batch(silent=True)
        self._focus_results.clear()
        self._session_ai_results.clear()
        if hasattr(self, "_burst_backfill_timer"):
            self._burst_backfill_timer.stop()
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        if hasattr(self, "_thumb_requeue_timer"):
            self._thumb_requeue_timer.stop()
        if hasattr(self, "_scrub_prefetch_timer"):
            self._scrub_prefetch_timer.stop()
        if getattr(self, "_scrub_worker", None) is not None:
            self._scrub_worker.cancel()
        if hasattr(self, "_grid_flip_overlay"):
            self._grid_flip_overlay.cancel()
        if hasattr(self, "_hero_overlay"):
            self._hero_overlay.cancel()
        if hasattr(self, "selection_dock"):
            self.selection_dock._timer.stop()
        if hasattr(self, "_toast"):
            self._toast._hide_timer.stop()
            self._toast._motion_timer.stop()
        if hasattr(self, "loupe_widget"):
            self.loupe_widget.release_file_handles()
        if hasattr(self, "inspector"):
            self.inspector.stop_background_workers()
        if hasattr(self, "navigator"):
            self.navigator.stop_background_workers()
        self._worker_tracker.cancel_all()
        for w in list(self._worker_tracker._active):
            w.wait(500)
        super().closeEvent(event)

    # ---------------- Four-Theme Single-Button Cycling (青瓷 / 宣纸 / 松烟 / 玄墨) ----------------

    @property
    def ui_skin(self) -> str:
        return self._ui_skin

    @property
    def ui_mode(self) -> str:
        return self._ui_mode

    @property
    def ui_theme_name(self) -> str:
        return get_theme_display_name(self._ui_skin, self._ui_mode)

    def cycle_theme(self) -> None:
        next_skin, next_mode = next_theme_pair(self._ui_skin, self._ui_mode)
        self.set_ui_theme(skin=next_skin, mode=next_mode)

    def toggle_skin(self) -> None:
        next_skin = "nordic" if self._ui_skin == "studio" else "studio"
        self.set_ui_theme(skin=next_skin, mode=self._ui_mode)

    def toggle_color_mode(self) -> None:
        next_mode = "light" if self._ui_mode == "dark" else "dark"
        self.set_ui_theme(skin=self._ui_skin, mode=next_mode)

    def set_ui_theme(self, *, skin: str | None = None, mode: str | None = None) -> None:
        new_skin, new_mode = normalize_skin_mode(skin or self._ui_skin, mode or self._ui_mode)
        self._ui_skin = new_skin
        self._ui_mode = new_mode
        self.db.set_setting("ui_skin", new_skin)
        self.db.set_setting("ui_mode", new_mode)

        apply_theme_to_app(skin=new_skin, mode=new_mode)
        apply_window_theme_chrome(self)
        clear_icon_cache()
        self._sync_theme_buttons_ui()
        self._refresh_vector_icons()

        self.lbl_logo.setPixmap(render_brand_logo_pixmap(26))
        self.loupe_widget.apply_theme()
        self.inspector.apply_theme()
        if hasattr(self, "selection_dock"):
            self.selection_dock.apply_theme()
        if hasattr(self, "species_scrubber"):
            self.species_scrubber.apply_theme()
        self.navigator.refresh()

        # Re-render ONLY visible cached cards lazily with new skin geometry / backdrop (O(1)!)
        self._placeholder_cache.clear()
        self._card_icon_cache.clear()
        self._grid_model.notify_all_icons_changed()
        self._filmstrip_model.notify_all_icons_changed()

        if self.center_stack.currentIndex() == 2 or self.field_guide_view.grid.count() > 0:
            self.field_guide_view.refresh()

        if hasattr(self, "_top_header_bar"):
            self._top_header_bar.update()
        if hasattr(self, "_mode_capsule"):
            self._mode_capsule.update()
        if hasattr(self, "_center_sub_header"):
            self._center_sub_header.clear_bleed_cache()
            self._center_sub_header.schedule_bleed_refresh()

        theme_lbl = get_theme_display_name(new_skin, new_mode)
        self._notify_toast(f"已切换主题：{theme_lbl}")

    def set_ui_style_preset(self, preset_key: str) -> None:
        """Switch UI surface style preset ('classic' | 'softo' | macOS-only 'liquid_glass') live and persist."""
        key = (preset_key or "classic").strip().lower()
        if key == "liquid_glass" and not _liquid_glass.is_liquid_glass_supported():
            key = "softo"
        profile = UI_STYLE_PRESETS.get(key, CLASSIC_STYLE_PROFILE)
        save_ui_style_profile(profile, data_dir=self.db_path.parent)
        set_active_ui_style(profile)
        apply_theme_to_app(skin=self._ui_skin, mode=self._ui_mode, style_profile=profile)
        apply_window_theme_chrome(self)
        clear_icon_cache()
        self._sync_theme_buttons_ui()
        self._refresh_vector_icons()
        self.lbl_logo.setPixmap(render_brand_logo_pixmap(26))
        self.loupe_widget.apply_theme()
        self.inspector.apply_theme()
        if hasattr(self, "selection_dock"):
            self.selection_dock.apply_theme()
        if hasattr(self, "species_scrubber"):
            self.species_scrubber.apply_theme()
        self.navigator.refresh()
        self._placeholder_cache.clear()
        self._card_icon_cache.clear()
        self._grid_model.notify_all_icons_changed()
        self._filmstrip_model.notify_all_icons_changed()
        if self.center_stack.currentIndex() == 2 or self.field_guide_view.grid.count() > 0:
            self.field_guide_view.refresh()
        if hasattr(self, "_top_header_bar"):
            self._top_header_bar.update()
        if hasattr(self, "_mode_capsule"):
            self._mode_capsule.update()
        if hasattr(self, "_center_sub_header"):
            self._center_sub_header.clear_bleed_cache()
            self._center_sub_header.schedule_bleed_refresh()
        self._notify_toast(f"✓ 已切换界面材质：{profile.display_name}")

    def _refresh_vector_icons(self) -> None:
        """Apply crisp theme-tinted 1.5px vector SVG icons across header, toolbox, and subheader."""
        tok = get_active_theme()
        fg = tok.text_primary
        muted = tok.text_secondary
        on_pri = tok.on_primary

        self.btn_import.setIcon(get_svg_icon("import_folder", color=on_pri, size=15))
        self.btn_toolbox.setIcon(get_svg_icon("toolbox", color=fg, size=15))
        self.btn_undo.setIcon(get_svg_icon("undo", color=fg, size=14))
        self.btn_mode_grid.setIcon(get_svg_icon("grid", color=fg, size=14))
        self.btn_mode_loupe.setIcon(get_svg_icon("loupe", color=fg, size=14))
        self.btn_mode_guide.setIcon(get_svg_icon("book", color=fg, size=14))
        self.btn_zen_mode.setIcon(get_svg_icon("sidebar_toggle", color=fg, size=15))
        self.btn_theme_switch.setIcon(get_svg_icon("theme", color=fg, size=14))
        self.btn_settings.setIcon(get_svg_icon("settings", color=fg, size=15))
        if hasattr(self, "btn_command_palette"):
            self.btn_command_palette.setIcon(get_svg_icon("command", color=muted, size=13))

        if hasattr(self, "btn_manage_species_tags"):
            self.btn_manage_species_tags.setIcon(get_svg_icon("sliders", color=fg, size=13))

        # Toolbox menu actions
        self.act_locations.setIcon(get_svg_icon("map_pin", color=fg, size=15))
        self.act_checklists.setIcon(get_svg_icon("checklist", color=fg, size=15))
        self.act_birding_record_export.setIcon(get_svg_icon("export", color=fg, size=15))
        self.act_compare_photos.setIcon(get_svg_icon("compare", color=fg, size=15))
        self.act_manage_tags.setIcon(get_svg_icon("tag", color=fg, size=15))
        self.act_repository.setIcon(get_svg_icon("archive", color=fg, size=15))
        self.menu_create_export.setIcon(get_svg_icon("palette", color=fg, size=15))
        self.act_footprint_report.setIcon(get_svg_icon("footprint", color=fg, size=15))
        self.act_watermark_export.setIcon(get_svg_icon("frame", color=fg, size=15))
        if hasattr(self, "act_stealth_share"):
            self.act_stealth_share.setIcon(get_svg_icon("shield", color=fg, size=15))
        if hasattr(self, "act_sync_edited"):
            self.act_sync_edited.setIcon(get_svg_icon("external_edit", color=fg, size=15))
        self.act_export.setIcon(get_svg_icon("archive", color=fg, size=15))
        self.act_settings.setIcon(get_svg_icon("settings", color=fg, size=15))
        self.act_ui_studio.setIcon(get_svg_icon("palette", color=fg, size=15))
        self.act_welcome_guide.setIcon(get_svg_icon("guide", color=fg, size=15))

    def _notify_toast(self, message: str, duration_ms: int = 2400) -> None:
        self.lbl_status.setText(message)
        if hasattr(self, "_toast"):
            self._toast.show_message(message, duration_ms=duration_ms)
            self._sync_toast_dock_clearance()

    def _sync_toast_dock_clearance(self) -> None:
        """Lift floating toast slightly above the multi-select dock so they never collide."""
        if not hasattr(self, "_toast") or not self._toast.isVisible():
            return
        if hasattr(self, "selection_dock") and self.selection_dock._target_visible and self.center_stack.currentIndex() == 0:
            self._toast.reposition()
            self._toast.move(self._toast.x(), max(60, self._toast.y() - 56))

    def _shortcut_toggle_zen_mode(self) -> None:
        if self._focus_in_text_editor():
            return
        self.toggle_zen_mode()

    def _shortcut_toggle_left_sidebar(self) -> None:
        if self._focus_in_text_editor():
            return
        self.navigator.setVisible(not self.navigator.isVisible())
        self._zen_mode_active = (not self.navigator.isVisible()) and (not self.inspector.isVisible())
        self.btn_zen_mode.setChecked(self._zen_mode_active)
        QTimer.singleShot(0, self._adjust_grid_cell_spacing)

    def _shortcut_toggle_right_sidebar(self) -> None:
        if self._focus_in_text_editor():
            return
        self.inspector.setVisible(not self.inspector.isVisible())
        self._zen_mode_active = (not self.navigator.isVisible()) and (not self.inspector.isVisible())
        self.btn_zen_mode.setChecked(self._zen_mode_active)
        QTimer.singleShot(0, self._adjust_grid_cell_spacing)

    def toggle_zen_mode(self) -> None:
        """Collapse or restore both sidebars simultaneously for distraction-free gallery viewing (Tab)."""
        if not self._zen_mode_active:
            self._saved_sidebar_visibility = (self.navigator.isVisible(), self.inspector.isVisible())
            self.navigator.setVisible(False)
            self.inspector.setVisible(False)
            self._zen_mode_active = True
            self.btn_zen_mode.setChecked(True)
            self._notify_toast("已进入沉浸赏图模式（按 Tab 恢复侧栏）", duration_ms=1800)
        else:
            left_v, right_v = self._saved_sidebar_visibility
            self.navigator.setVisible(True if not (left_v or right_v) else left_v)
            self.inspector.setVisible(True if not (left_v or right_v) else right_v)
            self._zen_mode_active = False
            self.btn_zen_mode.setChecked(False)
            self._notify_toast("已恢复左右侧栏", duration_ms=1500)
        QTimer.singleShot(0, self._adjust_grid_cell_spacing)

    def _sync_theme_buttons_ui(self) -> None:
        cur_name = get_theme_display_name(self._ui_skin, self._ui_mode)
        next_skin, next_mode = next_theme_pair(self._ui_skin, self._ui_mode)
        next_name = get_theme_display_name(next_skin, next_mode)

        self.btn_theme_switch.setText(cur_name)
        self.btn_theme_switch.setProperty("activeSkin", "true" if self._ui_mode == "light" else "false")
        self.btn_theme_switch.setToolTip(
            f"当前主题：{cur_name}（点击切换为「{next_name}」· 循环顺序：青瓷 → 宣纸 → 松烟 → 玄墨）"
        )
        st = self.btn_theme_switch.style()
        if st is not None:
            st.unpolish(self.btn_theme_switch)
            st.polish(self.btn_theme_switch)
        self.btn_theme_switch.update()

    # ---------------- Data Refresh & View Modes ----------------

    def refresh_all(self) -> None:
        self.navigator.refresh()
        self.inspector.refresh_completers()
        self._reload_grid()
        if self.center_stack.currentIndex() == 2:
            self.field_guide_view.refresh()

    def _switch_center_mode(
        self,
        mode_idx: int,
        *,
        preserve_guide_state: dict[str, object] | None = None,
        animate_hero: bool = True,
    ) -> None:
        prev_mode = self.center_stack.currentIndex()
        can_hero = (
            animate_hero
            and self._hero_transition_enabled
            and prev_mode != mode_idx
            and self.isVisible()
            and hasattr(self, "_hero_overlay")
        )
        grid_to_loupe_hero: tuple[QRect, QPixmap, PhotoRecord] | None = None
        loupe_to_grid_hero: tuple[QRect, QPixmap, PhotoRecord | None] | None = None

        if can_hero and prev_mode == 0 and mode_idx == 1:
            grid_to_loupe_hero = self._capture_selected_grid_hero()
        elif can_hero and prev_mode == 1 and mode_idx == 0:
            loupe_to_grid_hero = self._capture_current_loupe_hero()

        self.center_stack.setCurrentIndex(mode_idx)
        self.btn_mode_grid.setChecked(mode_idx == 0)
        self.btn_mode_loupe.setChecked(mode_idx == 1)
        self.btn_mode_guide.setChecked(mode_idx == 2)

        if mode_idx == 1:
            if grid_to_loupe_hero is not None:
                self.loupe_widget.set_transition_deferral(True)
            self._filmstrip_model.notify_all_icons_changed()
            self._refresh_loupe_from_selection()
            # If opening a sole missing photo auto-cleaned it and switched back to Grid, stop here!
            if self.center_stack.currentIndex() != mode_idx:
                self.loupe_widget.set_transition_deferral(False)
                return
            self.btn_back_to_guide.setVisible(self._field_guide_return_state is not None)
        elif mode_idx == 2:
            self.btn_back_to_guide.setVisible(False)
            std_lbl = "郑四版" if self._taxonomy_standard == TAXONOMY_STANDARD_ZHENG4 else "AviList"
            self.lbl_view_header.setText(f"📖 鸟种图鉴（{std_lbl} · 点亮模式）")
            if preserve_guide_state is not None:
                self.field_guide_view.refresh(preserve_scroll=False)
                self.field_guide_view.restore_view_state(preserve_guide_state)
            else:
                self.field_guide_view.refresh(preserve_scroll=True)
        else:
            self.lbl_view_header.setText(self._current_view_title)
            self.btn_back_to_guide.setVisible(self._field_guide_return_state is not None)
        active_mode = self.center_stack.currentIndex()
        if active_mode != 1:
            self.loupe_widget.set_ai_crop_mode(False)
        self.inspector.set_loupe_mode(active_mode == 1)
        self._sync_species_tag_bar_visibility()
        self._sync_focus_ui_visibility()
        self._sync_selection_dock()

        if grid_to_loupe_hero is not None:
            start_rect, pm, photo = grid_to_loupe_hero
            end_rect = self._compute_loupe_target_rect(photo, pm)
            if end_rect is not None:
                started = self._hero_overlay.start_morph(
                    pm,
                    start_rect,
                    end_rect,
                    start_radius=10.0,
                    end_radius=3.0,
                    duration_ms=205,
                    solid_backdrop=True,
                    landing_pulse=False,
                    on_finished=lambda: self.loupe_widget.set_transition_deferral(False),
                )
                if not started:
                    self.loupe_widget.set_transition_deferral(False)
            else:
                self.loupe_widget.set_transition_deferral(False)
        elif loupe_to_grid_hero is not None:
            start_rect, pm, photo = loupe_to_grid_hero
            end_rect = self._locate_grid_card_rect_for_photo(photo)
            if end_rect is not None:
                self._hero_overlay.start_morph(
                    pm,
                    start_rect,
                    end_rect,
                    start_radius=3.0,
                    end_radius=10.0,
                    duration_ms=205,
                    solid_backdrop=False,
                    landing_pulse=True,
                )

    def _on_nav_filter_selected(self, query: FilterQuery, title: str) -> None:
        self._disk_preview_mode = False
        self._field_guide_return_state = None
        self._field_guide_return_species = ""
        self.btn_back_to_guide.setVisible(False)
        self._base_query = query
        self._current_view_title = title
        self._active_tag_filters = []
        self._filter_untagged_only = False
        if self.center_stack.currentIndex() == 2:
            self._switch_center_mode(0, animate_hero=False)
        self._reload_grid()

    def _jump_to_species_photos(self, species_cn: str) -> None:
        guide_hero = None
        if self._hero_transition_enabled and self.center_stack.currentIndex() == 2 and self.isVisible():
            guide_hero = self.field_guide_view.get_species_card_hero_snapshot(species_cn, self.center_stack)
        self._field_guide_return_state = self.field_guide_view.capture_view_state()
        self._field_guide_return_species = species_cn
        self._disk_preview_mode = False
        aliases = self.taxonomy.aliases_for_cn(species_cn)
        self._base_query = FilterQuery(exact_species_cn=species_cn, exact_species_aliases=aliases)
        self._current_view_title = f"鸟种：{species_cn}"
        self._active_tag_filters = []
        self._filter_untagged_only = False
        self._switch_center_mode(0, animate_hero=False)
        self._reload_grid()
        if guide_hero is not None and self._current_photos:
            start_rect, pm = guide_hero
            end_rect = self._locate_grid_card_rect_for_photo(self._current_photos[0])
            if end_rect is not None:
                self._hero_overlay.start_morph(
                    pm,
                    start_rect,
                    end_rect,
                    start_radius=12.0,
                    end_radius=10.0,
                    duration_ms=215,
                    scrim_alpha=0.22,
                    landing_pulse=True,
                )

    def _return_to_field_guide(self) -> None:
        saved = self._field_guide_return_state
        target_species = self._field_guide_return_species
        source_hero = None
        if self._hero_transition_enabled and self.isVisible():
            cur_mode = self.center_stack.currentIndex()
            if cur_mode == 0:
                cap = self._capture_selected_grid_hero(fallback_first=True)
                if cap is not None:
                    source_hero = (cap[0], cap[1])
            elif cur_mode == 1:
                cap = self._capture_current_loupe_hero()
                if cap is not None:
                    source_hero = (cap[0], cap[1])
        self._field_guide_return_state = None
        self._field_guide_return_species = ""
        self.btn_back_to_guide.setVisible(False)
        self._switch_center_mode(2, preserve_guide_state=saved, animate_hero=False)
        if source_hero is not None and target_species:
            start_rect, pm = source_hero

            def _launch_return_morph() -> None:
                if self.center_stack.currentIndex() != 2 or not self.isVisible():
                    return
                dst = self.field_guide_view.get_species_card_hero_snapshot(target_species, self.center_stack)
                if dst is not None:
                    self._hero_overlay.start_morph(
                        pm,
                        start_rect,
                        dst[0],
                        start_radius=10.0,
                        end_radius=12.0,
                        duration_ms=210,
                        scrim_alpha=0.20,
                        landing_pulse=True,
                    )

            QTimer.singleShot(16, _launch_return_morph)

    def _batch_assign_species_from_guide(self, species_cn: str) -> None:
        selected = self._get_selected_photos()
        ids = self.catalog.ensure_indexed(selected)
        if not ids:
            QMessageBox.information(self, "未选中照片", "请先在网格视图中选中需要归类的照片，再右键图鉴卡片归入。")
            return
        with self.undo_manager.record(ids, f"图鉴归类「{species_cn}」"):
            self.catalog.assign_species(ids, species_cn)
        self._on_photos_modified(f"✓ 已将 {len(ids)} 张照片归入鸟种「{species_cn}」！")
        if self.center_stack.currentIndex() == 2:
            self.field_guide_view.refresh()

    def _adjust_grid_cell_spacing(self) -> None:
        """Distribute photo grid cell widths evenly so cards fill the center viewport without dead right-side gaps."""
        if not hasattr(self, "grid_list"):
            return
        s = self._thumb_size
        base_w = s + 18
        cell_h = s + 42
        vp_w = self.grid_list.viewport().width()
        if vp_w >= base_w + 16:
            usable = vp_w - 12
            cols = max(1, usable // base_w)
            cell_w = max(base_w, usable // cols)
        else:
            cell_w = base_w
        self.grid_list.setGridSize(QSize(cell_w, cell_h))
        if hasattr(self, "selection_dock"):
            self.selection_dock.reposition()
        if hasattr(self, "species_scrubber"):
            self.species_scrubber.reposition()

    def _apply_grid_metrics(self) -> None:
        s = self._thumb_size
        self.grid_list.setIconSize(QSize(s, s))
        self._adjust_grid_cell_spacing()

    def _on_thumb_size_changed(self, value: int) -> None:
        self._thumb_size = value
        self._placeholder_cache.clear()
        self._card_icon_cache.clear()
        self._apply_grid_metrics()
        self._populate_grid_items(preserve_selection=True)

    def _cancel_active_view_workers(self) -> None:
        if self._active_scan_worker is not None:
            self._active_scan_worker.cancel()
            self._active_scan_worker = None
        if self._active_grid_loader is not None:
            self._active_grid_loader.cancel()
            self._active_grid_loader = None
        self._grid_is_streaming = False
        self._grid_loading_total = 0
        if self._active_thumb_worker is not None:
            self._active_thumb_worker.cancel()
            self._active_thumb_worker = None
        if hasattr(self, "_thumb_requeue_timer"):
            self._thumb_requeue_timer.stop()
        self._thumb_requeue_pending.clear()
        self._failed_thumb_paths.clear()

    def _cancel_and_wait_view_workers(self, timeout_ms: int = 800) -> None:
        """Cancel and wait ONLY for view/thumbnail/preview file readers, preserving background import/backfill."""
        targets = []
        for attr in ("_active_scan_worker", "_active_grid_loader", "_active_thumb_worker", "_scrub_worker"):
            w = getattr(self, attr, None)
            if w is not None:
                targets.append(w)
        for w in list(self._worker_tracker._active):
            if isinstance(w, (ThumbnailStreamWorker, DiskFolderScanWorker, LibraryGridLoadWorker)):
                if w not in targets:
                    targets.append(w)
        self._cancel_active_view_workers()
        if getattr(self, "_scrub_worker", None) is not None:
            self._scrub_worker.cancel()
        for w in targets:
            try:
                if hasattr(w, "cancel"):
                    w.cancel()
                w.wait(timeout_ms)
            except RuntimeError:
                pass

    def _get_cached_qimage(self, key: tuple[str, int]) -> QImage | None:
        img = self._qimage_cache.get(key)
        if img is not None:
            self._qimage_cache.move_to_end(key)
        return img

    def _put_cached_qimage(self, key: tuple[str, int], qimg: QImage) -> None:
        cache = self._qimage_cache
        cache[key] = qimg
        cache.move_to_end(key)
        while len(cache) > self._QIMAGE_CACHE_MAX:
            cache.popitem(last=False)

    def _get_cached_card_icon(self, key: tuple) -> QIcon | None:
        icon = self._card_icon_cache.get(key)
        if icon is not None:
            self._card_icon_cache.move_to_end(key)
        return icon

    def _put_cached_card_icon(self, key: tuple, icon: QIcon) -> None:
        cache = self._card_icon_cache
        cache[key] = icon
        cache.move_to_end(key)
        while len(cache) > self._CARD_ICON_CACHE_MAX:
            cache.popitem(last=False)

    def _on_search_text_changed(self, text: str) -> None:
        if not text.strip():
            self._search_debounce_timer.start(80)
        else:
            self._search_debounce_timer.start(200)

    def _on_search_return_pressed(self) -> None:
        self._search_debounce_timer.stop()
        self._reload_grid()

    def _apply_photo_stacks(self, raw_records: list[PhotoRecord]) -> tuple[int, int]:
        """Apply Burst stacking to *raw_records* (JPG+RAW pair stacking removed).

        Returns (pair_count=0, burst_group_count).
        """
        stacks, pair_count, burst_count = build_gallery_stacks(
            raw_records,
            stack_jpg_raw=False,
            stack_bursts=self._stack_bursts,
            burst_gap_ms=self._burst_gap_ms,
            expanded_stack_ids=self._expanded_burst_ids,
        )
        if hasattr(self, "combo_sort") and str(self.combo_sort.currentData() or "") == "species_taxonomy":
            primary_to_stack = {st.primary.file_path: st for st in stacks}
            sorted_primaries = sort_photos_by_species_taxonomy(
                [st.primary for st in stacks],
                self.taxonomy,
                rank_maps=self._taxonomy_rank_maps,
            )
            stacks = [primary_to_stack[p.file_path] for p in sorted_primaries]
        self._current_stacks = stacks
        self._current_photos = [st.primary for st in self._current_stacks]
        self._stack_by_primary_path = {st.primary.file_path: st for st in self._current_stacks}
        self._photo_row_by_path = {p.file_path: i for i, p in enumerate(self._current_photos)}
        return pair_count, burst_count

    def _format_view_count_text(
        self,
        display_count: int,
        raw_count: int,
        pair_count: int,
        burst_count: int,
    ) -> str:
        details: list[str] = []
        if burst_count > 0:
            details.append(f"{burst_count} 组连拍")
        if details:
            return f"共 {display_count} 项（含 {'、'.join(details)}，合计 {raw_count} 张）"
        return f"共 {display_count} 张照片"

    def is_stack_bursts_enabled(self) -> bool:
        return self._stack_bursts

    def burst_gap_ms(self) -> int:
        return self._burst_gap_ms

    def set_stack_bursts_enabled(self, enabled: bool) -> None:
        """Toggle burst photo stacking (camera-native BurstUUID + sequence + time gap) and persist."""
        self._stack_bursts = bool(enabled)
        self.db.set_setting(STACK_BURST_SETTING_KEY, "1" if self._stack_bursts else "0")
        if not self._stack_bursts:
            self._expanded_burst_ids.clear()
        else:
            self._maybe_start_burst_backfill()
        self._placeholder_cache.clear()
        self._reload_grid()
        self._notify_toast(
            "已开启连拍照片堆叠" if self._stack_bursts else "已关闭连拍照片堆叠",
            duration_ms=1600,
        )

    def set_burst_gap_ms(self, gap_ms: int) -> None:
        """Update fallback burst time-gap threshold (milliseconds) and refresh gallery stacks."""
        clamped = max(300, min(5000, int(gap_ms)))
        if clamped == self._burst_gap_ms:
            return
        self._burst_gap_ms = clamped
        self.db.set_setting(STACK_BURST_GAP_MS_SETTING_KEY, str(clamped))
        if self._stack_bursts:
            self._placeholder_cache.clear()
            self._reload_grid()

    def create_settings_dialog(self) -> SettingsDialog:
        """Build a SettingsDialog bound to live MainWindow preference callbacks."""
        cur_prof = get_active_ui_style()
        cur_preset = "liquid_glass" if _liquid_glass.is_liquid_glass_active(cur_prof) else (
            "softo" if cur_prof.preset_id == "liquid_glass" else cur_prof.preset_id
        )
        return SettingsDialog(
            self,
            db=self.db,
            stack_bursts=self._stack_bursts,
            burst_gap_ms=self._burst_gap_ms,
            ui_skin=self._ui_skin,
            ui_mode=self._ui_mode,
            ui_style_preset=cur_preset,
            taxonomy_standard=self._taxonomy_standard,
            show_focus_point=self._show_focus_point,
            focus_point_style=self._focus_point_style,
            focus_point_size=self._focus_point_size,
            auto_check_updates=self._auto_check_updates,
            skipped_update_tag=self.db.get_setting(UPDATE_SKIPPED_TAG_KEY, ""),
            ai_model_data_dir=self.db_path.parent,
            on_toggle_bursts=self.set_stack_bursts_enabled,
            on_change_burst_gap_ms=self.set_burst_gap_ms,
            on_rescan_burst_meta=lambda: self.start_burst_metadata_backfill(interactive=True),
            on_select_theme=lambda skin, mode: self.set_ui_theme(skin=skin, mode=mode),
            on_select_ui_style_preset=self.set_ui_style_preset,
            on_select_taxonomy_standard=self.set_taxonomy_display_standard,
            on_toggle_show_focus_point=self.set_show_focus_point_enabled,
            on_select_focus_point_style=self.set_focus_point_style,
            on_select_focus_point_size=self.set_focus_point_size,
            on_toggle_auto_check_updates=self.set_auto_check_updates_enabled,
            on_clear_skipped_update=self.clear_skipped_update_version,
            on_update_check_result=lambda res: self.handle_update_check_result(
                res, silent=False, prompt_user=True
            ),
            on_ai_model_changed=self._on_ai_model_changed,
        )

    def set_show_focus_point_enabled(self, enabled: bool) -> None:
        """Toggle camera AF focus-point overlay in the Loupe viewer and persist to DB settings."""
        self._show_focus_point = bool(enabled)
        self.db.set_setting(SHOW_FOCUS_POINT_SETTING_KEY, "1" if self._show_focus_point else "0")
        self.loupe_widget.set_show_focus_points(self._show_focus_point)
        self._notify_toast(
            "✓ 已开启查看界面相机对焦点显示" if self._show_focus_point else "已关闭查看界面相机对焦点显示",
            duration_ms=1600,
        )

    def set_focus_point_style(self, style: str) -> None:
        """Switch Loupe AF focus-box style ('auto' / 'sony' / 'nikon' / 'canon')."""
        norm = normalize_focus_point_style(style)
        self._focus_point_style = norm
        self.db.set_setting(FOCUS_POINT_STYLE_SETTING_KEY, norm)
        self.loupe_widget.set_focus_point_style(norm)

    def set_focus_point_size(self, size: str) -> None:
        """Switch Loupe AF focus-box size ('small' / 'medium' / 'large')."""
        norm = normalize_focus_point_size(size)
        self._focus_point_size = norm
        self.db.set_setting(FOCUS_POINT_SIZE_SETTING_KEY, norm)
        self.loupe_widget.set_focus_point_size(norm)

    def set_taxonomy_display_standard(self, standard: str) -> None:
        """Switch bird species naming standard ('avilist' vs 'zheng4') across Field Guide, Sidebar, Grid & Inspector."""
        from bird_gallery.birdtrace_ai import clear_cached_classifier

        norm = normalize_taxonomy_standard(standard)
        self._taxonomy_standard = norm
        self.db.set_setting(TAXONOMY_STANDARD_SETTING_KEY, norm)
        self.taxonomy.set_display_standard(norm)
        clear_cached_classifier()

        # Update view header if currently viewing a specific species or Field Guide
        if self._base_query.exact_species_cn:
            new_sp = self.taxonomy.display_name_for(self._base_query.exact_species_cn)
            self._base_query = replace(
                self._base_query,
                exact_species_cn=new_sp,
                exact_species_aliases=self.taxonomy.aliases_for_cn(new_sp),
            )
            if not self._disk_preview_mode:
                self._current_view_title = f"鸟种：{new_sp}"
        std_lbl = "郑四版" if norm == TAXONOMY_STANDARD_ZHENG4 else "AviList"
        if self.center_stack.currentIndex() == 2:
            self.lbl_view_header.setText(f"📖 鸟种图鉴（{std_lbl} · 点亮模式）")
        elif not self._disk_preview_mode:
            self.lbl_view_header.setText(self._current_view_title)

        # Synchronously refresh Field Guide, Regional Map, Left Sidebar Tree, Grid Cards & Right Inspector
        self.field_guide_view.invalidate_cache()
        self.field_guide_view.refresh(preserve_scroll=True)
        self.navigator.refresh()
        self._card_icon_cache.clear()
        self._placeholder_cache.clear()
        self._grid_model.notify_all_icons_changed()
        self.inspector.refresh_completers()
        self.inspector.set_selected_photos(self._get_selected_photos())
        self._notify_toast(f"✓ 已切换鸟种显示名录：{std_lbl}")

    def _on_ai_model_changed(self) -> None:
        installed = self.inspector.refresh_ai_model_availability()
        self.loupe_widget.set_ai_identify_available(installed)
        if not installed:
            self.loupe_widget.set_ai_crop_mode(False)
            self.loupe_widget.clear_ai_crop_region()

    def open_settings_dialog(self) -> None:
        """Open the unified Preferences / Settings studio dialog."""
        dlg = self.create_settings_dialog()
        dlg.exec()

    def open_ui_studio_dialog(self) -> None:
        """Open the live UI Widget Showcase & Tuner and hot-apply changes to the running app."""
        from bird_gallery.gui.ui_studio import UIStyleStudioWindow

        def _on_applied(profile, skin: str, mode: str) -> None:
            set_active_ui_style(profile)
            self.set_ui_theme(skin=skin, mode=mode)
            self._notify_toast(f"✓ 已应用 UI 控件风格：{profile.display_name}")

        dlg = UIStyleStudioWindow(
            self,
            target_dir=self.db_path.parent,
            initial_skin=self._ui_skin,
            initial_mode=self._ui_mode,
            on_applied=_on_applied,
        )
        dlg.exec()

    def _filmstrip_burst_button_info(self, row: int) -> tuple[str, bool, bool] | None:
        """Return (label, is_collapsed, is_expanded) for the clickable burst pill on Loupe filmstrip row *row*."""
        if not (0 <= row < len(self._current_photos)):
            return None
        photo = self._current_photos[row]
        st = self._stack_by_primary_path.get(photo.file_path)
        if st is None and 0 <= row < len(self._current_stacks):
            st = self._current_stacks[row]
        if st is None or not st.is_in_burst_group:
            return None
        if st.is_burst_stack:
            return (f"展开 {st.burst_count}", True, False)
        if st.is_expanded and st.burst_count > 1:
            return (f"收起 {st.burst_index}/{st.burst_count}", False, True)
        return None

    def toggle_burst_stack_expanded(
        self,
        stack_id: str,
        *,
        anchor_row: int | None = None,
        from_filmstrip: bool = False,
    ) -> None:
        """Expand or collapse a single burst stack in-place without losing scroll position or target card."""
        if not stack_id:
            return
        in_grid_view = self.center_stack.currentIndex() == 0
        flip_before = (
            self._grid_flip_overlay.capture_visible_snapshot(self._current_photos)
            if (in_grid_view and hasattr(self, "_grid_flip_overlay"))
            else {}
        )
        saved_scroll_y = self.grid_list.verticalScrollBar().value()
        anchor_path: str | None = None
        anchor_viewport_y: int | None = None
        film_anchor_viewport_x: int | None = None

        # Locate the target card before toggling so we can keep it pinned at the exact same screen position
        resolved_row = anchor_row
        if resolved_row is None or not (0 <= resolved_row < len(self._current_photos)):
            for i, p in enumerate(self._current_photos):
                st = self._stack_by_primary_path.get(p.file_path)
                if st is not None and st.stack_id == stack_id:
                    resolved_row = i
                    break

        if resolved_row is not None and 0 <= resolved_row < len(self._current_photos):
            cur_st = self._stack_by_primary_path.get(self._current_photos[resolved_row].file_path)
            if cur_st is not None:
                # When collapsing an expanded burst, anchor on the stack's cover frame so it remains visible
                if stack_id in self._expanded_burst_ids and cur_st.frames:
                    cover_fr = cur_st._cover_frame()
                    anchor_path = cover_fr.primary.file_path if cover_fr is not None else cur_st.primary.file_path
                else:
                    anchor_path = cur_st.primary.file_path
            else:
                anchor_path = self._current_photos[resolved_row].file_path
            it = self.grid_list.item(resolved_row)
            if it is not None:
                anchor_viewport_y = self.grid_list.visualItemRect(it).y()
            if from_filmstrip or self.center_stack.currentIndex() == 1:
                fit = self.filmstrip.item(resolved_row)
                if fit is not None:
                    film_anchor_viewport_x = self.filmstrip.visualItemRect(fit).x()

        if stack_id in self._expanded_burst_ids:
            self._expanded_burst_ids.remove(stack_id)
            state_msg = "已收起连拍堆叠"
        else:
            self._expanded_burst_ids.add(stack_id)
            state_msg = "已展开连拍堆叠（按 S 或点击卡片右上角按钮可收起）"

        sel_paths = {anchor_path} if anchor_path else None
        if self._disk_preview_mode and self._raw_disk_records:
            self._rebuild_disk_preview_from_cache(
                explicit_selected_paths=sel_paths,
                restore_scroll_y=saved_scroll_y,
                anchor_path=anchor_path,
                anchor_viewport_y=anchor_viewport_y,
            )
        elif (not self._disk_preview_mode) and self._last_unfiltered_records and (not self._grid_is_streaming):
            self._rebuild_library_grid_from_cache(
                explicit_selected_paths=sel_paths,
                restore_scroll_y=saved_scroll_y,
                anchor_path=anchor_path,
                anchor_viewport_y=anchor_viewport_y,
            )
        else:
            self._reload_grid(
                explicit_selected_paths=sel_paths,
                restore_scroll_y=saved_scroll_y,
                anchor_path=anchor_path,
                anchor_viewport_y=anchor_viewport_y,
            )

        if in_grid_view and flip_before and hasattr(self, "_grid_flip_overlay"):
            self._grid_flip_overlay.play_reflow(
                self._current_photos,
                flip_before,
                spawn_from_path=anchor_path,
            )

        # Keep Loupe bottom filmstrip horizontally anchored on the clicked stack card
        if (from_filmstrip or self.center_stack.currentIndex() == 1) and anchor_path:
            new_row = next(
                (i for i, p in enumerate(self._current_photos) if p.file_path == anchor_path),
                -1,
            )
            if new_row >= 0:
                self.filmstrip.doItemsLayout()
                self._syncing_selection = True
                try:
                    self.filmstrip.setCurrentRow(new_row)
                    self.filmstrip.select_rows_batch([new_row], clear_first=True)
                    if film_anchor_viewport_x is not None:
                        fit_new = self.filmstrip.item(new_row)
                        if fit_new is not None:
                            fsb = self.filmstrip.horizontalScrollBar()
                            cur_x = self.filmstrip.visualItemRect(fit_new).x()
                            doc_x = cur_x + fsb.value()
                            fsb.setValue(max(0, min(doc_x - film_anchor_viewport_x, fsb.maximum())))
                finally:
                    self._syncing_selection = False
                if self.center_stack.currentIndex() == 1:
                    self.loupe_widget.display_photo_record(self._current_photos[new_row])

        if hasattr(self, "lbl_status"):
            self.lbl_status.setText(state_msg)

    def _shortcut_toggle_burst_stack(self) -> None:
        if self._focus_in_text_editor():
            return
        if self.center_stack.currentIndex() not in (0, 1):
            return
        primaries = self._get_selected_primaries(from_filmstrip=(self.center_stack.currentIndex() == 1))
        if not primaries:
            return
        saved_scroll_y = self.grid_list.verticalScrollBar().value()
        anchor_path: str | None = primaries[0].file_path
        anchor_viewport_y: int | None = None
        try:
            a_row = self._current_photos.index(primaries[0])
            it = self.grid_list.item(a_row)
            if it is not None:
                anchor_viewport_y = self.grid_list.visualItemRect(it).y()
        except ValueError:
            pass

        toggled_any = False
        seen_sids: set[str] = set()
        for p in primaries:
            st = self._stack_by_primary_path.get(p.file_path)
            if st is not None and st.is_in_burst_group and st.stack_id not in seen_sids:
                seen_sids.add(st.stack_id)
                if st.stack_id in self._expanded_burst_ids:
                    self._expanded_burst_ids.remove(st.stack_id)
                    if p.file_path == anchor_path and st.frames:
                        cover_fr = st._cover_frame()
                        if cover_fr is not None:
                            anchor_path = cover_fr.primary.file_path
                else:
                    self._expanded_burst_ids.add(st.stack_id)
                toggled_any = True
        if toggled_any:
            sel_paths = {anchor_path} if anchor_path else None
            if self._disk_preview_mode and self._raw_disk_records:
                self._rebuild_disk_preview_from_cache(
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                    anchor_path=anchor_path,
                    anchor_viewport_y=anchor_viewport_y,
                )
            elif self._last_unfiltered_records and not self._grid_is_streaming:
                self._rebuild_library_grid_from_cache(
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                    anchor_path=anchor_path,
                    anchor_viewport_y=anchor_viewport_y,
                )
            else:
                self._reload_grid(
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                    anchor_path=anchor_path,
                    anchor_viewport_y=anchor_viewport_y,
                )

    def _maybe_start_burst_backfill(self) -> None:
        """Silently kick off background MakerNote burst backfill if un-scanned library photos exist."""
        if not self._stack_bursts:
            return
        if self._burst_backfill_worker is not None and self._burst_backfill_worker.isRunning():
            return
        if not self.db.list_photos_needing_burst_backfill(limit=1):
            return
        self.start_burst_metadata_backfill(interactive=False)

    def start_burst_metadata_backfill(self, *, interactive: bool = False) -> None:
        """Scan header-only EXIF/MakerNote burst tags for indexed photos on a background thread."""
        if self._burst_backfill_worker is not None and self._burst_backfill_worker.isRunning():
            if interactive:
                self.lbl_status.setText("正在后台扫描相机连拍组信息，请稍候…")
            return
        pending = self.db.list_photos_needing_burst_backfill(limit=1)
        if not pending:
            if interactive:
                self.lbl_status.setText("✓ 图库中所有照片的相机连拍组信息均已是最新")
            return

        worker = BurstMetadataBackfillWorker(self.db_path, limit=5000)
        worker.progress_changed.connect(
            lambda done, total: self.lbl_status.setText(f"🎞️ 正在后台读取相机连拍组信息 ({done}/{total})…")
        )
        worker.backfill_finished.connect(
            lambda scanned, found, inter=interactive: self._on_burst_backfill_finished(
                scanned, found, interactive=inter
            )
        )
        self._burst_backfill_worker = worker
        self._worker_tracker.start(worker)

    def _on_burst_backfill_finished(self, scanned: int, found_burst: int, *, interactive: bool = False) -> None:
        self._burst_backfill_worker = None
        if scanned > 0:
            self._reload_grid()
            if found_burst > 0 or interactive:
                self.lbl_status.setText(
                    f"✓ 相机连拍组信息同步完成：扫描 {scanned} 张，识别出 {found_burst} 张相机原生连拍照片"
                )

    def _is_species_classification_view(self) -> bool:
        """True only when browsing by bird species taxonomy (order / family / species) in catalog mode."""
        if self._disk_preview_mode:
            return False
        q = self._base_query
        return bool(q.exact_species_cn or q.exact_family_cn or q.exact_order_cn)

    def _sync_species_tag_bar_visibility(self) -> None:
        if not hasattr(self, "species_tag_bar"):
            return
        show_bar = self._is_species_classification_view() and self.center_stack.currentIndex() in (0, 1)
        self.species_tag_bar.setVisible(show_bar)

    def _rebuild_species_tag_bar(self, base_records: list[PhotoRecord]) -> None:
        """Populate species-view top tag filter bar using only tags actually present in the current species view."""
        if not hasattr(self, "species_tag_chips_layout"):
            return

        # Clear previous chips safely
        while self.species_tag_chips_layout.count():
            child = self.species_tag_chips_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not self._is_species_classification_view():
            self._active_tag_filters = []
            self._filter_untagged_only = False
            self.species_tag_bar.setVisible(False)
            return

        # Count tags per photo
        base_frames, _p_cnt, _b_cnt = build_gallery_stacks(
            base_records,
            stack_jpg_raw=False,
            stack_bursts=False,
        )
        total_frames = len(base_frames)
        tag_counts: dict[str, int] = {}
        untagged_frames = 0
        for fr in base_frames:
            frame_tags: set[str] = set()
            for m in fr.members:
                frame_tags.update(m.tags)
            if not frame_tags:
                untagged_frames += 1
            else:
                for tname in frame_tags:
                    tag_counts[tname] = tag_counts.get(tname, 0) + 1

        # Drop any active tag filter that no longer exists (e.g. after deleting a custom tag)
        valid_tag_names = {td.name for td in self.db.list_tag_definitions(include_usage=False)}
        self._active_tag_filters = [t for t in self._active_tag_filters if t in valid_tag_names]

        # "All" reset chip
        btn_all = QPushButton(f"全部 ({total_frames})")
        btn_all.setObjectName("TagFilterChip")
        btn_all.setCheckable(True)
        btn_all.setChecked(not self._active_tag_filters and not self._filter_untagged_only)
        btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_all.clicked.connect(self._clear_tag_filters)
        self.species_tag_chips_layout.addWidget(btn_all)

        # Render chips for every tag present in this species view (ordered by tag definition order then count)
        ordered_defs = self.db.list_tag_definitions(include_usage=False)
        shown_names: set[str] = set()
        for td in ordered_defs:
            cnt = tag_counts.get(td.name, 0)
            if cnt <= 0 and td.name not in self._active_tag_filters:
                continue
            shown_names.add(td.name)
            chip = QPushButton(f"{td.name} ({cnt})")
            chip.setObjectName("TagFilterChip")
            chip.setCheckable(True)
            chip.setChecked(td.name in self._active_tag_filters)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(f"分类：{td.category} · 点击筛选「{td.name}」（支持多选交集）")
            chip.clicked.connect(lambda _c=False, t=td.name: self._toggle_tag_filter(t))
            self.species_tag_chips_layout.addWidget(chip)

        if tag_counts and untagged_frames > 0:
            btn_un = QPushButton(f"未贴标签 ({untagged_frames})")
            btn_un.setObjectName("TagFilterChip")
            btn_un.setCheckable(True)
            btn_un.setChecked(self._filter_untagged_only)
            btn_un.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_un.setToolTip("仅查看当前鸟种分类下尚未打特征标签的照片")
            btn_un.clicked.connect(self._toggle_untagged_filter)
            self.species_tag_chips_layout.addWidget(btn_un)
        elif not tag_counts:
            hint = QLabel("当前鸟种暂无特征标签（右键照片或右侧精修栏点击「设置标签」添加）")
            hint.setObjectName("MutedHintLabel")
            self.species_tag_chips_layout.addWidget(hint)

        self.species_tag_chips_layout.addStretch(1)
        self._sync_species_tag_bar_visibility()

    def _clear_tag_filters(self) -> None:
        self._active_tag_filters = []
        self._filter_untagged_only = False
        self._reload_grid()

    def _toggle_tag_filter(self, tag_name: str) -> None:
        self._filter_untagged_only = False
        if tag_name in self._active_tag_filters:
            self._active_tag_filters = [t for t in self._active_tag_filters if t != tag_name]
        else:
            self._active_tag_filters.append(tag_name)
        self._reload_grid()

    def _toggle_untagged_filter(self) -> None:
        self._filter_untagged_only = not self._filter_untagged_only
        if self._filter_untagged_only:
            self._active_tag_filters = []
        self._reload_grid()

    def open_tag_manager_dialog(self) -> None:
        """Open custom bird trait tag & category manager dialog (deletions cascade cleanly)."""
        dlg = TagManagerDialog(self, self.db)
        dlg.exec()
        if dlg.modified:
            self._on_photos_modified("✓ 已更新自定义特征标签设置")

    def open_photo_tags_dialog(
        self,
        photos: list[PhotoRecord] | None = None,
        *,
        from_filmstrip: bool = False,
    ) -> None:
        """Open multi-select trait tagging popup for selected photo(s) with Undo & JPG+RAW support."""
        targets = list(photos) if photos is not None else (
            self._get_filmstrip_selected_photos() if from_filmstrip else self._get_selected_photos()
        )
        if not targets:
            QMessageBox.information(self, "请先选择照片", "请先选中至少一张照片，再设置特征标签。")
            return

        ids = self.catalog.ensure_indexed(targets)
        if not ids:
            return

        target_label = targets[0].file_name if len(targets) == 1 else ""
        dlg = PhotoTagsDialog(self, self.db, ids, target_label=target_label)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        if accepted:
            add_ids, remove_ids = dlg.compute_tag_changes()
            if add_ids or remove_ids:
                desc = f"设置特征标签（{len(ids)} 张）"
                with self.undo_manager.record(ids, desc):
                    self.db.apply_tag_changes_to_photos(
                        ids,
                        add_tag_ids=add_ids,
                        remove_tag_ids=remove_ids,
                    )
                self._on_photos_modified(f"✓ 已更新 {len(ids)} 张照片的特征标签")
                return
        if dlg.definitions_modified:
            self._on_photos_modified("✓ 已同步自定义特征标签变更")

    def _rebuild_library_grid_from_cache(
        self,
        *,
        preserve_selection: bool = False,
        explicit_selected_paths: set[str] | None = None,
        restore_scroll_y: int | None = None,
        anchor_path: str | None = None,
        anchor_viewport_y: int | None = None,
    ) -> None:
        """Rebuild stacks & grid in Library Mode from already-loaded RAM records (0ms SQLite overhead)."""
        filtered_records = self._apply_focus_filter_to_records(self._last_unfiltered_records)
        pair_count, burst_count = self._apply_photo_stacks(filtered_records)
        self.lbl_view_header.setText(self._current_view_title)
        self.lbl_view_count.setText(
            self._format_view_count_text(len(self._current_photos), len(filtered_records), pair_count, burst_count)
        )
        self._refresh_focus_filter_bar()
        self._populate_grid_items(
            preserve_selection=preserve_selection,
            explicit_selected_paths=explicit_selected_paths,
            restore_scroll_y=restore_scroll_y,
            anchor_path=anchor_path,
            anchor_viewport_y=anchor_viewport_y,
        )

    def _on_sort_combo_changed(self) -> None:
        if self._disk_preview_mode and self._raw_disk_records:
            self._rebuild_disk_preview_from_cache(preserve_selection=True)
            return
        self._reload_grid()

    def _on_grid_scrollbar_moved(self, _value: int) -> None:
        self._center_sub_header.schedule_bleed_refresh()

    def _sync_grid_species_scrubber(self, *, show_badge: bool) -> None:
        if not hasattr(self, "species_scrubber"):
            return
        if self.center_stack.currentIndex() != 0:
            self.species_scrubber.floating_badge.setVisible(False)
            return
        if not self._current_photos:
            self.species_scrubber.set_photos([])
            return
        vis_start, vis_end = self.grid_list.visible_row_range()
        if vis_end < vis_start:
            vis_start, vis_end = 0, min(len(self._current_photos) - 1, 24)
        sb = self.grid_list.verticalScrollBar()
        max_v = max(0, sb.maximum())
        frac = (sb.value() / float(max_v)) if max_v > 0 else 0.0
        self.species_scrubber.notify_scroll_position(vis_start, vis_end, frac, show_badge=show_badge)

    def _jump_grid_to_species_row(self, row: int) -> None:
        if not (0 <= row < len(self._current_photos)):
            return
        idx = self._grid_model.index(row, 0)
        if idx.isValid():
            self.grid_list.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtTop)
            self._sync_grid_species_scrubber(show_badge=True)

    def set_sort_mode(self, sort_key: str) -> None:
        idx = self.combo_sort.findData(sort_key)
        if idx >= 0:
            if self.combo_sort.currentIndex() != idx:
                self.combo_sort.setCurrentIndex(idx)
            else:
                self._on_sort_combo_changed()

    def _reload_grid(
        self,
        *,
        explicit_selected_paths: set[str] | None = None,
        restore_scroll_y: int | None = None,
        anchor_path: str | None = None,
        anchor_viewport_y: int | None = None,
    ) -> None:
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()

        if self._disk_preview_mode and self._disk_preview_folder:
            self._sync_species_tag_bar_visibility()
            if self._raw_disk_records and (restore_scroll_y is not None or anchor_path is not None):
                self._rebuild_disk_preview_from_cache(
                    explicit_selected_paths=explicit_selected_paths,
                    restore_scroll_y=restore_scroll_y,
                    anchor_path=anchor_path,
                    anchor_viewport_y=anchor_viewport_y,
                )
            else:
                self._start_async_disk_scan(Path(self._disk_preview_folder))
            return

        effective_query = replace(self._base_query)
        kw = self.search_box.text().strip()
        if kw:
            effective_query.keyword = kw
        sort_key = self.combo_sort.currentData()
        if sort_key:
            effective_query.sort_by = str(sort_key)

        prev_selected_ids = (
            None
            if explicit_selected_paths is not None
            else {p.photo_id for p in self._get_selected_photos() if p.photo_id is not None}
        )

        has_more_pages = False
        if self._is_species_classification_view():
            base_query = replace(effective_query, required_tags=[], untagged_only=False)
            base_records = self.db.query_photos(base_query)
            self._rebuild_species_tag_bar(base_records)
            if self._filter_untagged_only:
                effective_query.untagged_only = True
                raw_records = self.db.query_photos(effective_query)
            elif self._active_tag_filters:
                effective_query.required_tags = list(self._active_tag_filters)
                raw_records = self.db.query_photos(effective_query)
            else:
                raw_records = base_records
        else:
            self._active_tag_filters = []
            self._filter_untagged_only = False
            self._sync_species_tag_bar_visibility()
            preserve_window = (
                restore_scroll_y is not None
                or anchor_path is not None
                or explicit_selected_paths is not None
            )
            min_window = (
                max(self._GRID_FIRST_PAGE_SIZE, len(self._last_unfiltered_records))
                if preserve_window and self._last_unfiltered_records
                else self._GRID_FIRST_PAGE_SIZE
            )
            first_limit = min(min_window, int(effective_query.limit))
            first_query = replace(effective_query, limit=first_limit, offset=0)
            raw_records = self.db.query_photos(first_query)
            has_more_pages = (len(raw_records) >= first_limit) and (int(effective_query.limit) > first_limit)

        self._last_unfiltered_records = list(raw_records)
        filtered_records = self._apply_focus_filter_to_records(raw_records)
        pair_count, burst_count = self._apply_photo_stacks(filtered_records)
        self.lbl_view_header.setText(self._current_view_title)
        if has_more_pages:
            self.lbl_view_count.setText(f"已加载 {len(raw_records):,} 张（后台续载中…）")
        else:
            self.lbl_view_count.setText(
                self._format_view_count_text(len(self._current_photos), len(filtered_records), pair_count, burst_count)
            )
        self._refresh_focus_filter_bar()
        self._populate_grid_items(
            preserve_selection=(explicit_selected_paths is None),
            explicit_selected_ids=prev_selected_ids,
            explicit_selected_paths=explicit_selected_paths,
            restore_scroll_y=restore_scroll_y,
            anchor_path=anchor_path,
            anchor_viewport_y=anchor_viewport_y,
        )

        if has_more_pages:
            req_id = self._view_request_id
            self._grid_is_streaming = True
            self._grid_loading_total = 0
            loader = LibraryGridLoadWorker(
                req_id,
                self.db_path,
                effective_query,
                start_offset=len(raw_records),
                chunk_size=self._GRID_STREAM_CHUNK_SIZE,
                compute_stacks=self._stack_bursts,
                stack_bursts=self._stack_bursts,
                burst_gap_ms=self._burst_gap_ms,
                expanded_stack_ids=self._expanded_burst_ids,
                initial_records=raw_records if self._stack_bursts else None,
            )
            loader.total_count_ready.connect(self._on_grid_stream_total_ready)
            loader.chunk_ready.connect(self._on_grid_stream_chunk_ready)
            loader.progress_loaded.connect(self._on_grid_stream_progress_loaded)
            loader.full_stacks_ready.connect(self._on_grid_stream_full_stacks_ready)
            loader.load_failed.connect(self._on_grid_stream_failed)
            self._active_grid_loader = loader
            self._worker_tracker.start(loader)

    def _on_grid_stream_total_ready(self, req_id: int, total_count: int) -> None:
        if req_id != self._view_request_id or self._disk_preview_mode:
            return
        self._grid_loading_total = max(len(self._last_unfiltered_records), int(total_count))
        if self._grid_is_streaming:
            loaded = len(self._last_unfiltered_records)
            if self._stack_bursts:
                self.lbl_view_count.setText(f"已加载 {loaded:,} / 共 {self._grid_loading_total:,} 张（后台连拍归组中…）")
            else:
                self.lbl_view_count.setText(f"已加载 {loaded:,} / 共 {self._grid_loading_total:,} 张（后台续载中…）")

    def _on_grid_stream_progress_loaded(self, req_id: int, loaded_raw_count: int) -> None:
        if req_id != self._view_request_id or self._disk_preview_mode:
            return
        tot = max(self._grid_loading_total, int(loaded_raw_count))
        self.lbl_view_count.setText(f"已读取 {loaded_raw_count:,} / 共 {tot:,} 张（后台连拍归组中…）")

    def _on_grid_stream_chunk_ready(self, req_id: int, chunk_obj: object, is_done: bool) -> None:
        if req_id != self._view_request_id or self._disk_preview_mode:
            return
        chunk: list[PhotoRecord] = chunk_obj  # type: ignore[assignment]
        if chunk:
            self._last_unfiltered_records.extend(chunk)
            filtered_chunk = self._apply_focus_filter_to_records(chunk)
            if filtered_chunk:
                old_len = len(self._current_photos)
                new_stacks = [PhotoStack(primary=p, members=[p]) for p in filtered_chunk]
                self._grid_model.begin_external_append(old_len, len(filtered_chunk))
                self._filmstrip_model.begin_external_append(old_len, len(filtered_chunk))
                self._current_stacks.extend(new_stacks)
                self._current_photos.extend(filtered_chunk)
                for offset_i, st in enumerate(new_stacks):
                    row_i = old_len + offset_i
                    self._stack_by_primary_path[st.primary.file_path] = st
                    self._photo_row_by_path[st.primary.file_path] = row_i
                self._grid_model.end_external_append()
                self._filmstrip_model.end_external_append()

                # Decode newly appended rows ONLY if they fall within the active padded viewport window
                vis_start, vis_end = self.grid_list.visible_row_range()
                if vis_end >= vis_start and old_len <= vis_end + 112:
                    self._schedule_viewport_thumbnails(vis_start, vis_end)

        if is_done:
            self._grid_is_streaming = False
            self._active_grid_loader = None
            if hasattr(self, "combo_sort") and str(self.combo_sort.currentData() or "") == "species_taxonomy":
                live_scroll_y = self.grid_list.verticalScrollBar().value()
                self._rebuild_library_grid_from_cache(
                    preserve_selection=True,
                    restore_scroll_y=live_scroll_y,
                )
                return
            raw_cnt = len(self._apply_focus_filter_to_records(self._last_unfiltered_records)) if self._focus_filter != "all" else len(self._last_unfiltered_records)
            self.lbl_view_count.setText(
                self._format_view_count_text(len(self._current_photos), raw_cnt, 0, 0)
            )
            self._refresh_focus_filter_bar()
            if hasattr(self, "species_scrubber"):
                self.species_scrubber.set_photos(self._current_photos)
                self._sync_grid_species_scrubber(show_badge=False)
        else:
            tot = max(self._grid_loading_total, len(self._last_unfiltered_records))
            self.lbl_view_count.setText(
                f"已加载 {len(self._last_unfiltered_records):,} / 共 {tot:,} 张（后台续载中…）"
            )

    def _on_grid_stream_full_stacks_ready(
        self,
        req_id: int,
        raw_obj: object,
        stacks_obj: object,
        pair_count: int,
        burst_count: int,
    ) -> None:
        if req_id != self._view_request_id or self._disk_preview_mode:
            return
        all_raw: list[PhotoRecord] = raw_obj  # type: ignore[assignment]
        precomputed_stacks: list[PhotoStack] = stacks_obj  # type: ignore[assignment]
        self._grid_is_streaming = False
        self._active_grid_loader = None

        live_scroll_y = self.grid_list.verticalScrollBar().value()
        prev_selected_ids = {p.photo_id for p in self._get_selected_photos() if p.photo_id is not None}

        self._last_unfiltered_records = list(all_raw)
        if self._focus_filter != "all":
            filtered_records = self._apply_focus_filter_to_records(all_raw)
            pair_count, burst_count = self._apply_photo_stacks(filtered_records)
        else:
            filtered_records = all_raw
            if hasattr(self, "combo_sort") and str(self.combo_sort.currentData() or "") == "species_taxonomy":
                primary_to_stack = {st.primary.file_path: st for st in precomputed_stacks}
                sorted_primaries = sort_photos_by_species_taxonomy(
                    [st.primary for st in precomputed_stacks],
                    self.taxonomy,
                    rank_maps=self._taxonomy_rank_maps,
                )
                precomputed_stacks = [primary_to_stack[p.file_path] for p in sorted_primaries]
            self._current_stacks = precomputed_stacks
            self._current_photos = [st.primary for st in precomputed_stacks]
            self._stack_by_primary_path = {st.primary.file_path: st for st in precomputed_stacks}
            self._photo_row_by_path = {p.file_path: i for i, p in enumerate(self._current_photos)}

        self.lbl_view_header.setText(self._current_view_title)
        self.lbl_view_count.setText(
            self._format_view_count_text(len(self._current_photos), len(filtered_records), pair_count, burst_count)
        )
        self._refresh_focus_filter_bar()
        self._populate_grid_items(
            preserve_selection=True,
            explicit_selected_ids=prev_selected_ids,
            restore_scroll_y=live_scroll_y,
        )

    def _on_grid_stream_failed(self, req_id: int, _err: str) -> None:
        if req_id != self._view_request_id:
            return
        self._grid_is_streaming = False
        self._active_grid_loader = None
        self.lbl_view_count.setText(
            self._format_view_count_text(len(self._current_photos), len(self._last_unfiltered_records), 0, 0)
        )

    def _enqueue_thumb_tasks_live(
        self,
        tasks: list[tuple[int, str, str | None]],
        box_size: int,
    ) -> None:
        """Feed tasks into the running viewport ThumbnailStreamWorker, or spin up one if idle/exited."""
        if not tasks:
            return
        w = self._active_thumb_worker
        if w is not None:
            try:
                if w.isRunning() and w.request_id == self._view_request_id and w.box_size == box_size:
                    if w.enqueue_tasks(tasks):
                        return
            except RuntimeError:
                self._active_thumb_worker = None
        vis_start, vis_end = self.grid_list.visible_row_range()
        if vis_end < vis_start:
            vis_start, vis_end = 0, 36
        worker = ThumbnailStreamWorker(
            self._view_request_id,
            tasks,
            box_size=box_size,
            disk_cache_dir=self.thumbnail_dir / "_disk_preview",
            batch_size=8,
            priority_range=(vis_start, vis_end + 16),
            viewport_only=True,
        )
        worker.batch_ready.connect(self._on_thumb_batch_ready)
        worker.rows_failed.connect(self._on_thumb_rows_failed)
        self._active_thumb_worker = worker
        self._worker_tracker.start(worker)

    def _on_thumb_rows_failed(self, req_id: int, paths_obj: object) -> None:
        if req_id != self._view_request_id:
            return
        paths: list[str] = paths_obj  # type: ignore[assignment]
        if paths:
            self._failed_thumb_paths.update(paths)

    def _ensure_row_thumb_queued(self, row: int, photo: PhotoRecord, box_size: int) -> None:
        """Ensure an LRU-evicted or newly visible row is queued for background decode."""
        if not self._current_photos or photo.file_path in self._failed_thumb_paths:
            return
        task = (row, photo.file_path, photo.thumbnail_path)
        w = self._active_thumb_worker
        if w is not None:
            try:
                if w.isRunning() and w.request_id == self._view_request_id and w.box_size == box_size:
                    if w.enqueue_tasks([task]):
                        return
            except RuntimeError:
                self._active_thumb_worker = None
        self._thumb_requeue_pending.append(task)
        if not self._thumb_requeue_timer.isActive():
            self._thumb_requeue_timer.start()

    def _flush_pending_thumb_requeue(self) -> None:
        if not self._thumb_requeue_pending or not self._current_photos:
            self._thumb_requeue_pending.clear()
            return
        avail_img_box = max(64, self._thumb_size - 8)
        dedup: dict[int, tuple[int, str, str | None]] = {}
        for row_i, fp, tp in self._thumb_requeue_pending:
            if (fp, avail_img_box) not in self._qimage_cache:
                dedup[row_i] = (row_i, fp, tp)
        self._thumb_requeue_pending.clear()
        if dedup:
            self._enqueue_thumb_tasks_live(list(dedup.values()), avail_img_box)

    def _make_card_icon(self, photo: PhotoRecord, qimg: QImage | None) -> QIcon:
        sp_list = (
            [self.taxonomy.display_name_for(s) for s in photo.all_species_cn]
            if photo.has_assigned_species
            else []
        )
        sp_tuple = tuple(sp_list)
        st = self._stack_by_primary_path.get(photo.file_path)
        pair_badge = st.pair_badge if st is not None else ""
        burst_badge = st.burst_badge if st is not None else ""
        burst_collapsed = bool(st.is_burst_stack) if st is not None else False
        burst_expanded = bool(st.is_expanded and st.burst_count > 1) if st is not None else False
        burst_total = int(st.burst_count) if st is not None else 0
        fres = self._get_focus_result(photo.file_path)
        f_verdict = fres.verdict if fres is not None else ""
        f_badge = fres.compact_card_badge if fres is not None else ""
        is_edited = bool(photo.photo_id is not None and photo.photo_id in self._edited_to_source_ids)
        if qimg is None:
            pkey = (
                self._thumb_size,
                photo.is_raw,
                sp_tuple,
                photo.rating,
                photo.pick_flag,
                pair_badge,
                burst_badge,
                burst_collapsed,
                burst_expanded,
                burst_total > 12,
                False,
                f_verdict,
                f_badge,
                is_edited,
            )
            cached = self._placeholder_cache.get(pkey)
            if cached is not None:
                return cached
            pix = render_photo_card_from_qimage(
                None,
                box_size=self._thumb_size,
                is_raw=photo.is_raw,
                species_list=sp_list,
                rating=photo.rating,
                pick_flag=photo.pick_flag,
                pair_badge=pair_badge,
                burst_badge=burst_badge,
                burst_collapsed=burst_collapsed,
                burst_expanded=burst_expanded,
                burst_total=burst_total,
                crop_fill=False,
                placeholder_text="加载预览…",
                focus_verdict=f_verdict,
                focus_badge=f_badge,
                is_edited=is_edited,
            )
            icon = QIcon(pix)
            self._placeholder_cache[pkey] = icon
            return icon

        pix = render_photo_card_from_qimage(
            qimg,
            box_size=self._thumb_size,
            is_raw=photo.is_raw,
            species_list=sp_list,
            rating=photo.rating,
            pick_flag=photo.pick_flag,
            pair_badge=pair_badge,
            burst_badge=burst_badge,
            burst_collapsed=burst_collapsed,
            burst_expanded=burst_expanded,
            burst_total=burst_total,
            crop_fill=False,
            focus_verdict=f_verdict,
            focus_badge=f_badge,
            is_edited=is_edited,
        )
        return QIcon(pix)

    def _collect_viewport_thumb_tasks(
        self,
        first_row: int,
        last_row: int,
        box_size: int,
        *,
        pad_before: int = 32,
        pad_after: int = 112,
    ) -> list[tuple[int, str, str | None]]:
        """Collect missing thumbnail tasks strictly inside the O(1) padded viewport window."""
        n = len(self._current_photos)
        if n <= 0:
            return []
        lo = max(0, int(first_row) - pad_before)
        hi = min(n - 1, max(int(first_row), int(last_row)) + pad_after)
        qcache = self._qimage_cache
        failed = self._failed_thumb_paths
        tasks: list[tuple[int, str, str | None]] = []
        for idx in range(lo, hi + 1):
            photo = self._current_photos[idx]
            if photo.file_path in failed:
                continue
            if (photo.file_path, box_size) not in qcache:
                tasks.append((idx, photo.file_path, photo.thumbnail_path))
        return tasks

    def _schedule_viewport_thumbnails(self, first_row: int, last_row: int) -> None:
        """Keep visible & nearby rows decoded on demand without ever queuing offscreen thousands."""
        if not self._current_photos:
            return
        avail_img_box = max(64, self._thumb_size - 8)
        missing = self._collect_viewport_thumb_tasks(first_row, last_row, avail_img_box)
        w = self._active_thumb_worker
        if w is not None:
            try:
                if w.isRunning() and w.request_id == self._view_request_id and w.box_size == avail_img_box:
                    if w.set_priority_range(first_row, last_row):
                        if not missing or w.enqueue_tasks(missing):
                            return
            except RuntimeError:
                self._active_thumb_worker = None
        if not missing:
            return
        worker = ThumbnailStreamWorker(
            self._view_request_id,
            missing,
            box_size=avail_img_box,
            disk_cache_dir=self.thumbnail_dir / "_disk_preview",
            batch_size=8,
            priority_range=(first_row, last_row),
            viewport_only=True,
        )
        worker.batch_ready.connect(self._on_thumb_batch_ready)
        worker.rows_failed.connect(self._on_thumb_rows_failed)
        self._active_thumb_worker = worker
        self._worker_tracker.start(worker)

    def _on_grid_viewport_rows_changed(self, first_row: int, last_row: int) -> None:
        self._schedule_viewport_thumbnails(first_row, last_row)
        self._sync_grid_species_scrubber(show_badge=True)

    @staticmethod
    def _sample_burst_frames(stack: PhotoStack, max_samples: int = 16) -> list[tuple[int, PhotoRecord]]:
        """Return evenly sampled (1-based original frame index, PhotoRecord) pairs capped at max_samples."""
        frames = [fr.primary for fr in (stack.frames or [])]
        total = len(frames)
        if total <= 1:
            return []
        if total <= max_samples:
            return [(i + 1, f) for i, f in enumerate(frames)]
        out: list[tuple[int, PhotoRecord]] = []
        last = total - 1
        for k in range(max_samples):
            idx = int(round(k * last / (max_samples - 1)))
            out.append((idx + 1, frames[idx]))
        return out

    def _clear_burst_hover_scrub(self) -> None:
        self._scrub_prefetch_timer.stop()
        if self._scrub_worker is not None:
            self._scrub_worker.cancel()
            self._scrub_worker = None
        prev_row = self._scrub_row
        if prev_row < 0 and not self._scrub_stack_id:
            return
        self._scrub_row = -1
        self._scrub_stack_id = ""
        self._scrub_frame_idx = -1
        self._scrub_real_frame = -1
        self._scrub_burst_total = 0
        self._scrub_sampled_frames = []
        if 0 <= prev_row < len(self._current_photos):
            self._grid_model.notify_rows_icon_changed([prev_row])

    def _step_burst_hover_frame(self, delta: int) -> None:
        """Fine-step ±1 frame inside a mega burst (>12 frames) via Shift/Alt + Wheel without hijacking grid scroll."""
        if self._scrub_row < 0 or self._scrub_burst_total <= 1 or not self._scrub_sampled_frames:
            return
        new_real = max(0, min(self._scrub_burst_total - 1, self._scrub_real_frame + delta))
        if new_real == self._scrub_real_frame:
            return
        self._scrub_real_frame = new_real
        n_samp = len(self._scrub_sampled_frames)
        self._scrub_frame_idx = min(
            n_samp - 1,
            max(0, int(round(new_real * (n_samp - 1) / max(1, self._scrub_burst_total - 1)))),
        )
        if 0 <= self._scrub_row < len(self._current_photos):
            self._grid_model.notify_rows_icon_changed([self._scrub_row])

    def _handle_grid_burst_hover_move(self, pos) -> None:
        item = self.grid_list.itemAt(pos)
        if item is None:
            self._clear_burst_hover_scrub()
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, int) or not (0 <= row < len(self._current_photos)):
            self._clear_burst_hover_scrub()
            return
        photo = self._current_photos[row]
        st = self._stack_by_primary_path.get(photo.file_path)
        if st is None and 0 <= row < len(self._current_stacks):
            st = self._current_stacks[row]
        if st is None or not st.is_burst_stack or len(st.frames) < 2:
            self._clear_burst_hover_scrub()
            return

        rect = self.grid_list.visualItemRect(item)
        icon_x = rect.x() + max(0, (rect.width() - self._thumb_size) // 2)
        icon_y = rect.y() + 2
        if not (icon_x <= pos.x() <= icon_x + self._thumb_size and icon_y <= pos.y() <= icon_y + self._thumb_size + 4):
            self._clear_burst_hover_scrub()
            return

        is_new_card = (row != self._scrub_row) or (st.stack_id != self._scrub_stack_id)
        if is_new_card:
            prev_row = self._scrub_row
            self._scrub_prefetch_timer.stop()
            if self._scrub_worker is not None:
                self._scrub_worker.cancel()
                self._scrub_worker = None
            sampled = self._sample_burst_frames(st, max_samples=16)
            if len(sampled) < 2:
                self._clear_burst_hover_scrub()
                return
            self._scrub_row = row
            self._scrub_stack_id = st.stack_id
            self._scrub_burst_total = max(len(st.frames), int(st.burst_count))
            self._scrub_sampled_frames = sampled
            rel = max(0.0, min(0.9999, (pos.x() - icon_x) / max(1.0, float(self._thumb_size))))
            self._scrub_real_frame = min(self._scrub_burst_total - 1, max(0, int(rel * self._scrub_burst_total)))
            self._scrub_frame_idx = min(len(sampled) - 1, max(0, int(rel * len(sampled))))
            dirty = [row]
            if 0 <= prev_row < len(self._current_photos) and prev_row != row:
                dirty.append(prev_row)
            self._grid_model.notify_rows_icon_changed(dirty)
            # 110ms hover debounce: fast mouse sweeps never spawn background decoding
            self._scrub_prefetch_timer.start()
            return

        sampled = self._scrub_sampled_frames
        if not sampled:
            return
        rel = max(0.0, min(0.9999, (pos.x() - icon_x) / max(1.0, float(self._thumb_size))))
        total = max(len(sampled), self._scrub_burst_total)
        new_real = min(total - 1, max(0, int(rel * total)))
        new_idx = min(len(sampled) - 1, max(0, int(rel * len(sampled))))
        if new_real != self._scrub_real_frame or new_idx != self._scrub_frame_idx:
            self._scrub_real_frame = new_real
            self._scrub_frame_idx = new_idx
            self._grid_model.notify_rows_icon_changed([row])

    def _prefetch_hovered_burst_frames(self) -> None:
        if self._scrub_row < 0 or not self._scrub_sampled_frames:
            return
        avail_img_box = max(64, self._thumb_size - 8)
        missing: list[tuple[int, str, str | None]] = []
        for idx, (_orig_num, fp) in enumerate(self._scrub_sampled_frames):
            if (fp.file_path, avail_img_box) not in self._qimage_cache:
                missing.append((idx, fp.file_path, fp.thumbnail_path))
        if not missing:
            return
        self._scrub_prefetch_req_id += 1
        req_id = self._scrub_prefetch_req_id
        worker = ThumbnailStreamWorker(
            req_id,
            missing,
            box_size=avail_img_box,
            disk_cache_dir=self.thumbnail_dir / "_disk_preview",
            batch_size=4,
            priority_range=(0, len(missing)),
            viewport_only=False,
        )
        worker.batch_ready.connect(self._on_scrub_prefetch_batch_ready)
        self._scrub_worker = worker
        self._worker_tracker.start(worker)

    def _on_scrub_prefetch_batch_ready(self, req_id: int, batch: list[tuple[int, str, QImage]]) -> None:
        if req_id != self._scrub_prefetch_req_id or self._scrub_row < 0 or not self._scrub_sampled_frames:
            return
        avail_img_box = max(64, self._thumb_size - 8)
        for sample_idx, resolved_thumb, qimg in batch:
            if not (0 <= sample_idx < len(self._scrub_sampled_frames)):
                continue
            _orig_num, fp = self._scrub_sampled_frames[sample_idx]
            if resolved_thumb and (not fp.thumbnail_path or not Path(fp.thumbnail_path).exists()):
                fp.thumbnail_path = resolved_thumb
            self._put_cached_qimage((fp.file_path, avail_img_box), qimg)
        if 0 <= self._scrub_row < len(self._current_photos):
            self._grid_model.notify_rows_icon_changed([self._scrub_row])

    def _provide_virtual_card_icon(self, row: int, photo: PhotoRecord) -> QIcon:
        """Lazily build and cache card QIcons ONLY for rows currently visible inside Qt's viewport."""
        avail_img_box = max(64, self._thumb_size - 8)
        qimg = self._get_cached_qimage((photo.file_path, avail_img_box))
        if qimg is None:
            self._ensure_row_thumb_queued(row, photo, avail_img_box)
            return self._make_card_icon(photo, None)

        sp_list = (
            [self.taxonomy.display_name_for(s) for s in photo.all_species_cn]
            if photo.has_assigned_species
            else []
        )
        sp_tuple = tuple(sp_list)
        st = self._stack_by_primary_path.get(photo.file_path)
        pair_badge = st.pair_badge if st is not None else ""
        burst_badge = st.burst_badge if st is not None else ""
        burst_collapsed = bool(st.is_burst_stack) if st is not None else False
        burst_expanded = bool(st.is_expanded and st.burst_count > 1) if st is not None else False

        # Live hover-scrub override for the single hovered collapsed burst stack (never bloats icon cache)
        if (
            burst_collapsed
            and row == self._scrub_row
            and self._scrub_frame_idx >= 0
            and self._scrub_sampled_frames
            and st is not None
            and st.stack_id == self._scrub_stack_id
        ):
            s_idx = min(self._scrub_frame_idx, len(self._scrub_sampled_frames) - 1)
            orig_num, frame_photo = self._scrub_sampled_frames[s_idx]
            frame_qimg = self._qimage_cache.get((frame_photo.file_path, avail_img_box)) or qimg
            total_frames = max(len(self._scrub_sampled_frames), int(st.burst_count))
            if total_frames > 12 and self._scrub_real_frame >= 0:
                disp_num = min(total_frames, self._scrub_real_frame + 1)
                bar_idx = self._scrub_real_frame
                bar_tot = total_frames
            else:
                disp_num = orig_num
                bar_idx = s_idx
                bar_tot = len(self._scrub_sampled_frames)
            pix = render_photo_card_from_qimage(
                frame_qimg,
                box_size=self._thumb_size,
                is_raw=frame_photo.is_raw,
                species_list=sp_list,
                rating=frame_photo.rating,
                pick_flag=frame_photo.pick_flag,
                pair_badge=pair_badge,
                burst_badge=f"预览 {disp_num}/{total_frames}",
                burst_collapsed=True,
                burst_expanded=False,
                burst_total=total_frames,
                scrub_index=bar_idx,
                scrub_total=bar_tot,
                crop_fill=False,
            )
            return QIcon(pix)

        fres = self._get_focus_result(photo.file_path)
        f_verdict = fres.verdict if fres is not None else ""
        f_badge = fres.compact_card_badge if fres is not None else ""
        ckey = (
            photo.file_path,
            self._thumb_size,
            photo.is_raw,
            sp_tuple,
            photo.rating,
            photo.pick_flag,
            pair_badge,
            burst_badge,
            burst_collapsed,
            burst_expanded,
            False,
            f_verdict,
            f_badge,
            bool(photo.photo_id is not None and photo.photo_id in self._edited_to_source_ids),
        )
        cached = self._get_cached_card_icon(ckey)
        if cached is not None:
            return cached
        icon = self._make_card_icon(photo, qimg)
        self._put_cached_card_icon(ckey, icon)
        return icon

    def _provide_virtual_card_tooltip(self, _row: int, photo: PhotoRecord) -> str:
        """Lazily format card hover tooltip ONLY when the mouse actually hovers over an item."""
        loc_tip = f"\n地点: {photo.display_location}" if photo.display_location else ""
        sp_tip = (
            " / ".join(self.taxonomy.display_name_for(s) for s in photo.all_species_cn)
            if photo.has_assigned_species
            else photo.display_species_full
        )
        st = self._stack_by_primary_path.get(photo.file_path)
        burst_tip = ""
        if st is not None and st.is_in_burst_group:
            src_map = {
                "camera": "相机原生连拍组",
                "sequence": "相机连拍序号",
                "time": "连续拍摄间隔",
                "manual": "手动连拍堆叠",
            }
            src_label = src_map.get(st.stack_source, "连拍堆叠")
            if st.is_burst_stack:
                extra_tip = "，悬停左右扫图（Shift+滚轮逐帧微调）" if st.burst_count > 12 else "，悬停左右扫图"
                burst_tip = f"\n连拍堆叠: {st.burst_count} 张（{src_label} · 点击右上角或按 S 展开{extra_tip}，按 C 对比整组）"
            else:
                burst_tip = f"\n连拍组展开中: 第 {st.burst_index}/{st.burst_count} 张（{src_label} · 按 S 收起）"
        tag_tip = f"\n标签: {' · '.join(photo.tags)}" if photo.tags else ""
        fres = self._get_focus_result(photo.file_path)
        focus_tip = (
            f"\n对焦检测: {fres.verdict_label} ({fres.bird_sharpness:.1f}分) · {fres.reason}"
            if fres is not None
            else ""
        )
        return f"{photo.file_name}\n鸟种: {sp_tip}\n日期: {photo.taken_date or '-'}{loc_tip}{tag_tip}{burst_tip}{focus_tip}"

    def _populate_grid_items(
        self,
        *,
        preserve_selection: bool = False,
        explicit_selected_ids: set[int] | None = None,
        explicit_selected_paths: set[str] | None = None,
        restore_scroll_y: int | None = None,
        anchor_path: str | None = None,
        anchor_viewport_y: int | None = None,
    ) -> None:
        """O(1) virtualized grid reset + multi-core viewport-prioritized thumbnail streaming."""
        self._view_request_id += 1
        req_id = self._view_request_id
        self._clear_burst_hover_scrub()
        self._cancel_active_view_workers()

        prev_ids: set[int] = set()
        prev_paths: set[str] = set()
        if explicit_selected_paths is not None:
            prev_paths = set(explicit_selected_paths)
        elif explicit_selected_ids is not None:
            prev_ids = set(explicit_selected_ids)
        elif preserve_selection:
            sel_now = self._get_selected_photos()
            prev_ids = {p.photo_id for p in sel_now if p.photo_id is not None}
            prev_paths = {p.file_path for p in sel_now if p.photo_id is None}

        self._syncing_selection = True
        self._grid_model.set_show_filenames(True)
        self._grid_model.set_photos(self._current_photos)
        self._filmstrip_model.set_photos(self._current_photos)
        # Ensure exact final item geometry & scrollbar range immediately (SinglePass layout)
        self.grid_list.doItemsLayout()

        rows_to_select: list[int] = []
        first_selected_row = -1
        anchor_new_row = -1
        need_match = bool(prev_paths or prev_ids or anchor_path)

        if need_match:
            for idx, photo in enumerate(self._current_photos):
                if anchor_path and photo.file_path == anchor_path and anchor_new_row < 0:
                    anchor_new_row = idx
                matched = False
                if prev_paths and photo.file_path in prev_paths:
                    matched = True
                elif prev_ids and photo.photo_id is not None and photo.photo_id in prev_ids:
                    matched = True
                else:
                    st = self._stack_by_primary_path.get(photo.file_path)
                    if st is not None:
                        if prev_paths and any(m.file_path in prev_paths for m in st.members):
                            matched = True
                        elif prev_ids and any(m.photo_id is not None and m.photo_id in prev_ids for m in st.members):
                            matched = True
                        if anchor_path and anchor_new_row < 0 and any(m.file_path == anchor_path for m in st.members):
                            anchor_new_row = idx
                if matched:
                    rows_to_select.append(idx)
                    if first_selected_row < 0:
                        first_selected_row = idx

        if rows_to_select:
            self.grid_list.select_rows_batch(rows_to_select, clear_first=True)
        elif first_selected_row < 0 and self._current_photos:
            self.grid_list.select_rows_batch([0], clear_first=True)
            first_selected_row = 0

        if first_selected_row >= 0:
            self.filmstrip.setCurrentRow(first_selected_row)

        # Restore exact viewport scroll position (or pin anchor card at exact clicked viewport Y)
        sb = self.grid_list.verticalScrollBar()
        if anchor_new_row >= 0 and anchor_viewport_y is not None:
            it_anchor = self.grid_list.item(anchor_new_row)
            if it_anchor is not None:
                cur_rect = self.grid_list.visualItemRect(it_anchor)
                doc_y = cur_rect.y() + sb.value()
                target_scroll = max(0, min(doc_y - anchor_viewport_y, sb.maximum()))
                sb.setValue(target_scroll)
        elif restore_scroll_y is not None:
            sb.setValue(max(0, min(restore_scroll_y, sb.maximum())))

        self._syncing_selection = False
        self._on_grid_selection_changed()

        if self._current_photos:
            vis_start, vis_end = self.grid_list.visible_row_range()
            if vis_end < vis_start:
                vis_start, vis_end = 0, 36
            self._schedule_viewport_thumbnails(vis_start, vis_end)

        if hasattr(self, "species_scrubber"):
            self.species_scrubber.set_providers(
                stickers=getattr(self.navigator, "_stickers", None),
                taxonomy=self.taxonomy,
            )
            self.species_scrubber.set_photos(self._current_photos)
            self._sync_grid_species_scrubber(show_badge=False)

    def _on_thumb_batch_ready(self, req_id: int, batch: list[tuple[int, str, QImage]]) -> None:
        if req_id != self._view_request_id:
            return
        avail_img_box = max(64, self._thumb_size - 8)

        updated_rows: list[int] = []
        for row_idx, resolved_thumb, qimg in batch:
            if not (0 <= row_idx < len(self._current_photos)):
                continue
            photo = self._current_photos[row_idx]
            if resolved_thumb and (not photo.thumbnail_path or not Path(photo.thumbnail_path).exists()):
                photo.thumbnail_path = resolved_thumb
            self._put_cached_qimage((photo.file_path, avail_img_box), qimg)
            updated_rows.append(row_idx)

        if updated_rows:
            # Qt only repaints cards that are actually inside the visible viewport!
            self._grid_model.notify_rows_icon_changed(updated_rows)
            if self.center_stack.currentIndex() == 1:
                self._filmstrip_model.notify_rows_icon_changed(updated_rows)

    def _get_selected_primaries(self, *, from_filmstrip: bool = False) -> list[PhotoRecord]:
        widget = self.filmstrip if from_filmstrip else self.grid_list
        rows = widget.selected_rows()
        n = len(self._current_photos)
        out = [self._current_photos[r] for r in rows if 0 <= r < n]
        if from_filmstrip and not out:
            row = self.filmstrip.currentRow()
            if 0 <= row < n:
                out.append(self._current_photos[row])
        return out

    def _get_selected_photos(self) -> list[PhotoRecord]:
        primaries = self._get_selected_primaries(from_filmstrip=False)
        return expand_stacks_to_photos(primaries, self._stack_by_primary_path)

    def _on_grid_selection_changed(self) -> None:
        if self._syncing_selection:
            return
        selected = self._get_selected_photos()
        self.inspector.set_selected_photos(selected)

        if selected:
            first = selected[0]
            row = self._photo_row_by_path.get(first.file_path)
            if row is not None and 0 <= row < len(self._current_photos):
                self._syncing_selection = True
                self.filmstrip.setCurrentRow(row)
                self._syncing_selection = False
            if self.center_stack.currentIndex() == 1:
                self._refresh_loupe_from_selection()
        self._sync_selection_dock()

    def _get_filmstrip_selected_photos(self) -> list[PhotoRecord]:
        primaries = self._get_selected_primaries(from_filmstrip=True)
        return expand_stacks_to_photos(primaries, self._stack_by_primary_path)

    def _on_filmstrip_selection_changed(self) -> None:
        if self._syncing_selection:
            return
        selected = self._get_filmstrip_selected_photos()
        if not selected:
            return
        self._syncing_selection = True
        try:
            row_map = self._photo_row_by_path
            target_rows = [
                row_map[rec.file_path]
                for rec in selected
                if rec.file_path in row_map
            ]
            self.grid_list.select_rows_batch(target_rows, clear_first=True)
        finally:
            self._syncing_selection = False
        self.inspector.set_selected_photos(selected)

    def _on_filmstrip_row_changed(self, row: int) -> None:
        if self._syncing_selection or not (0 <= row < len(self._current_photos)):
            return
        selected = self._get_filmstrip_selected_photos()
        if len(selected) <= 1:
            self._syncing_selection = True
            try:
                self.grid_list.clearSelection()
                item = self.grid_list.item(row)
                if item is not None:
                    item.setSelected(True)
                    self.grid_list.scrollToItem(item)
            finally:
                self._syncing_selection = False
            self.inspector.set_selected_photos([self._current_photos[row]])
        photo = self._current_photos[row]
        self._display_photo_in_loupe(photo, auto_clean_missing=True)

    def _shortcut_delete_photos(self) -> None:
        if self._focus_in_text_editor():
            return
        mode = self.center_stack.currentIndex()
        if mode == 0:
            selected = self._get_selected_photos()
            primaries = self._get_selected_primaries(from_filmstrip=False)
        elif mode == 1:
            selected = self._get_filmstrip_selected_photos()
            primaries = self._get_selected_primaries(from_filmstrip=True)
        else:
            return
        if selected:
            self._delete_photos_to_trash(selected, warning_note=self._burst_delete_warning(primaries))

    def _burst_delete_warning(self, primaries: list[PhotoRecord]) -> str:
        collapsed_bursts = [
            st
            for p in primaries
            if (st := self._stack_by_primary_path.get(p.file_path)) is not None and st.is_burst_stack
        ]
        if not collapsed_bursts:
            return ""
        total_frames = sum(st.burst_count for st in collapsed_bursts)
        return (
            f"⚠️ 注意：当前选中的包含 {len(collapsed_bursts)} 组已折叠的连拍堆叠（共 {total_frames} 帧），"
            "将会把整组连拍及配对 RAW 一并移入回收站！\n"
            "若只想删除单张，请先按 S 展开连拍组或按 C 进入对比选片。\n\n"
        )

    def _delete_photos_to_trash(
        self,
        photos: list[PhotoRecord],
        *,
        skip_confirm: bool = False,
        warning_note: str = "",
    ) -> int:
        """Move selected photo file(s) to the OS Recycle Bin / Trash and remove from catalog & view."""
        unique_photos: list[PhotoRecord] = []
        seen_paths: set[str] = set()
        for p in photos:
            if p.file_path not in seen_paths:
                seen_paths.add(p.file_path)
                unique_photos.append(p)
        if not unique_photos:
            return 0

        if not skip_confirm:
            if len(unique_photos) == 1:
                msg = (
                    f"{warning_note}"
                    f"确定要删除照片「{unique_photos[0].file_name}」吗？\n\n"
                    "照片文件将移入系统回收站，并从当前图库视图中移除。"
                )
            else:
                preview = "、".join(p.file_name for p in unique_photos[:3])
                if len(unique_photos) > 3:
                    preview += f" 等 {len(unique_photos)} 张"
                msg = (
                    f"{warning_note}"
                    f"确定要删除选中的 {len(unique_photos)} 张照片吗？\n\n"
                    f"包括：{preview}\n\n"
                    "照片文件将移入系统回收站，并从当前图库视图中移除。"
                )
            ans = QMessageBox.question(
                self,
                "确认删除照片",
                msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return 0

        # Remember exact viewport scroll position and nearest surviving card so deleting never jumps back to top
        saved_scroll_y = self.grid_list.verticalScrollBar().value()
        first_idx = 0
        for idx, rec in enumerate(self._current_photos):
            st = self._stack_by_primary_path.get(rec.file_path)
            if rec.file_path in seen_paths or (st is not None and any(m.file_path in seen_paths for m in st.members)):
                first_idx = idx
                break

        next_surviving_path: str | None = None
        for idx in range(first_idx, len(self._current_photos)):
            rec = self._current_photos[idx]
            st = self._stack_by_primary_path.get(rec.file_path)
            is_deleted = rec.file_path in seen_paths or (
                st is not None and all(m.file_path in seen_paths for m in st.members)
            )
            if not is_deleted:
                next_surviving_path = rec.file_path
                break
        if next_surviving_path is None:
            for idx in range(first_idx - 1, -1, -1):
                rec = self._current_photos[idx]
                st = self._stack_by_primary_path.get(rec.file_path)
                is_deleted = rec.file_path in seen_paths or (
                    st is not None and all(m.file_path in seen_paths for m in st.members)
                )
                if not is_deleted:
                    next_surviving_path = rec.file_path
                    break

        # Release any view/thumbnail worker handles before moving files (do NOT cancel active imports/backfills)
        self._cancel_and_wait_view_workers(800)
        self.loupe_widget.release_file_handles(seen_paths)

        trashed_paths: set[str] = set()
        trashed_db_ids: list[int] = []
        failed_names: list[str] = []

        for rec in unique_photos:
            p = Path(rec.file_path)
            ok = True
            if p.exists():
                ok = bool(QFile.moveToTrash(str(p)))
            if ok:
                trashed_paths.add(rec.file_path)
                if rec.photo_id is not None:
                    trashed_db_ids.append(rec.photo_id)
            else:
                failed_names.append(rec.file_name)

        if trashed_db_ids:
            self.db.delete_photos(trashed_db_ids)
            self.undo_manager.prune_photo_ids(trashed_db_ids)

        if trashed_paths:
            in_grid_view = self.center_stack.currentIndex() == 0
            flip_before = (
                self._grid_flip_overlay.capture_visible_snapshot(self._current_photos)
                if (in_grid_view and hasattr(self, "_grid_flip_overlay"))
                else {}
            )
            # Drop cached thumbnails & card icons for deleted paths
            for k in [k for k in self._qimage_cache if k[0] in trashed_paths]:
                self._qimage_cache.pop(k, None)
            self._evict_card_icon_cache_for_paths(trashed_paths)

            was_loupe = self.center_stack.currentIndex() == 1
            sel_paths = {next_surviving_path} if next_surviving_path else None
            if self._disk_preview_mode:
                if self._raw_disk_records:
                    self._raw_disk_records = [r for r in self._raw_disk_records if r.file_path not in trashed_paths]
                    self._raw_disk_total_count = max(0, self._raw_disk_total_count - len(trashed_paths))
                    self._rebuild_disk_preview_from_cache(
                        explicit_selected_paths=sel_paths,
                        restore_scroll_y=saved_scroll_y,
                    )
                else:
                    remaining = [r for r in self._current_photos if r.file_path not in trashed_paths]
                    self._apply_photo_stacks(remaining)
                    self.lbl_view_count.setText(f"共 {len(self._current_photos)} 张")
                    self._populate_grid_items(
                        preserve_selection=False,
                        explicit_selected_paths=sel_paths,
                        restore_scroll_y=saved_scroll_y,
                    )
                self.navigator.refresh()
            else:
                self.navigator.refresh()
                self._reload_grid(
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                )
                if self.center_stack.currentIndex() == 2:
                    self.field_guide_view.refresh()

            if self._current_photos:
                if next_surviving_path:
                    next_row = next(
                        (i for i, r in enumerate(self._current_photos) if r.file_path == next_surviving_path),
                        max(0, min(first_idx, len(self._current_photos) - 1)),
                    )
                else:
                    next_row = max(0, min(first_idx, len(self._current_photos) - 1))
                self._syncing_selection = True
                try:
                    self.grid_list.select_rows_batch([next_row], clear_first=True)
                    if next_row < self.filmstrip.count():
                        self.filmstrip.setCurrentRow(next_row)
                        self.filmstrip.select_rows_batch([next_row], clear_first=True)
                    sb = self.grid_list.verticalScrollBar()
                    sb.setValue(max(0, min(saved_scroll_y, sb.maximum())))
                finally:
                    self._syncing_selection = False
                self.inspector.set_selected_photos(self._get_selected_photos() or [self._current_photos[next_row]])
                if was_loupe:
                    self.loupe_widget.display_photo_record(self._current_photos[next_row])
                    self._sync_loupe_focus_eval(self._current_photos[next_row])
                elif in_grid_view and flip_before and hasattr(self, "_grid_flip_overlay"):
                    self._grid_flip_overlay.play_reflow(self._current_photos, flip_before)
            else:
                self.inspector.set_selected_photos([])
                self.loupe_widget.set_focus_eval_result(None)
                if was_loupe:
                    self._switch_center_mode(0)

        if failed_names:
            QMessageBox.warning(
                self,
                "部分照片删除失败",
                f"以下文件未能移入系统回收站（可能正被其他程序占用）：\n" + "\n".join(failed_names[:8]),
            )

        return len(trashed_paths)

    def _apply_removed_photo_paths_to_views(
        self,
        removed_paths: set[str],
        *,
        first_idx: int = 0,
        next_surviving_path: str | None = None,
        saved_scroll_y: int | None = None,
    ) -> None:
        """Evict caches and refresh navigator/grid/loupe smoothly after DB records or disk photos are removed."""
        if not removed_paths:
            return
        if saved_scroll_y is None:
            saved_scroll_y = self.grid_list.verticalScrollBar().value()

        self.loupe_widget.release_file_handles(removed_paths)
        for k in [k for k in self._qimage_cache if k[0] in removed_paths]:
            self._qimage_cache.pop(k, None)
        self._evict_card_icon_cache_for_paths(removed_paths)

        was_loupe = self.center_stack.currentIndex() == 1
        sel_paths = {next_surviving_path} if next_surviving_path else None
        if self._disk_preview_mode:
            if self._raw_disk_records:
                self._raw_disk_records = [r for r in self._raw_disk_records if r.file_path not in removed_paths]
                self._raw_disk_total_count = max(0, self._raw_disk_total_count - len(removed_paths))
                self._rebuild_disk_preview_from_cache(
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                )
            else:
                remaining = [r for r in self._current_photos if r.file_path not in removed_paths]
                self._apply_photo_stacks(remaining)
                self.lbl_view_count.setText(f"共 {len(self._current_photos)} 张")
                self._populate_grid_items(
                    preserve_selection=False,
                    explicit_selected_paths=sel_paths,
                    restore_scroll_y=saved_scroll_y,
                )
            self.navigator.refresh()
        else:
            self.navigator.refresh()
            self._reload_grid(
                explicit_selected_paths=sel_paths,
                restore_scroll_y=saved_scroll_y,
            )
            if self.center_stack.currentIndex() == 2:
                self.field_guide_view.refresh()

        if self._current_photos:
            if next_surviving_path:
                next_row = next(
                    (i for i, r in enumerate(self._current_photos) if r.file_path == next_surviving_path),
                    max(0, min(first_idx, len(self._current_photos) - 1)),
                )
            else:
                next_row = max(0, min(first_idx, len(self._current_photos) - 1))
            self._syncing_selection = True
            try:
                self.grid_list.select_rows_batch([next_row], clear_first=True)
                if next_row < self.filmstrip.count():
                    self.filmstrip.setCurrentRow(next_row)
                    self.filmstrip.select_rows_batch([next_row], clear_first=True)
                sb = self.grid_list.verticalScrollBar()
                sb.setValue(max(0, min(saved_scroll_y, sb.maximum())))
            finally:
                self._syncing_selection = False
            self.inspector.set_selected_photos(self._get_selected_photos() or [self._current_photos[next_row]])
            if was_loupe:
                self.loupe_widget.display_photo_record(self._current_photos[next_row])
                self._sync_loupe_focus_eval(self._current_photos[next_row])
        else:
            self.inspector.set_selected_photos([])
            self.loupe_widget.set_focus_eval_result(None)
            if was_loupe:
                self._switch_center_mode(0)

    def _cleanup_missing_photo_on_open(self, photo: PhotoRecord) -> bool:
        """Clean up a missing photo record discovered when the user manually opens it.

        Returns True when the record was missing (cleaned or warned) so callers stop normal open.
        """
        if not photo.file_path or os.path.isfile(photo.file_path):
            return False

        st = self._stack_by_primary_path.get(photo.file_path)
        members = list(st.members) if st is not None else [photo]
        mounted_missing, unmounted_missing = partition_missing_opened_records(photo, stack_members=members)

        # Case 1: Indexed photo record(s) whose files were deleted on a mounted drive -> auto-clean immediately
        if mounted_missing:
            if self._cleaning_missing_guard:
                return True
            self._cleaning_missing_guard = True
            try:
                removed_paths = {r.file_path for r in mounted_missing}
                first_idx = next(
                    (i for i, r in enumerate(self._current_photos) if r.file_path == photo.file_path),
                    0,
                )
                next_surviving_path: str | None = None
                for idx in range(first_idx + 1, len(self._current_photos)):
                    cand = self._current_photos[idx]
                    if cand.file_path not in removed_paths:
                        next_surviving_path = cand.file_path
                        break
                if next_surviving_path is None:
                    for idx in range(first_idx - 1, -1, -1):
                        cand = self._current_photos[idx]
                        if cand.file_path not in removed_paths:
                            next_surviving_path = cand.file_path
                            break

                res = cleanup_missing_photo_records(self.db, mounted_missing, thumb_dir=self.thumbnail_dir)
                if res.removed_photo_ids:
                    self.undo_manager.prune_photo_ids(res.removed_photo_ids)
                self._apply_removed_photo_paths_to_views(
                    removed_paths,
                    first_idx=first_idx,
                    next_surviving_path=next_surviving_path,
                )
                names = "、".join(r.file_name for r in mounted_missing[:3])
                if len(mounted_missing) > 3:
                    names += f" 等 {len(mounted_missing)} 项"
                self._notify_toast(
                    f"🧹 原文件已不存在，已自动清理 {res.removed_db_count} 条失效图库记录：{names}",
                    duration_ms=3400,
                )
            finally:
                self._cleaning_missing_guard = False
            return True

        # Case 2: Indexed photo on an unmounted external/network drive -> protect DB record, notify user
        if unmounted_missing:
            self.loupe_widget.display_photo_record(photo)
            self.loupe_widget.set_focus_eval_result(None)
            self._notify_toast(
                f"⚠ 所在磁盘未挂载（{photo.file_name}），已跳过自动清理；如需强制移除请使用「工具箱 → 扫描并清理缺失原文件记录」",
                duration_ms=4200,
            )
            return True

        # Case 3: Unimported disk-preview file deleted outside app -> evict from active disk view
        if photo.photo_id is None and is_volume_mounted(photo.file_path):
            if self._cleaning_missing_guard:
                return True
            self._cleaning_missing_guard = True
            try:
                first_idx = next(
                    (i for i, r in enumerate(self._current_photos) if r.file_path == photo.file_path),
                    0,
                )
                self._apply_removed_photo_paths_to_views({photo.file_path}, first_idx=first_idx)
                self._notify_toast(f"🧹 原文件已不存在，已从当前目录视图移除：{photo.file_name}", duration_ms=3000)
            finally:
                self._cleaning_missing_guard = False
            return True

        return False

    def _display_photo_in_loupe(self, photo: PhotoRecord, *, auto_clean_missing: bool = True) -> bool:
        """Display *photo* in Loupe; if manually opened and missing on disk, clean up automatically."""
        if auto_clean_missing and self._cleanup_missing_photo_on_open(photo):
            return False
        self.loupe_widget.display_photo_record(photo)
        self._sync_loupe_focus_eval(photo)
        return True

    def open_missing_photos_cleanup_dialog(self) -> None:
        """Open the interactive Missing Source Photos audit & cleanup dialog."""
        dlg = MissingPhotosCleanupDialog(self.db, self.thumbnail_dir, parent=self)
        dlg.records_cleaned.connect(self._on_missing_records_cleaned)
        dlg.exec()

    def _on_missing_records_cleaned(self, result: CleanupResult) -> None:
        if result.removed_db_count <= 0:
            return
        if result.removed_photo_ids:
            self.undo_manager.prune_photo_ids(result.removed_photo_ids)
        self._apply_removed_photo_paths_to_views(set(result.removed_file_paths))
        thumb_note = f"及 {result.removed_thumb_count} 个残留缩略图" if result.removed_thumb_count else ""
        self._notify_toast(
            f"✓ 已清理 {result.removed_db_count} 条缺失原文件记录{thumb_note}",
            duration_ms=3400,
        )

    def _refresh_loupe_from_selection(self) -> None:
        selected = self._get_selected_photos()
        target = selected[0] if selected else (self._current_photos[0] if self._current_photos else None)
        if target is not None:
            self._display_photo_in_loupe(target, auto_clean_missing=True)
        else:
            self.loupe_widget.set_focus_eval_result(None)

    def _step_photo(self, delta: int) -> None:
        if self._focus_in_text_editor() or not self._current_photos:
            return
        mode = self.center_stack.currentIndex()
        if mode == 2:
            # Never hijack arrow keys in Field Guide view
            return
        if mode == 0:
            # Move selection directly in Grid view without triggering hidden Loupe decoding
            sel_rows = sorted(it.row for it in self.grid_list.selectedItems())
            cur_row = sel_rows[0] if sel_rows else max(0, self.grid_list.currentRow())
            next_row = max(0, min(len(self._current_photos) - 1, cur_row + delta))
            if next_row != cur_row or not sel_rows:
                self.grid_list.select_rows_batch([next_row], clear_first=True)
                it = self.grid_list.item(next_row)
                if it is not None:
                    self.grid_list.scrollToItem(it)
            return
        row = self.filmstrip.currentRow()
        if row < 0:
            row = 0
        next_row = max(0, min(len(self._current_photos) - 1, row + delta))
        if next_row != row:
            self.filmstrip.setCurrentRow(next_row)

    def _is_grid_row_burst_stacked(self, row: int) -> bool:
        if not (0 <= row < len(self._current_photos)):
            return False
        photo = self._current_photos[row]
        st = self._stack_by_primary_path.get(photo.file_path)
        if st is None and 0 <= row < len(self._current_stacks):
            st = self._current_stacks[row]
        return bool(st is not None and st.is_in_burst_group)

    def _evict_card_icon_cache_for_paths(self, paths: set[str]) -> None:
        """Remove cached rendered card icons ONLY for modified file paths instead of clearing the whole grid cache."""
        if not paths or not self._card_icon_cache:
            return
        stale_keys = [k for k in self._card_icon_cache if k and k[0] in paths]
        for k in stale_keys:
            self._card_icon_cache.pop(k, None)

    def _can_refresh_library_in_place(self, modified_ids: list[int], modified_kind: str) -> bool:
        """Return True when modified records can be refreshed in-place without a full library SQLite re-query."""
        if not modified_ids or not modified_kind or not self._current_photos:
            return False
        if self._is_species_classification_view():
            return False
        if self.search_box.text().strip():
            return False
        q = self._base_query
        if modified_kind in ("species", "species_and_location"):
            if (
                q.has_bird is not None
                or q.unassigned_species_only
                or q.species
                or q.exact_species_cn
                or q.exact_order_cn
                or q.exact_family_cn
                or q.review_status is not None
                or q.only_reviewed
                or q.rejected_only
            ):
                return False
            sort_key = str(self.combo_sort.currentData() or "")
            if sort_key == "species_taxonomy":
                return False
        if modified_kind in ("location", "species_and_location"):
            if q.location_key or q.location_province or q.location_city:
                return False
        if modified_kind == "attr":
            if (
                q.min_rating is not None
                or q.max_rating is not None
                or q.pick_only
                or q.include_rejected
                or q.rejected_only
                or q.date_prefix
                or q.undated_only
                or q.date_from
                or q.date_to
            ):
                return False
            sort_key = str(self.combo_sort.currentData() or "")
            if sort_key in ("rating_desc", "taken_at_desc", "taken_at_asc"):
                return False
        return True

    def _apply_in_place_photo_refresh(self, target_ids: list[int] | None = None) -> None:
        """Batch-fetch updated PhotoRecords in ONE SQLite query and refresh only affected grid/stack rows."""
        if target_ids is not None:
            id_set = {int(pid) for pid in target_ids if pid is not None}
        else:
            id_set = {
                int(p.photo_id)
                for p in self._current_photos
                if p.photo_id is not None
            }
            for st in self._stack_by_primary_path.values():
                for m in st.members:
                    if m.photo_id is not None:
                        id_set.add(int(m.photo_id))

        if not id_set:
            return

        fresh_map = self.db.get_photos_by_ids(list(id_set), include_detections=False)
        changed_rows: list[int] = []
        changed_paths: set[str] = set()

        for idx, rec in enumerate(self._current_photos):
            row_changed = False
            if rec.photo_id is not None and rec.photo_id in fresh_map:
                fresh = fresh_map[rec.photo_id]
                if not fresh.thumbnail_path and rec.thumbnail_path:
                    fresh.thumbnail_path = rec.thumbnail_path
                self._current_photos[idx] = fresh
                changed_paths.add(fresh.file_path)
                row_changed = True

            st = self._stack_by_primary_path.get(rec.file_path)
            if st is not None:
                for m_idx, member in enumerate(st.members):
                    if member.photo_id is not None and member.photo_id in fresh_map:
                        mf = fresh_map[member.photo_id]
                        if not mf.thumbnail_path and member.thumbnail_path:
                            mf.thumbnail_path = member.thumbnail_path
                        st.members[m_idx] = mf
                        if st.primary.file_path == mf.file_path:
                            st.primary = mf
                        row_changed = True
                        changed_paths.add(st.primary.file_path)
                for fr in st.frames:
                    if fr.primary.photo_id is not None and fr.primary.photo_id in fresh_map:
                        fp_fresh = fresh_map[fr.primary.photo_id]
                        if not fp_fresh.thumbnail_path and fr.primary.thumbnail_path:
                            fp_fresh.thumbnail_path = fr.primary.thumbnail_path
                        fr.primary = fp_fresh
                        row_changed = True
                    for fm_idx, fm in enumerate(fr.members):
                        if fm.photo_id is not None and fm.photo_id in fresh_map:
                            fmf = fresh_map[fm.photo_id]
                            if not fmf.thumbnail_path and fm.thumbnail_path:
                                fmf.thumbnail_path = fm.thumbnail_path
                            fr.members[fm_idx] = fmf
                            row_changed = True

            if row_changed:
                changed_rows.append(idx)

        if self._last_unfiltered_records:
            for u_idx, u_rec in enumerate(self._last_unfiltered_records):
                if u_rec.photo_id is not None and u_rec.photo_id in fresh_map:
                    uf = fresh_map[u_rec.photo_id]
                    if not uf.thumbnail_path and u_rec.thumbnail_path:
                        uf.thumbnail_path = u_rec.thumbnail_path
                    self._last_unfiltered_records[u_idx] = uf

        if changed_rows:
            if self._raw_disk_records:
                for r_idx, raw_rec in enumerate(self._raw_disk_records):
                    if raw_rec.photo_id is not None and raw_rec.photo_id in fresh_map:
                        rf = fresh_map[raw_rec.photo_id]
                        if not rf.thumbnail_path and raw_rec.thumbnail_path:
                            rf.thumbnail_path = raw_rec.thumbnail_path
                        self._raw_disk_records[r_idx] = rf
            self._evict_card_icon_cache_for_paths(changed_paths)
            self._grid_model.notify_rows_icon_changed(changed_rows)
            self._filmstrip_model.notify_rows_icon_changed(changed_rows)
            if hasattr(self, "species_scrubber"):
                self.species_scrubber.set_photos(self._current_photos)
                self._sync_grid_species_scrubber(show_badge=False)

        selected = self._get_selected_photos()
        self.inspector.set_selected_photos(selected)
        if self.center_stack.currentIndex() == 1 and selected:
            self.loupe_widget.display_photo_record(selected[0])

    def _on_photos_modified(self, status_msg: str = "") -> None:
        if status_msg:
            self._notify_toast(status_msg)
        modified_ids, modified_kind = self.inspector.consume_last_modified_meta()
        self.navigator.refresh()

        if self._disk_preview_mode:
            # Refresh ONLY edited records in ONE batch query without losing disk grid scroll or selection!
            self._apply_in_place_photo_refresh(modified_ids if modified_ids else None)
            return

        if self._can_refresh_library_in_place(modified_ids, modified_kind):
            self._apply_in_place_photo_refresh(modified_ids)
            return

        self._reload_grid()

    def _on_albums_changed(self) -> None:
        self.navigator.refresh()
        self.inspector.refresh_completers()
        self.inspector.set_selected_photos(self._get_selected_photos())

    def _open_location_manager_dialog(self) -> None:
        selected = self._get_selected_photos()
        active_gps: tuple[float, float] | None = None
        for p in selected:
            if p.exif.gps_lat is not None and p.exif.gps_lon is not None:
                active_gps = (p.exif.gps_lat, p.exif.gps_lon)
                break

        dlg = LocationManagerDialog(
            self,
            self.ebird_service,
            active_photo_gps=active_gps,
            has_selected_photos=len(selected) > 0,
        )
        dlg.favorites_changed.connect(self._on_albums_changed)
        dlg.locations_merged.connect(self.refresh_all)
        dlg.apply_location_requested.connect(
            lambda name, lid, lat, lng, prov="", city="": self.inspector.apply_external_location(
                name, lid, lat, lng, prov, city
            )
        )
        dlg.exec()

    def _open_checklist_manager_dialog(self, initial_date: str = "", initial_loc: str = "") -> None:
        selected = self._get_selected_photos()
        if not initial_date and selected:
            initial_date = selected[0].taken_date or ""
        if not initial_loc and selected:
            initial_loc = selected[0].location_name or ""

        dlg = ChecklistManagerDialog(
            self,
            self.checklist_service,
            initial_date=initial_date,
            initial_location=initial_loc,
        )
        dlg.checklists_changed.connect(self._on_albums_changed)
        dlg.jump_to_date_requested.connect(self._jump_to_date_photos)
        dlg.exec()

    def _jump_to_date_photos(self, obs_date: str) -> None:
        self._disk_preview_mode = False
        self._field_guide_return_state = None
        self._field_guide_return_species = ""
        self.btn_back_to_guide.setVisible(False)
        self._base_query = FilterQuery(date_prefix=obs_date)
        self._current_view_title = f"观鸟记录日：{obs_date}"
        self._switch_center_mode(0)
        self._reload_grid()

    # ---------------- Live Disk Browser Preview Mode (100% Async) ----------------

    def _on_disk_folder_preview(self, folder_path: str) -> None:
        self._disk_preview_mode = True
        self._disk_preview_folder = folder_path
        self._field_guide_return_state = None
        self._field_guide_return_species = ""
        self._current_view_title = f"🖴 浏览磁盘：{folder_path}（双击可放大看图，点击左侧导入可归档分类）"
        self.btn_back_to_guide.setVisible(False)
        if self.center_stack.currentIndex() == 2:
            self._switch_center_mode(0)
        self._start_async_disk_scan(Path(folder_path))

    def _start_async_disk_scan(self, folder: Path) -> None:
        self._view_request_id += 1
        req_id = self._view_request_id
        self._clear_burst_hover_scrub()
        self._cancel_active_view_workers()

        self.grid_list.clear()
        self.filmstrip.clear()
        self._current_photos = []
        self._photo_row_by_path = {}
        self.lbl_view_header.setText(f"🖴 正在快速扫描目录：{folder} ...")
        self.lbl_view_count.setText("读取中...")

        worker = DiskFolderScanWorker(req_id, folder, self.db_path, max_items=20_000)
        worker.folder_scanned.connect(self._on_disk_folder_scanned)
        worker.scan_failed.connect(self._on_disk_scan_failed)
        self._active_scan_worker = worker
        self._worker_tracker.start(worker)

    @staticmethod
    def _photo_effective_time_key(rec: PhotoRecord) -> tuple[str, int, str]:
        raw_ta = (rec.exif.taken_at or "").strip()
        m_date = (rec.manual_date or "").strip()
        if m_date and raw_ta[:10] != m_date:
            ts = m_date + (raw_ta[10:] if len(raw_ta) > 10 else "T00:00:00")
        elif raw_ta:
            ts = raw_ta
        elif (rec.taken_date or "").strip():
            ts = rec.taken_date.strip() + "T00:00:00"
        elif rec.file_mtime and rec.file_mtime > 0:
            ts = datetime.fromtimestamp(rec.file_mtime).strftime("%Y-%m-%dT%H:%M:%S")
        else:
            ts = ""
        ms = int(rec.exif.taken_at_ms or 0)
        return (ts, ms, rec.file_name.lower())

    def _rebuild_disk_preview_from_cache(
        self,
        *,
        preserve_selection: bool = False,
        explicit_selected_paths: set[str] | None = None,
        restore_scroll_y: int | None = None,
        anchor_path: str | None = None,
        anchor_viewport_y: int | None = None,
    ) -> None:
        """Rebuild stacks & grid in Disk Preview Mode synchronously from RAM cache (0ms, zero disk rescan)."""
        records = list(self._raw_disk_records)
        sort_key = str(self.combo_sort.currentData() or "taken_at_desc")
        if sort_key == "taken_at_desc":
            records.sort(key=self._photo_effective_time_key, reverse=True)
        elif sort_key == "taken_at_asc":
            records.sort(key=self._photo_effective_time_key, reverse=False)
        elif sort_key == "name_asc":
            records.sort(key=lambda r: r.file_name.lower())
        elif sort_key == "species_taxonomy":
            records = sort_photos_by_species_taxonomy(records, self.taxonomy, rank_maps=self._taxonomy_rank_maps)
        self._last_unfiltered_records = list(records)
        filtered = self._apply_focus_filter_to_records(records)
        total_count = max(len(filtered), self._raw_disk_total_count) if self._focus_filter == "all" else len(filtered)
        pair_count, burst_count = self._apply_photo_stacks(filtered)
        if pair_count > 0 or burst_count > 0:
            self.lbl_view_count.setText(
                self._format_view_count_text(len(self._current_photos), total_count, pair_count, burst_count)
            )
        elif total_count > len(filtered):
            self.lbl_view_count.setText(f"显示前 {len(filtered)} / 共 {total_count} 张")
        else:
            set_odometer_label_text(self.lbl_view_count, f"共 {len(filtered)} 张")
        self._refresh_focus_filter_bar()
        self._populate_grid_items(
            preserve_selection=preserve_selection,
            explicit_selected_paths=explicit_selected_paths,
            restore_scroll_y=restore_scroll_y,
            anchor_path=anchor_path,
            anchor_viewport_y=anchor_viewport_y,
        )

    def _delete_disk_folder_to_trash(self, folder_path: str, *, skip_confirm: bool = False) -> bool:
        """Move a folder selected in the Disk Browser sidebar to the OS Recycle Bin and sync DB/UI."""
        raw = (folder_path or "").strip()
        if not raw:
            return False
        folder = Path(raw)
        if not folder.exists() or not folder.is_dir():
            self.navigator.fs_tree.remove_folder_node(raw)
            return False
        try:
            resolved = folder.resolve()
        except OSError:
            resolved = folder
        if resolved.parent == resolved:
            QMessageBox.warning(self, "无法删除", "不允许删除磁盘根目录。")
            return False

        if not skip_confirm:
            ans = QMessageBox.question(
                self,
                "确认删除文件夹",
                f"确定要将文件夹「{resolved.name}」移入系统回收站吗？\n\n"
                f"路径：{resolved}\n\n"
                "该文件夹及其中的全部照片/子文件将一并移入系统回收站，并从图库索引中移除。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False

        norm_target = os.path.normcase(os.path.normpath(str(resolved)))
        prefix = norm_target if norm_target.endswith(os.sep) else norm_target + os.sep

        # Release view/thumbnail file handles before calling moveToTrash (keep background imports alive)
        self._cancel_and_wait_view_workers(800)

        release_set = {
            p.file_path
            for p in self._current_photos
            if os.path.normcase(os.path.normpath(p.file_path)).startswith(prefix)
        }
        if release_set:
            self.loupe_widget.release_file_handles(release_set)

        if not bool(QFile.moveToTrash(str(resolved))):
            QMessageBox.warning(
                self,
                "删除文件夹失败",
                f"未能将文件夹移入系统回收站（可能正被其他程序占用）：\n{resolved}",
            )
            return False

        # Clean up DB records, thumbnail caches, and left Disk Browser tree node
        self.db.delete_photos_under_folder(str(resolved))
        stale_qkeys = [
            k for k in self._qimage_cache if os.path.normcase(os.path.normpath(k[0])).startswith(prefix)
        ]
        for k in stale_qkeys:
            self._qimage_cache.pop(k, None)
        stale_ckeys = [
            k for k in self._card_icon_cache if k and os.path.normcase(os.path.normpath(str(k[0]))).startswith(prefix)
        ]
        for k in stale_ckeys:
            self._card_icon_cache.pop(k, None)

        self.navigator.fs_tree.remove_folder_node(str(resolved))
        self.navigator.clear_deleted_disk_folder(str(resolved))
        self.navigator.refresh()

        if self._disk_preview_mode and self._disk_preview_folder:
            cur_norm = os.path.normcase(os.path.normpath(self._disk_preview_folder))
            if cur_norm == norm_target or cur_norm.startswith(prefix):
                parent_dir = resolved.parent
                if parent_dir.exists() and parent_dir != resolved:
                    self._on_disk_folder_preview(str(parent_dir))
                else:
                    self._disk_preview_folder = ""
                    self._raw_disk_records = []
                    self._raw_disk_total_count = 0
                    self._current_stacks = []
                    self._current_photos = []
                    self._photo_row_by_path = {}
                    self._stack_by_primary_path = {}
                    self.grid_list.clear()
                    self.filmstrip.clear()
                    self.inspector.set_selected_photos([])
                    self._current_view_title = "🖴 浏览磁盘"
                    self.lbl_view_header.setText(self._current_view_title)
                    self.lbl_view_count.setText("共 0 张")
        else:
            saved_y = self.grid_list.verticalScrollBar().value()
            self._reload_grid(restore_scroll_y=saved_y)

        self._notify_toast(f"✓ 已将文件夹「{resolved.name}」移入回收站")
        return True

    # ---------------- Cross-Photo Metadata Copy / Paste (Ctrl+Shift+C / Ctrl+Shift+V) ----------------

    def _shortcut_copy_metadata(self) -> None:
        if self._focus_in_text_editor():
            return
        mode = self.center_stack.currentIndex()
        if mode not in (0, 1):
            return
        self.copy_photo_metadata(from_filmstrip=(mode == 1), interactive=True)

    def _shortcut_paste_metadata(self) -> None:
        if self._focus_in_text_editor():
            return
        mode = self.center_stack.currentIndex()
        if mode not in (0, 1):
            return
        self.paste_photo_metadata(from_filmstrip=(mode == 1))

    def _append_metadata_clipboard_menu(
        self,
        menu: QMenu,
        selected: list[PhotoRecord],
        *,
        from_filmstrip: bool = False,
    ) -> None:
        act_copy = QAction("📋 复制照片元数据… (Ctrl+Shift+C)", self)
        act_copy.triggered.connect(
            lambda: self.copy_photo_metadata(selected[0], from_filmstrip=from_filmstrip, interactive=True)
        )
        menu.addAction(act_copy)

        clip = self._metadata_clipboard
        if clip is not None and clip.selected_fields:
            summary = clip.summary_text(self.taxonomy, max_len=36)
            paste_lbl = (
                f"📥 粘贴元数据「{summary}」到 {len(selected)} 张 (Ctrl+Shift+V)"
                if len(selected) > 1
                else f"📥 粘贴元数据「{summary}」 (Ctrl+Shift+V)"
            )
            act_paste = QAction(paste_lbl, self)
            act_paste.triggered.connect(
                lambda: self.paste_photo_metadata(selected, from_filmstrip=from_filmstrip)
            )
        else:
            act_paste = QAction("📥 粘贴照片元数据（剪贴板为空） (Ctrl+Shift+V)", self)
            act_paste.setEnabled(False)
        menu.addAction(act_paste)

    def copy_photo_metadata(
        self,
        photo: PhotoRecord | None = None,
        *,
        from_filmstrip: bool = False,
        interactive: bool = True,
    ) -> PhotoMetadataPayload | None:
        """Copy bird species, location/GPS, tags, and albums from a template photo."""
        source = photo
        if source is None:
            picks = self._get_filmstrip_selected_photos() if from_filmstrip else self._get_selected_photos()
            if not picks:
                self._notify_toast("请先选中一张样片，再按 Ctrl+Shift+C 复制元数据")
                return None
            source = picks[0]

        payload = extract_photo_metadata_payload(self.db, source, taxonomy=self.taxonomy)
        if interactive:
            dlg = CopyMetadataDialog(
                self,
                payload,
                taxonomy=self.taxonomy,
                preferred_fields=self._metadata_copy_preferred_fields,
                default_replace_tags=self._metadata_copy_replace_tags,
                default_replace_albums=self._metadata_copy_replace_albums,
            )
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            payload = dlg.build_selected_payload()
            if not payload.selected_fields:
                return None
            self._metadata_copy_preferred_fields = set(payload.selected_fields)
            self._metadata_copy_replace_tags = bool(payload.replace_tags)
            self._metadata_copy_replace_albums = bool(payload.replace_albums)

        self._metadata_clipboard = payload
        summary = payload.summary_text(self.taxonomy)
        self._notify_toast(
            f"📋 已复制元数据（{summary}）— 选中目标照片按 Ctrl+Shift+V 粘贴",
            duration_ms=2600,
        )
        return payload

    def paste_photo_metadata(
        self,
        photos: list[PhotoRecord] | None = None,
        *,
        from_filmstrip: bool = False,
    ) -> int:
        """Paste the copied metadata payload onto selected photo(s) with full Ctrl+Z undo support."""
        clip = self._metadata_clipboard
        if clip is None or not clip.selected_fields:
            self._notify_toast("剪贴板暂无已复制的照片元数据，请先选中样片按 Ctrl+Shift+C")
            return 0

        targets = list(photos) if photos is not None else (
            self._get_filmstrip_selected_photos() if from_filmstrip else self._get_selected_photos()
        )
        if not targets:
            self._notify_toast("请先选中需要粘贴元数据的目标照片")
            return 0

        ids = self.catalog.ensure_indexed(targets)
        if not ids:
            return 0

        summary = clip.summary_text(self.taxonomy)
        desc = f"粘贴元数据（{summary} · {len(ids)} 张）"
        with self.undo_manager.record(ids, desc):
            res = apply_photo_metadata_payload(self.db, ids, clip)

        updated_cnt = int(res.get("updated_count", 0))
        if updated_cnt > 0:
            self._refresh_undo_button_ui()
            self._on_photos_modified(f"✓ 已将「{summary}」粘贴至 {updated_cnt} 张照片（Ctrl+Z 可撤销）")
        return updated_cnt

    def _on_disk_folder_scanned(
        self,
        req_id: int,
        folder_path: str,
        records_obj: object,
        total_count: int,
    ) -> None:
        if req_id != self._view_request_id or not self._disk_preview_mode:
            return
        records: list[PhotoRecord] = records_obj  # type: ignore[assignment]
        self._raw_disk_records = list(records)
        self._raw_disk_total_count = int(total_count)
        self._current_view_title = f"🖴 浏览磁盘：{folder_path}（双击可放大看图，点击左侧导入可归档分类）"
        if self.center_stack.currentIndex() != 2:
            self.lbl_view_header.setText(self._current_view_title)
        self._rebuild_disk_preview_from_cache(explicit_selected_paths=None)

    def _on_disk_scan_failed(self, req_id: int, folder_path: str, err: str) -> None:
        if req_id != self._view_request_id:
            return
        self._current_view_title = f"🖴 无法访问目录：{folder_path}"
        if self.center_stack.currentIndex() != 2:
            self.lbl_view_header.setText(self._current_view_title)
        self.lbl_view_count.setText(err)

    # ---------------- Grid Context Menu ----------------

    def _on_grid_context_menu(self, pos) -> None:
        selected = self._get_selected_photos()
        if not selected:
            return

        menu = QMenu(self)
        if self.undo_manager.can_undo:
            act_undo = QAction(f"↶ 撤销：{self.undo_manager.latest_description()} (Ctrl+Z)", self)
            act_undo.triggered.connect(self.trigger_undo)
            menu.addAction(act_undo)
            menu.addSeparator()

        act_loupe = QAction("🔍 单图放大预览 (E)", self)
        act_loupe.triggered.connect(lambda: self._switch_center_mode(1))
        menu.addAction(act_loupe)

        menu.addSeparator()
        act_sp = QAction(f"🦜 批量设置鸟种 ({len(selected)} 张)...", self)
        act_loc = QAction(f"📍 批量设置观鸟点 ({len(selected)} 张)...", self)

        def _quick_sp() -> None:
            text, ok = QInputDialog.getText(self, "设置鸟种", "输入鸟种中文名或拉丁学名：")
            if ok and text.strip():
                ids = self.catalog.ensure_indexed(selected)
                if ids:
                    with self.undo_manager.record(ids, f"批量设置鸟种「{text.strip()}」"):
                        self.catalog.assign_species(ids, text.strip())
                    self._on_photos_modified(f"✓ 已设置鸟种：{text.strip()}")

        def _quick_loc() -> None:
            text, ok = QInputDialog.getText(self, "设置观鸟点", "输入拍摄地点/常用点名称或 eBird L编号：")
            if ok:
                ids = self.catalog.ensure_indexed(selected)
                if ids:
                    with self.undo_manager.record(ids, f"批量设置观鸟点「{text.strip() or '清空'}」"):
                        loc_name, lid = self.ebird_service.apply_location_to_photos(ids, text.strip())
                    tag = f" [eBird:{lid}]" if lid else ""
                    self._on_photos_modified(f"✓ 已设置观鸟点：{loc_name or '已清空'}{tag}")

        act_sp.triggered.connect(_quick_sp)
        act_loc.triggered.connect(_quick_loc)
        menu.addAction(act_sp)
        menu.addAction(act_loc)
        self._append_metadata_clipboard_menu(menu, selected, from_filmstrip=False)

        if self._is_species_classification_view():
            tag_lbl = (
                f"🏷️ 设置鸟类特征标签 ({len(selected)} 张)..."
                if len(selected) > 1
                else "🏷️ 设置鸟类特征标签..."
            )
            act_tags = QAction(tag_lbl, self)
            act_tags.triggered.connect(lambda: self.open_photo_tags_dialog(selected))
            menu.addAction(act_tags)

        albums = self.catalog.list_albums()
        if albums:
            alb_menu = menu.addMenu("🗂 加入自定义相册")
            for alb in albums:
                act_a = QAction(alb.name, self)

                def _quick_add_alb(_checked: bool = False, aid: int = alb.album_id, aname: str = alb.name) -> None:
                    ids = self.catalog.ensure_indexed(selected)
                    if ids:
                        with self.undo_manager.record(ids, f"加入相册「{aname}」"):
                            self.db.add_photos_to_album(aid, ids)
                        self._on_photos_modified(f"✓ 已加入相册「{aname}」")

                act_a.triggered.connect(_quick_add_alb)
                alb_menu.addAction(act_a)

        primaries = self._get_selected_primaries(from_filmstrip=False)
        self._append_burst_stack_menu(menu, primaries, from_filmstrip=False)
        self._append_set_guide_cover_menu(menu, primaries)

        sel_first_stack = (
            self._stack_by_primary_path.get(primaries[0].file_path) if len(primaries) == 1 else None
        )
        can_compare = len(self._current_stacks) >= 2 or (
            sel_first_stack is not None and sel_first_stack.is_in_burst_group and sel_first_stack.burst_count >= 2
        )
        if can_compare:
            cmp_lbl = (
                f"⚖️ 对比整组连拍选片 ({sel_first_stack.burst_count} 张) (C)"
                if sel_first_stack is not None and sel_first_stack.is_in_burst_group
                else "⚖️ 双图同步对比选片 (C)"
            )
            act_cmp = QAction(cmp_lbl, self)
            act_cmp.triggered.connect(lambda: self.open_compare_dialog(from_filmstrip=False))
            menu.addAction(act_cmp)

        wm_label = (
            f"🖼️ 批量生成宋韵博物志水印图 ({len(primaries)} 张)..."
            if len(primaries) > 1
            else "🖼️ 宋韵博物志水印出图..."
        )
        act_wm = QAction(wm_label, self)
        act_wm.triggered.connect(lambda: self.open_watermark_studio(primaries))
        menu.addAction(act_wm)

        share_label = (
            f"📤 社媒分享导出 ({len(primaries)} 张)..."
            if len(primaries) > 1
            else "📤 社媒分享导出..."
        )
        act_share = QAction(share_label, self)
        act_share.triggered.connect(lambda: self.open_stealth_share_dialog(primaries))
        menu.addAction(act_share)

        self._append_external_editor_menu(menu, primaries)
        self._append_repository_ingest_menu(menu, selected)

        menu.addSeparator()
        del_label = (
            f"🗑 删除选中的 {len(selected)} 张照片（移入回收站） (Delete)"
            if len(selected) > 1
            else "🗑 删除照片（移入回收站） (Delete)"
        )
        act_del = QAction(del_label, self)
        act_del.triggered.connect(
            lambda: self._delete_photos_to_trash(selected, warning_note=self._burst_delete_warning(primaries))
        )
        menu.addAction(act_del)

        menu.exec(self.grid_list.viewport().mapToGlobal(pos))

    def _on_filmstrip_context_menu(self, pos) -> None:
        item = self.filmstrip.itemAt(pos)
        if item is not None and not item.isSelected():
            self.filmstrip.clearSelection()
            item.setSelected(True)
            self.filmstrip.setCurrentItem(item)

        selected = self._get_filmstrip_selected_photos()
        if not selected:
            return
        primaries = self._get_selected_primaries(from_filmstrip=True)

        menu = QMenu(self)
        self._append_metadata_clipboard_menu(menu, selected, from_filmstrip=True)
        menu.addSeparator()
        if self._is_species_classification_view():
            tag_lbl = (
                f"🏷️ 设置鸟类特征标签 ({len(selected)} 张)..."
                if len(selected) > 1
                else "🏷️ 设置鸟类特征标签..."
            )
            act_tags = QAction(tag_lbl, self)
            act_tags.triggered.connect(lambda: self.open_photo_tags_dialog(selected))
            menu.addAction(act_tags)
        self._append_burst_stack_menu(menu, primaries, from_filmstrip=True)
        self._append_set_guide_cover_menu(menu, primaries)
        sel_first_stack = (
            self._stack_by_primary_path.get(primaries[0].file_path) if len(primaries) == 1 else None
        )
        can_compare = len(self._current_stacks) >= 2 or (
            sel_first_stack is not None and sel_first_stack.is_in_burst_group and sel_first_stack.burst_count >= 2
        )
        if can_compare:
            cmp_lbl = (
                f"⚖️ 对比整组连拍选片 ({sel_first_stack.burst_count} 张) (C)"
                if sel_first_stack is not None and sel_first_stack.is_in_burst_group
                else "⚖️ 双图同步对比选片 (C)"
            )
            act_cmp = QAction(cmp_lbl, self)
            act_cmp.triggered.connect(lambda: self.open_compare_dialog(from_filmstrip=True))
            menu.addAction(act_cmp)
        wm_label = (
            f"🖼️ 批量生成宋韵博物志水印图 ({len(primaries)} 张)..."
            if len(primaries) > 1
            else "🖼️ 宋韵博物志水印出图..."
        )
        act_wm = QAction(wm_label, self)
        act_wm.triggered.connect(lambda: self.open_watermark_studio(primaries))
        menu.addAction(act_wm)
        share_label = (
            f"📤 社媒分享导出 ({len(primaries)} 张)..."
            if len(primaries) > 1
            else "📤 社媒分享导出..."
        )
        act_share = QAction(share_label, self)
        act_share.triggered.connect(lambda: self.open_stealth_share_dialog(primaries))
        menu.addAction(act_share)
        self._append_external_editor_menu(menu, primaries)
        self._append_repository_ingest_menu(menu, selected)
        menu.addSeparator()
        del_label = (
            f"🗑 删除选中的 {len(selected)} 张照片（移入回收站） (Delete)"
            if len(selected) > 1
            else "🗑 删除照片（移入回收站） (Delete)"
        )
        act_del = QAction(del_label, self)
        act_del.triggered.connect(
            lambda: self._delete_photos_to_trash(selected, warning_note=self._burst_delete_warning(primaries))
        )
        menu.addAction(act_del)
        menu.exec(self.filmstrip.viewport().mapToGlobal(pos))

    def _append_repository_ingest_menu(self, menu: QMenu, selected: list[PhotoRecord]) -> None:
        """Append one-click 'Ingest into Repository' action when a repository root is configured."""
        cfg = self.repo_service.load_config()
        if not cfg.is_configured or not selected:
            return
        outside = [p for p in selected if not is_path_inside_dir(p.file_path, cfg.root_dir)]
        if not outside:
            return
        mode_lbl = "移动" if cfg.default_mode == "move" else "复制"
        act_repo = QAction(f"归档入仓 · {mode_lbl} ({len(outside)} 张)...", self)
        act_repo.setIcon(get_svg_icon("archive", color=get_active_theme().text_primary, size=14))
        act_repo.triggered.connect(
            lambda _c=False, ps=list(selected): self.open_repository_dialog(selected_photos=ps, initial_tab=1)
        )
        menu.addAction(act_repo)

    def _release_file_handles_for_repo(self, paths: set[str]) -> None:
        """Stop thumbnail readers and release Loupe handles before moving/undoing files on Windows."""
        self._cancel_and_wait_view_workers(600)
        self.loupe_widget.release_file_handles(paths)
        for k in [k for k in self._qimage_cache if k[0] in paths]:
            self._qimage_cache.pop(k, None)

    def open_repository_dialog(
        self,
        *,
        selected_photos: list[PhotoRecord] | None = None,
        initial_tab: int = 0,
    ) -> None:
        """Open the Photo Repository configuration, move/copy ingest preview, and undo history dialog."""
        sel = list(selected_photos) if selected_photos is not None else self._get_selected_photos()
        dlg = RepositoryDialog(
            self,
            self.catalog,
            self.repo_service,
            selected_photos=sel,
            initial_tab=initial_tab,
            on_before_file_ops=self._release_file_handles_for_repo,
        )
        dlg.repository_changed.connect(lambda msg: self._on_photos_modified(msg))
        dlg.exec()
        if dlg.modified:
            self.refresh_all()

    def _append_burst_stack_menu(
        self,
        menu: QMenu,
        primaries: list[PhotoRecord],
        *,
        from_filmstrip: bool = False,
    ) -> None:
        """Append burst-stack expand/collapse, set cover, cull-unpicked, merge, and ungroup actions."""
        if not primaries:
            return

        sel_stacks = [
            self._stack_by_primary_path.get(p.file_path) or PhotoStack(primary=p, members=[p])
            for p in primaries
        ]

        if len(sel_stacks) == 1 and sel_stacks[0].is_in_burst_group:
            st = sel_stacks[0]
            menu.addSeparator()
            if st.is_burst_stack:
                act_toggle = QAction(f"📂 展开本组连拍 ({st.burst_count} 张) (S)", self)
            else:
                act_toggle = QAction(f"📁 收起本组连拍 ({st.burst_count} 张) (S)", self)
            act_toggle.triggered.connect(lambda _c=False, sid=st.stack_id: self.toggle_burst_stack_expanded(sid))
            menu.addAction(act_toggle)

            if st.is_expanded:
                act_cov = QAction("⭐ 设为本组连拍堆叠封面", self)
                act_cov.triggered.connect(lambda _c=False, s=st: self.set_burst_stack_cover(s))
                menu.addAction(act_cov)

            act_ungroup = QAction("🔓 拆散本组连拍堆叠", self)
            act_ungroup.triggered.connect(lambda _c=False, s=st: self.ungroup_burst_stack(s))
            menu.addAction(act_ungroup)
            menu.addSeparator()
        elif len(sel_stacks) >= 2:
            # Allow manually merging selected items into one burst stack (or ungrouping if all in same stack)
            distinct_sids = {s.stack_id for s in sel_stacks if s.is_in_burst_group}
            menu.addSeparator()
            act_merge = QAction(f"🎞️ 手动合并为连拍堆叠 ({len(sel_stacks)} 项)", self)
            act_merge.triggered.connect(lambda _c=False, ss=list(sel_stacks): self.merge_stacks_manually(ss))
            menu.addAction(act_merge)
            if len(distinct_sids) == 1 and all(s.is_in_burst_group for s in sel_stacks):
                act_ungroup = QAction("🔓 拆散当前连拍堆叠", self)
                act_ungroup.triggered.connect(lambda _c=False, s=sel_stacks[0]: self.ungroup_burst_stack(s))
                menu.addAction(act_ungroup)
            menu.addSeparator()

    def set_burst_stack_cover(self, stack: PhotoStack) -> None:
        """Pin the selected frame (and its paired RAW) as the cover of its burst stack."""
        if not stack.is_in_burst_group:
            return
        all_members = stack.group_all_members
        all_ids = self.catalog.ensure_indexed(all_members)
        cover_ids = self.catalog.ensure_indexed(stack.members)
        if all_ids and cover_ids:
            with self.undo_manager.record(all_ids, f"设连拍封面「{stack.primary.file_name}」"):
                self.db.set_stack_cover(cover_ids, all_ids)
            self._on_photos_modified(f"✓ 已将「{stack.primary.file_name}」设为本组连拍封面")

    def merge_stacks_manually(self, stacks: list[PhotoStack]) -> None:
        """Manually group selected photos/stacks into a single burst stack."""
        if len(stacks) < 2:
            return
        all_members: list[PhotoRecord] = []
        seen: set[str] = set()
        for st in stacks:
            for m in st.group_all_members if st.is_burst_stack else st.members:
                if m.file_path not in seen:
                    seen.add(m.file_path)
                    all_members.append(m)
        ids = self.catalog.ensure_indexed(all_members)
        if not ids:
            return
        token = f"m_{uuid.uuid4().hex[:10]}"
        with self.undo_manager.record(ids, f"合并手动连拍堆叠（{len(stacks)} 项）"):
            self.db.set_manual_stack(ids, token)
        if not self._stack_bursts:
            self.set_stack_bursts_enabled(True)
        self._expanded_burst_ids.discard(f"manual:{token}")
        self._on_photos_modified(f"✓ 已将 {len(stacks)} 项合并为手动连拍堆叠")

    def ungroup_burst_stack(self, stack: PhotoStack) -> None:
        """Break apart a burst stack so its frames display separately and won't auto-recollapse."""
        if not stack.is_in_burst_group:
            return
        all_members = stack.group_all_members
        ids = self.catalog.ensure_indexed(all_members)
        if not ids:
            return
        with self.undo_manager.record(ids, f"拆散连拍堆叠（{stack.burst_count} 帧）"):
            self.db.set_manual_stack(ids, UNGROUPED_STACK_TOKEN)
        self._expanded_burst_ids.discard(stack.stack_id)
        self._on_photos_modified(f"✓ 已拆散连拍堆叠（释放 {stack.burst_count} 帧）")

    def cull_unpicked_in_burst_stack(self, stack: PhotoStack) -> int:
        """Keep picked frames in a burst stack and move all unpicked frames (including paired RAWs) to Trash."""
        if not stack.frames:
            return 0
        picked_frames = [fr for fr in stack.frames if any(m.pick_flag > 0 for m in fr.members)]
        unpicked_frames = [fr for fr in stack.frames if not any(m.pick_flag > 0 for m in fr.members)]
        if not picked_frames or not unpicked_frames:
            return 0

        to_delete: list[PhotoRecord] = []
        seen: set[str] = set()
        for fr in unpicked_frames:
            for m in fr.members:
                if m.file_path not in seen:
                    seen.add(m.file_path)
                    to_delete.append(m)

        note = (
            f"✨ 连拍快速清理：将保留本组已标记「留片」的 {len(picked_frames)} 帧，"
            f"并把其余 {len(unpicked_frames)} 帧（共 {len(to_delete)} 个文件）移入回收站。\n\n"
        )
        return self._delete_photos_to_trash(to_delete, warning_note=note)

    def _append_set_guide_cover_menu(self, menu: QMenu, selected: list[PhotoRecord]) -> bool:
        """Append 'Set as Field Guide Cover' action(s) when a single species-tagged photo is selected."""
        if len(selected) != 1:
            return False
        photo = selected[0]
        species_names = [s for s in photo.all_species_cn if s and s != "未知鸟种"]
        if not species_names:
            return False

        if len(species_names) == 1:
            sp = species_names[0]
            cur_cover = self.db.get_species_cover_photo_id(sp, aliases=self.taxonomy.aliases_for_cn(sp))
            is_cur = photo.photo_id is not None and cur_cover == photo.photo_id
            if is_cur:
                act_crop = QAction(f"✂️ 调整「{sp}」图鉴封面裁切...", self)
                act_crop.triggered.connect(
                    lambda _checked=False, p=photo, s=sp: self.set_photo_as_field_guide_cover(
                        p, s, open_crop_dialog=True
                    )
                )
                menu.addAction(act_crop)
                act = QAction(f"✓ 已是「{sp}」图鉴封面（点击取消自定义）", self)
                act.triggered.connect(lambda _checked=False, s=sp: self.clear_field_guide_cover(s))
                menu.addAction(act)
            else:
                act = QAction(f"🖼️ 设为「{sp}」图鉴封面（可裁切）...", self)
                act.triggered.connect(
                    lambda _checked=False, p=photo, s=sp: self.set_photo_as_field_guide_cover(
                        p, s, open_crop_dialog=True
                    )
                )
                menu.addAction(act)
            return True

        cover_menu = menu.addMenu("🖼️ 设为图鉴封面")
        for sp in species_names:
            cur_cover = self.db.get_species_cover_photo_id(sp, aliases=self.taxonomy.aliases_for_cn(sp))
            is_cur = photo.photo_id is not None and cur_cover == photo.photo_id
            if is_cur:
                act_crop = QAction(f"✂️ 调整「{sp}」封面裁切...", self)
                act_crop.triggered.connect(
                    lambda _checked=False, p=photo, s=sp: self.set_photo_as_field_guide_cover(
                        p, s, open_crop_dialog=True
                    )
                )
                cover_menu.addAction(act_crop)
                act = QAction(f"✓ 已是「{sp}」封面（取消）", self)
                act.triggered.connect(lambda _checked=False, s=sp: self.clear_field_guide_cover(s))
                cover_menu.addAction(act)
            else:
                act = QAction(f"设为「{sp}」图鉴封面（可裁切）...", self)
                act.triggered.connect(
                    lambda _checked=False, p=photo, s=sp: self.set_photo_as_field_guide_cover(
                        p, s, open_crop_dialog=True
                    )
                )
                cover_menu.addAction(act)
        return True

    def set_photo_as_field_guide_cover(
        self,
        photo: PhotoRecord,
        species_cn: str,
        *,
        crop_rect: tuple[float, float, float, float] | None = None,
        open_crop_dialog: bool = False,
    ) -> bool:
        """Pin *photo* (optionally cropped via interactive dialog) as the Field Guide cover for *species_cn*."""
        ids = self.catalog.ensure_indexed([photo])
        if not ids:
            return False
        pid = ids[0]
        eff_crop = crop_rect

        if open_crop_dialog:
            from bird_gallery.gui.cover_crop_dialog import CoverCropDialog
            from bird_gallery.paths import resolve_best_preview_path

            src_path: Path | None = Path(photo.file_path) if photo.file_path and Path(photo.file_path).is_file() else None
            if src_path is None:
                src_path = resolve_best_preview_path(
                    photo.thumbnail_path,
                    photo.file_path,
                    thumbnail_dir=self.catalog.config.thumbnail_dir,
                )
            if src_path is not None:
                sp_aliases = self.taxonomy.aliases_for_cn(species_cn)
                existing_info = self.db.get_species_cover_info(species_cn, aliases=sp_aliases)
                init_crop = existing_info[1] if (existing_info is not None and existing_info[0] == pid) else None
                taxon = self.taxonomy.lookup_by_cn(species_cn)
                dlg = CoverCropDialog(
                    self,
                    src_path,
                    species_cn,
                    scientific_name=taxon.scientific_name if taxon else "",
                    family_cn=taxon.family_cn if taxon else "",
                    initial_crop=init_crop,
                )
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    return False
                eff_crop = dlg.selected_crop()

        self.db.set_species_cover(species_cn, pid, crop_rect=eff_crop, aliases=self.taxonomy.aliases_for_cn(species_cn))
        self.field_guide_view.invalidate_cache()
        if self.center_stack.currentIndex() == 2:
            self.field_guide_view.refresh()
        crop_note = "（已裁切选区）" if eff_crop is not None else ""
        msg = f"✓ 已将「{photo.file_name}」设为「{species_cn}」图鉴封面{crop_note}"
        self.lbl_status.setText(msg)
        self._notify_toast(msg)
        return True

    def clear_field_guide_cover(self, species_cn: str) -> None:
        """Clear custom Field Guide cover for *species_cn* so it falls back to automatic selection."""
        self.db.clear_species_cover(species_cn, aliases=self.taxonomy.aliases_for_cn(species_cn))
        self.field_guide_view.invalidate_cache()
        if self.center_stack.currentIndex() == 2:
            self.field_guide_view.refresh()
        self.lbl_status.setText(f"↺ 已恢复「{species_cn}」默认图鉴封面")

    # ---------------- Import & Export Dialogs ----------------

    def _open_archive_import_dialog(self) -> None:
        dlg = ArchiveImportDialog(self, self.catalog)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            summary = dlg.import_summary()
            self._disk_preview_mode = False
            self._base_query = FilterQuery()
            self._current_view_title = "全部照片"
            self.navigator.tabs.setCurrentIndex(0)
            self.refresh_all()
            if summary is not None:
                self.lbl_status.setText(
                    f"已整理归档完成：共 {summary.total_files} 张（新入库 {summary.processed}，更新 {summary.updated_existing}），"
                    f"补全鸟种 {summary.species_filled} 张，匹配观鸟点 {summary.location_filled} 张（耗时 {summary.elapsed_seconds:.1f}s）"
                )

    def _prompt_import_folder(self) -> None:
        choice_dlg = ImportModeChoiceDialog(self)
        if choice_dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if choice_dlg.chosen_mode == "organized":
            self._open_archive_import_dialog()
        elif choice_dlg.chosen_mode == "unorganized":
            self._prompt_import_unorganized_folder()

    def _prompt_import_unorganized_folder(self) -> None:
        picker = FastFolderPickerDialog(self, "选择要导入图库的照片文件夹")
        if picker.exec() == QDialog.DialogCode.Accepted:
            folder = picker.selected_folder()
            if folder:
                self._start_import_folder_with_dialog(folder)

    def _start_import_folder_with_dialog(self, folder_str: str) -> None:
        if self._import_worker and self._import_worker.isRunning():
            QMessageBox.information(self, "正在导入", "当前已有导入任务正在后台运行，请稍候。")
            return

        folder = Path(folder_str)
        dlg = ImportFolderDialog(self, folder, self.catalog)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        raw_loc_data = dlg.combo_location.currentData()
        if isinstance(raw_loc_data, str) and raw_loc_data and dlg.combo_location.currentText().startswith("⭐"):
            default_loc = raw_loc_data
        else:
            default_loc = dlg.combo_location.currentText().strip()
        default_alb = dlg.combo_album.currentData()

        self.statusBar().setVisible(True)
        self.lbl_status.setVisible(True)
        self.import_progress.setVisible(True)
        self.import_progress.setRange(0, 0)
        self.btn_import.setEnabled(False)
        if hasattr(self, "_import_btn_morph"):
            self._import_btn_morph.set_loading("导入中…")

        worker = ImportFolderWorker(
            self.db_path,
            self.thumbnail_dir,
            folder,
            default_location=default_loc,
            default_album_id=default_alb,
        )
        worker.progress_changed.connect(self._on_import_progress)
        worker.import_finished.connect(self._on_import_finished)
        worker.import_failed.connect(self._on_import_failed)
        self._import_worker = worker
        self._worker_tracker.start(worker)

    def _on_import_progress(self, current: int, total: int, msg: str) -> None:
        self.import_progress.setRange(0, max(1, total))
        self.import_progress.setValue(current)
        self.lbl_status.setText(f"[{current}/{total}] {msg}")

    def _on_import_finished(self, summary_obj: object) -> None:
        self.import_progress.setVisible(False)
        self.lbl_status.setVisible(False)
        self.statusBar().setVisible(False)
        self.btn_import.setEnabled(True)
        if hasattr(self, "_import_btn_morph"):
            self._import_btn_morph.set_success("✓ 导入完成")
        summary: ScanSummary = summary_obj  # type: ignore[assignment]
        self._disk_preview_mode = False
        self._base_query = FilterQuery()
        self._current_view_title = "全部照片"
        self._field_guide_return_state: dict[str, object] | None = None
        self.navigator.tabs.setCurrentIndex(0)
        self.refresh_all()
        done_msg = (
            f"导入完成：共发现 {summary.total_discovered} 张，新增处理 {summary.processed} 张，"
            f"跳过未变 {summary.skipped_existing} 张（耗时 {summary.elapsed_seconds:.1f}s）"
        )
        self._notify_toast(done_msg, duration_ms=3600)

    def _on_import_failed(self, err: str) -> None:
        self.import_progress.setVisible(False)
        self.lbl_status.setVisible(False)
        if hasattr(self, "_import_btn_morph"):
            self._import_btn_morph.reset()
        self.statusBar().setVisible(False)
        self.btn_import.setEnabled(True)
        QMessageBox.critical(self, "导入失败", err)

    def _shortcut_compare_photos(self) -> None:
        fw = self.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            return
        if self.center_stack.currentIndex() in (0, 1):
            self.open_compare_dialog(from_filmstrip=(self.center_stack.currentIndex() == 1))

    def _shortcut_toggle_exposure_tool(self) -> None:
        if self._focus_in_text_editor():
            return
        self.toggle_exposure_tool()

    def toggle_exposure_tool(self, visible: bool | None = None) -> None:
        """Open/toggle the non-destructive Quick Exposure & Shadow Boost mini-tool in Loupe view."""
        if self.center_stack.currentIndex() != 1:
            if not self._get_selected_photos():
                self._notify_toast("请先选中一张照片再开启曝光提亮")
                return
            self._switch_center_mode(1)
            self.loupe_widget.toggle_exposure_tool(True if visible is None else visible)
            return
        self.loupe_widget.toggle_exposure_tool(visible)

    def trigger_auto_exposure_boost(self) -> None:
        """Switch to Loupe (if needed) and auto-lift dark bird subject exposure."""
        if self.center_stack.currentIndex() != 1:
            if not self._get_selected_photos():
                self._notify_toast("请先选中一张照片再执行智能提亮")
                return
            self._switch_center_mode(1)
        est = self.loupe_widget.trigger_auto_exposure_boost(open_panel=True)
        self._notify_toast(f"☀ 已智能提亮暗部预览：{est.short_label()}（仅预览，不改原图）")

    def reset_exposure_boost(self) -> None:
        """Reset non-destructive Loupe preview exposure back to original."""
        self.loupe_widget.reset_exposure_boost()
        self._notify_toast("已恢复原图预览曝光")

    def _build_compare_stacks_and_indices(
        self,
        *,
        from_filmstrip: bool = False,
    ) -> tuple[list[PhotoStack], int, int]:
        primaries = self._get_selected_primaries(from_filmstrip=from_filmstrip)
        sel_stacks = [
            self._stack_by_primary_path.get(p.file_path) or PhotoStack(primary=p, members=[p])
            for p in primaries
        ]

        # Single selection on a burst stack (collapsed or expanded) -> send the entire burst group frames!
        if len(sel_stacks) == 1 and sel_stacks[0].is_in_burst_group and len(sel_stacks[0].frames) >= 2:
            burst_frames = list(sel_stacks[0].frames)
            left_idx = 0
            target_path = sel_stacks[0].primary.file_path
            for idx, fr in enumerate(burst_frames):
                if fr.primary.file_path == target_path:
                    left_idx = idx
                    break
            right_idx = (left_idx + 1) % len(burst_frames)
            return (burst_frames, left_idx, right_idx)

        if len(sel_stacks) >= 2:
            # Flatten any collapsed burst stacks inside a multi-selection into individual frame stacks
            expanded_sel: list[PhotoStack] = []
            seen_paths: set[str] = set()
            for st in sel_stacks:
                items = st.frames if (st.is_burst_stack and st.frames) else [st]
                for it in items:
                    if it.primary.file_path not in seen_paths:
                        seen_paths.add(it.primary.file_path)
                        expanded_sel.append(it)
            if len(expanded_sel) >= 2:
                return (expanded_sel, 0, 1)

        if len(self._current_stacks) < 2:
            return ([], 0, 0)
        # Ensure each entry sent to ComparePhotosDialog is frame-scoped (never accidentally deletes an entire burst)
        frame_list = [
            (st._cover_frame() or PhotoStack(primary=st.primary, members=[st.primary]))
            if st.is_burst_stack
            else st
            for st in self._current_stacks
        ]
        left_idx = 0
        if len(sel_stacks) == 1:
            target_path = sel_stacks[0].primary.file_path
            for idx, st in enumerate(frame_list):
                if st.primary.file_path == target_path:
                    left_idx = idx
                    break
        right_idx = (left_idx + 1) % len(frame_list)
        return (frame_list, left_idx, right_idx)

    def open_birding_record_export_dialog(self) -> None:
        """Open the Date -> Birding Spot -> Species cascading export dialog (BirdReport .xls / eBird .csv)."""
        dlg = BirdingRecordExportDialog(self, self.db, taxonomy=self.taxonomy)
        dlg.exec()

    def open_compare_dialog(self, *, from_filmstrip: bool = False) -> None:
        """Open side-by-side synchronized comparison studio for selected or adjacent burst photos."""
        stacks, left_idx, right_idx = self._build_compare_stacks_and_indices(from_filmstrip=from_filmstrip)
        if len(stacks) < 2:
            QMessageBox.information(self, "需要至少 2 张照片", "当前视图中不足 2 张不同照片，无法进行双图对比。")
            return

        def _on_delete(st: PhotoStack) -> bool:
            return self._delete_photos_to_trash(st.members) > 0

        modified = False

        def _mark_modified() -> None:
            nonlocal modified
            modified = True

        dlg = ComparePhotosDialog(
            self,
            stacks,
            initial_left_idx=left_idx,
            initial_right_idx=right_idx,
            on_delete_stack=_on_delete,
        )
        dlg.photos_modified.connect(_mark_modified)
        dlg.exec()
        if modified:
            self._on_photos_modified("✓ 已同步双图对比改动")

    def open_footprint_report_dialog(self) -> None:
        """Open the interactive China Birding Footprint Map & Annual Big-Year Report Poster studio."""
        dlg = FootprintReportDialog(self, self.db)
        dlg.species_jump_requested.connect(self._jump_to_species_photos)
        dlg.exec()

    def open_watermark_studio(self, photos: list[PhotoRecord] | None = None) -> None:
        """Open the Song-aesthetic naturalist watermark studio for selected or active photos."""
        targets = list(photos) if photos else []
        if not targets:
            targets = self._get_selected_primaries(from_filmstrip=(self.center_stack.currentIndex() == 1))
        if not targets and self._current_photos:
            targets = [self._current_photos[0]]
        if not targets:
            QMessageBox.information(self, "请先选择照片", "当前视图中还没有照片，请先导入或浏览照片后再使用水印出图。")
            return

        dlg = WatermarkStudioDialog(self, targets, self.db, self.taxonomy)
        dlg.exec()

    def _prompt_export_archive(self) -> None:
        picker = FastFolderPickerDialog(self, "选择按鸟种导出归档的目标文件夹")
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        out_dir = picker.selected_folder()
        if not out_dir:
            return
        exporter = ArchiveExporter(self.db, self.taxonomy)
        report = exporter.export(
            out_dir,
            FilterQuery(has_bird=True, include_rejected=False, limit=1_000_000),
            mode="copy",
            folder_template="{order_cn}/{family_cn}/{species_cn}",
            dry_run=False,
        )
        QMessageBox.information(
            self,
            "按鸟种导出完成",
            f"已按「目 / 科 / 鸟种中文名」结构复制归档：\n"
            f"匹配鸟片：{report.total_matched} 张\n"
            f"成功导出：{report.exported} 张\n"
            f"目标位置：{report.output_dir}",
        )

    # ---------------- Session-only Focus Detection (Grid + Loupe, Ephemeral) ----------------

    def _get_focus_result(self, file_path: str | None) -> FocusEvalResult | None:
        if not file_path or not self._focus_results:
            return None
        return self._focus_results.get(norm_photo_key(file_path))

    def _sync_loupe_focus_eval(self, photo: PhotoRecord | None) -> None:
        if not hasattr(self, "loupe_widget"):
            return
        res = self._get_focus_result(photo.file_path) if photo is not None else None
        self.loupe_widget.set_focus_eval_result(res)

    def _on_loupe_focus_overlay_toggled(self, enabled: bool) -> None:
        self._focus_show_loupe_overlay = bool(enabled)

    def _view_focus_counts(self) -> tuple[int, int, int, int, int, int]:
        """Return (total_view, evaluated, sharp, marginal, out_of_focus, no_bird) for the current Grid view."""
        records = self._last_unfiltered_records or self._current_photos
        n_total = len(records)
        n_eval = n_sharp = n_marg = n_oof = n_nobird = 0
        for rec in records:
            res = self._get_focus_result(rec.file_path)
            if res is None:
                continue
            n_eval += 1
            if res.verdict == VERDICT_SHARP:
                n_sharp += 1
            elif res.verdict == VERDICT_MARGINAL:
                n_marg += 1
            elif res.verdict == VERDICT_OUT_OF_FOCUS:
                n_oof += 1
            elif res.verdict == VERDICT_NO_BIRD:
                n_nobird += 1
        return n_total, n_eval, n_sharp, n_marg, n_oof, n_nobird

    def _sync_focus_ui_visibility(self) -> None:
        in_grid = self.center_stack.currentIndex() == 0
        if hasattr(self, "btn_focus_detect"):
            self.btn_focus_detect.setVisible(in_grid)
        if hasattr(self, "btn_auto_species_id"):
            self.btn_auto_species_id.setVisible(in_grid)
        if hasattr(self, "focus_filter_bar"):
            running = self._active_focus_worker is not None and self._active_focus_worker.isRunning()
            _tot, n_eval, *_ = self._view_focus_counts()
            self.focus_filter_bar.setVisible(in_grid and (running or n_eval > 0))

    def _refresh_focus_filter_bar(self) -> None:
        if not hasattr(self, "focus_filter_bar"):
            return
        n_total, n_eval, n_sharp, n_marg, n_oof, n_nobird = self._view_focus_counts()
        running = self._active_focus_worker is not None and self._active_focus_worker.isRunning()

        self.btn_focus_filter_all.setText(f"全部 ({n_total})")
        self.btn_focus_filter_sharp.setText(f"🟢 合焦 ({n_sharp})")
        self.btn_focus_filter_marginal.setText(f"🟡 临界 ({n_marg})")
        self.btn_focus_filter_oof.setText(f"🔴 脱焦 ({n_oof})")
        self.btn_focus_filter_nobird.setText(f"⚪ 无鸟 ({n_nobird})")

        for btn in self._focus_filter_group.buttons():
            if str(btn.property("focus_filter_key") or "all") == self._focus_filter:
                btn.setChecked(True)
                break

        if not running:
            with_bird = n_sharp + n_marg + n_oof
            if with_bird > 0:
                rate = (n_sharp / with_bird) * 100.0
                self.lbl_focus_summary.setText(f"合焦率 {rate:.1f}%（已测 {n_eval}/{n_total} · 临时结果）")
            elif n_eval > 0:
                self.lbl_focus_summary.setText(f"已测 {n_eval}/{n_total} 张（临时结果）")
            else:
                self.lbl_focus_summary.setText("")

        self.focus_progress.setVisible(running)
        self.btn_focus_stop.setVisible(running)
        self.btn_focus_reconfig.setEnabled(not running)
        self._sync_focus_ui_visibility()

    def _apply_focus_filter_to_records(self, records: list[PhotoRecord]) -> list[PhotoRecord]:
        if self._focus_filter == "all":
            return records
        # If current view has zero session focus results at all (e.g. switched folder), auto-reset filter to 'all'
        has_any = any(self._get_focus_result(r.file_path) is not None for r in records)
        if not has_any:
            self._focus_filter = "all"
            return records
        return [
            r
            for r in records
            if (res := self._get_focus_result(r.file_path)) is not None and res.verdict == self._focus_filter
        ]

    def _set_focus_filter(self, filter_key: str) -> None:
        if filter_key not in ("all", VERDICT_SHARP, VERDICT_MARGINAL, VERDICT_OUT_OF_FOCUS, VERDICT_NO_BIRD):
            filter_key = "all"
        if filter_key == self._focus_filter:
            return
        self._focus_filter = filter_key
        if self._disk_preview_mode:
            self._rebuild_disk_preview_from_cache(preserve_selection=True)
        else:
            self._reload_grid()

    def open_focus_detect_dialog(self) -> None:
        """Open manual Focus Detection parameter dialog (Grid mode), then start or reclassify."""
        if self._active_focus_worker is not None and self._active_focus_worker.isRunning():
            self._notify_toast("对焦检测正在后台运行中，可点击筛选栏「停止」中止")
            return

        all_recs = self._last_unfiltered_records or self._current_photos
        all_paths = [r.file_path for r in all_recs if r.file_path]
        selected_paths = [r.file_path for r in self._get_selected_photos() if r.file_path]
        if not all_paths:
            QMessageBox.information(self, "暂无照片", "当前网格视图中没有可检测的照片，请先打开目录或导入照片。")
            return

        _tot, n_eval, *_ = self._view_focus_counts()
        dlg = FocusDetectConfigDialog(
            self,
            all_paths=all_paths,
            selected_paths=selected_paths,
            data_dir=self.db_path.parent,
            has_existing_results=(n_eval > 0),
            model_key=self._focus_model_key,
            raw_mode=self._focus_raw_mode,
            sharp_threshold=self._focus_sharp_threshold,
            blur_threshold=self._focus_blur_threshold,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.chosen_settings is None:
            return

        cfg = dlg.chosen_settings
        self._focus_model_key = cfg.model_key
        self._focus_raw_mode = cfg.raw_mode
        self._focus_sharp_threshold = cfg.sharp_threshold
        self._focus_blur_threshold = cfg.blur_threshold

        if cfg.action == "reclassify_only":
            for res in self._focus_results.values():
                reclassify_result(
                    res,
                    sharp_threshold=self._focus_sharp_threshold,
                    blur_threshold=self._focus_blur_threshold,
                )
            self._card_icon_cache.clear()
            self._placeholder_cache.clear()
            if self._focus_filter != "all":
                if self._disk_preview_mode:
                    self._rebuild_disk_preview_from_cache(preserve_selection=True)
                else:
                    self._reload_grid()
            else:
                self._grid_model.notify_all_icons_changed()
                self._filmstrip_model.notify_all_icons_changed()
                self._refresh_focus_filter_bar()
            cur_loupe_path = self.loupe_widget.current_file_path()
            if cur_loupe_path:
                self.loupe_widget.set_focus_eval_result(self._get_focus_result(cur_loupe_path))
            self._notify_toast(
                f"✓ 已按新阈值（合焦≥{self._focus_sharp_threshold:.0f} / 脱焦<{self._focus_blur_threshold:.0f}）即时重算分类"
            )
            return

        target_paths = selected_paths if (cfg.scope == "selected" and selected_paths) else all_paths
        jobs = plan_paired_focus_jobs(target_paths, raw_mode=self._focus_raw_mode)
        if not jobs:
            return
        self._start_focus_worker(jobs)

    def _evaluate_current_loupe_photo(self) -> None:
        """Run on-demand ephemeral focus detection on the single active Loupe photo (+ sibling RAW/JPG)."""
        if self._active_focus_worker is not None and self._active_focus_worker.isRunning():
            self._notify_toast("已有对焦检测任务正在运行中，请稍候…")
            return
        cur_path = self.loupe_widget.current_file_path()
        if not cur_path or not Path(cur_path).is_file():
            return
        cand_paths = [r.file_path for r in (self._last_unfiltered_records or self._current_photos)]
        bound_paths, af_fallback = find_sibling_pair_paths(cur_path, cand_paths)
        job = PairedFocusJob(
            primary_path=cur_path,
            bound_paths=tuple(bound_paths),
            af_fallback_path=af_fallback,
        )
        self.loupe_widget.set_show_focus_eval_overlay(True)
        self._focus_show_loupe_overlay = True
        self._start_focus_worker([job], from_loupe=True)

    def _start_focus_worker(self, jobs: list[PairedFocusJob], *, from_loupe: bool = False) -> None:
        self._stop_focus_batch(silent=True)
        worker = FocusBatchDetectWorker(
            jobs,
            model_key=self._focus_model_key,
            raw_mode=self._focus_raw_mode,
            sharp_threshold=self._focus_sharp_threshold,
            blur_threshold=self._focus_blur_threshold,
            data_dir=self.db_path.parent,
            parent=self,
        )
        worker.progress.connect(self._on_focus_progress)
        worker.status_text.connect(self._on_focus_status_text)
        worker.pair_ready.connect(self._on_focus_pair_ready)
        worker.finished_run.connect(lambda n, dt, c: self._on_focus_finished(n, dt, c, from_loupe=from_loupe))
        worker.failed.connect(self._on_focus_failed)
        self._active_focus_worker = worker
        self.loupe_widget.set_focus_eval_busy(True)

        self.focus_progress.setMaximum(max(1, len(jobs)))
        self.focus_progress.setValue(0)
        self.lbl_focus_summary.setText(f"准备检测 {len(jobs)} 组…")
        self._refresh_focus_filter_bar()
        worker.start()

    def _stop_focus_batch(self, *, silent: bool = False) -> None:
        w = self._active_focus_worker
        if w is not None:
            w.cancel()
            if w.isRunning():
                w.wait(2500)
            self._active_focus_worker = None
        if hasattr(self, "loupe_widget"):
            self.loupe_widget.set_focus_eval_busy(False)
        if not silent:
            self._refresh_focus_filter_bar()
            self._notify_toast("已停止对焦检测")

    def _on_focus_progress(self, done: int, total: int, fname: str) -> None:
        self.focus_progress.setMaximum(max(1, total))
        self.focus_progress.setValue(done)
        if done < total:
            self.lbl_focus_summary.setText(f"检测中 ({done + 1}/{total})：{fname}")

    def _on_focus_status_text(self, text: str) -> None:
        self.lbl_focus_summary.setText(text)

    def _on_focus_pair_ready(self, mapping: dict[str, FocusEvalResult]) -> None:
        if not mapping:
            return
        self._focus_results.update(mapping)

        # Invalidate cached grid icons only for the updated file paths
        updated_keys = set(mapping.keys())
        for ck in [k for k in self._card_icon_cache if norm_photo_key(k[0]) in updated_keys]:
            self._card_icon_cache.pop(ck, None)

        affected_rows = [
            idx
            for idx, p in enumerate(self._current_photos)
            if norm_photo_key(p.file_path) in updated_keys
        ]
        if affected_rows:
            self._grid_model.notify_rows_icon_changed(affected_rows)
            if self.center_stack.currentIndex() == 1:
                self._filmstrip_model.notify_rows_icon_changed(affected_rows)

        cur_loupe_path = self.loupe_widget.current_file_path()
        if cur_loupe_path and norm_photo_key(cur_loupe_path) in updated_keys:
            self.loupe_widget.set_focus_eval_result(mapping[norm_photo_key(cur_loupe_path)])

        self._refresh_focus_filter_bar()

    def _on_focus_finished(self, bound_count: int, elapsed_s: float, cancelled: bool, *, from_loupe: bool = False) -> None:
        self._active_focus_worker = None
        self.loupe_widget.set_focus_eval_busy(False)
        self._refresh_focus_filter_bar()
        if self._focus_filter != "all":
            if self._disk_preview_mode:
                self._rebuild_disk_preview_from_cache(preserve_selection=True)
            else:
                self._reload_grid()
        if cancelled:
            self._notify_toast(f"已中止对焦检测（已完成 {bound_count} 张）")
        elif from_loupe:
            cur_p = self.loupe_widget.current_file_path()
            res = self._get_focus_result(cur_p)
            if res is not None:
                self._notify_toast(f"✓ 对焦检测：{res.verdict_label}（{res.bird_sharpness:.1f}分）")
        elif bound_count > 0:
            self._notify_toast(f"✓ 对焦检测完成：{bound_count} 张照片已标记（耗时 {elapsed_s:.1f}s，关闭软件自动清除）")

    def _on_focus_failed(self, err_msg: str) -> None:
        self._active_focus_worker = None
        self.loupe_widget.set_focus_eval_busy(False)
        self._refresh_focus_filter_bar()
        QMessageBox.warning(self, "对焦检测失败", f"对焦检测未能完成：\n{err_msg}")

    def _clear_focus_results(self) -> None:
        """Clear all ephemeral session focus detection results & reset Grid/Loupe visuals."""
        self._stop_focus_batch(silent=True)
        had_filter = self._focus_filter != "all"
        self._focus_results.clear()
        self._focus_filter = "all"
        self._card_icon_cache.clear()
        self._placeholder_cache.clear()
        self.loupe_widget.set_focus_eval_result(None)
        if had_filter:
            if self._disk_preview_mode:
                self._rebuild_disk_preview_from_cache(preserve_selection=True)
            else:
                self._reload_grid()
        else:
            self._grid_model.notify_all_icons_changed()
            self._filmstrip_model.notify_all_icons_changed()
            self._refresh_focus_filter_bar()
        self._notify_toast("已清除本次对焦检测结果")

    # ---------------- Fused Bird-Body Detection + BirdTrace Species ID (Session-cached) ----------------

    def _get_session_ai_result(self, file_path: str | None) -> SessionAutoSpeciesEntry | None:
        if not file_path or not self._session_ai_results:
            return None
        return self._session_ai_results.get(norm_photo_key(file_path))

    def _save_manual_loupe_ai_result(
        self,
        file_path: str,
        result: BirdTraceInferenceResult,
        crop_box_norm: tuple[float, float, float, float] | None,
    ) -> None:
        """Keep manual Loupe BirdTrace results in the same session cache (bound to sibling JPG/RAW)."""
        if not file_path:
            return
        cand_paths = [r.file_path for r in (self._last_unfiltered_records or self._current_photos)]
        bound_paths, _fb = find_sibling_pair_paths(file_path, cand_paths)
        entry = SessionAutoSpeciesEntry(
            file_path=file_path,
            file_name=Path(file_path).name,
            inference=result,
            bird_bbox_norm=crop_box_norm,
            used_bird_box=False,
            bound_paths=tuple(bound_paths),
        )
        for bp in bound_paths:
            self._session_ai_results[norm_photo_key(bp)] = bind_species_entry_to_path(entry, bp)

    def _on_auto_species_results_updated(self, mapping: dict[str, SessionAutoSpeciesEntry]) -> None:
        if not mapping:
            return
        self._session_ai_results.update(mapping)
        if self.center_stack.currentIndex() == 1:
            self.inspector.sync_cached_ai_results_for_current()

    def _apply_auto_species_assignments(self, assignments: list[tuple[list[PhotoRecord], str]]) -> int:
        """Write user-confirmed species predictions into catalog with full Undo & Lifer support."""
        if not assignments:
            return 0
        all_target_photos: list[PhotoRecord] = []
        seen_keys: set[str] = set()
        for photos, _sp in assignments:
            for p in photos:
                k = norm_photo_key(p.file_path)
                if k not in seen_keys:
                    seen_keys.add(k)
                    all_target_photos.append(p)

        all_ids = self.catalog.ensure_indexed(all_target_photos)
        if not all_ids:
            return 0

        # Refresh photo_id lookup after ensure_indexed
        id_by_key: dict[str, int] = {}
        for p in all_target_photos:
            if p.photo_id is not None:
                id_by_key[norm_photo_key(p.file_path)] = p.photo_id
            else:
                rec = self.db.get_photo_by_path(p.file_path)
                if rec is not None and rec.photo_id is not None:
                    id_by_key[norm_photo_key(p.file_path)] = rec.photo_id

        applied_total = 0
        species_set: set[str] = set()
        with self.undo_manager.record(all_ids, f"自动识鸟确认归类（{len(all_ids)} 张）"):
            for photos, species_cn in assignments:
                ids = [id_by_key[norm_photo_key(p.file_path)] for p in photos if norm_photo_key(p.file_path) in id_by_key]
                if ids:
                    self.catalog.assign_species(ids, species_cn)
                    applied_total += len(ids)
                    species_set.add(species_cn)

        if applied_total > 0:
            self._on_photos_modified(f"✓ 已确认填入 {applied_total} 张照片（涉及 {len(species_set)} 个鸟种，支持 Ctrl+Z 撤销）")
        return applied_total

    def open_auto_species_id_dialog(self) -> None:
        """Open fused Bird-Body + BirdTrace Species ID & probability screening dialog from Grid view."""
        if not is_birdtrace_installed(self.db_path.parent):
            ans = QMessageBox.question(
                self,
                "需先安装离线识鸟模型",
                "「自动识鸟」需要搭配本地 BirdTrace-FastViT 鸟种识别模型使用。\n\n"
                "当前尚未安装该模型包，是否立即打开「设置 → 离线 AI 识鸟模型」进行一键下载或导入？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.open_settings_dialog()
            return

        all_photos = list(self._last_unfiltered_records or self._current_photos)
        selected_photos = list(self._get_selected_photos())
        if not all_photos:
            QMessageBox.information(self, "暂无照片", "当前网格视图中没有可识别的照片，请先打开目录或导入照片。")
            return

        # Reuse already-detected bird bboxes from session focus detection if available!
        existing_boxes: dict[str, tuple[tuple[float, float, float, float], float]] = {}
        for k, fres in self._focus_results.items():
            if fres.primary_bird is not None:
                existing_boxes[k] = (fres.primary_bird.bbox_norm, fres.primary_bird.detect_conf)

        saved_region = (self.db.get_setting("ai_birdtrace_region", "china") or "china").strip()
        dlg = AutoSpeciesReviewDialog(
            self,
            catalog=self.catalog,
            all_photos=all_photos,
            selected_photos=selected_photos,
            data_dir=self.db_path.parent,
            session_ai_results=self._session_ai_results,
            existing_bird_boxes=existing_boxes,
            initial_model_key=self._focus_model_key,
            initial_region=saved_region,
            on_results_updated=self._on_auto_species_results_updated,
            on_apply_assignments=self._apply_auto_species_assignments,
        )
        dlg.exec()
        # Keep Inspector region selector & cached results synced after closing the review dialog
        self.inspector.sync_cached_ai_results_for_current()

    # ---------------- UX Preview Branch: Command Palette, Floating Dock & Hero Morph ----------------

    def open_command_palette(self) -> CommandPaletteDialog:
        """Open Ctrl+K Spotlight / Raycast global command & pinyin jump palette (reuses cached dialog)."""
        selected = (
            self._get_selected_photos()
            if self.center_stack.currentIndex() == 0
            else self._get_filmstrip_selected_photos()
        )
        entries, dyn_provider = build_command_palette_entries(self)
        stickers = getattr(self.navigator, "_stickers", None)
        dlg = getattr(self, "_cached_command_palette", None)
        if dlg is None:
            dlg = CommandPaletteDialog(
                self,
                static_entries=entries,
                dynamic_species_provider=dyn_provider,
                selected_count=len(selected),
                sticker_provider=stickers,
            )
            self._cached_command_palette = dlg
        else:
            dlg.refresh_context(
                static_entries=entries,
                dynamic_species_provider=dyn_provider,
                selected_count=len(selected),
                sticker_provider=stickers,
            )
        self._active_command_palette = dlg
        dlg.exec()
        return dlg

    def set_hero_transition_enabled(self, enabled: bool) -> None:
        self._hero_transition_enabled = bool(enabled)
        self.db.set_setting("hero_transition_enabled", "1" if self._hero_transition_enabled else "0")
        self._notify_toast(
            "✓ 已开启共享元素飞入转场动画" if self._hero_transition_enabled else "已关闭共享元素飞入转场动画"
        )

    def _on_workspace_splitter_moved(self) -> None:
        self._adjust_grid_cell_spacing()
        if hasattr(self, "selection_dock"):
            self.selection_dock.reposition()
        if hasattr(self, "species_scrubber"):
            self.species_scrubber.reposition()

    def _sync_selection_dock(self) -> None:
        if not hasattr(self, "selection_dock"):
            return
        in_grid = self.center_stack.currentIndex() == 0
        selected = self._get_selected_photos() if in_grid else []
        self.selection_dock.update_selection(
            len(selected),
            visible_context=in_grid,
        )
        self._sync_toast_dock_clearance()

    def _dock_delete_selection(self) -> None:
        selected = self._get_selected_photos()
        primaries = self._get_selected_primaries(from_filmstrip=False)
        if selected:
            self._delete_photos_to_trash(selected, warning_note=self._burst_delete_warning(primaries))
            self._sync_selection_dock()

    def _pixmap_for_hero_photo(self, photo: PhotoRecord) -> QPixmap:
        # 1. Instant lookup from pre-scaled in-memory QImage cache (0ms, zero disk I/O)
        for box in (self._thumb_size, 176, 128, 96):
            qimg = self._qimage_cache.get((photo.file_path, box))
            if qimg is not None and not qimg.isNull():
                return QPixmap.fromImage(qimg)
        for (fp, _b), qimg in self._qimage_cache.items():
            if fp == photo.file_path and not qimg.isNull():
                return QPixmap.fromImage(qimg)
        # 2. Fast thumbnail-only fallback (NEVER synchronously decode a huge 26MP original photo on UI thread!)
        if photo.thumbnail_path and Path(photo.thumbnail_path).exists():
            pm = QPixmap(str(photo.thumbnail_path))
            if not pm.isNull():
                if pm.width() > 640 or pm.height() > 640:
                    pm = pm.scaled(640, 640, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                return pm
        return QPixmap()

    def _grid_card_image_rect_in_stack(self, row: int) -> QRect | None:
        if not (0 <= row < len(self._current_photos)):
            return None
        vp = self.grid_list.viewport()
        if vp is None:
            return None
        it = self.grid_list.item(row)
        if it is None:
            return None
        rect = self.grid_list.visualItemRect(it)
        if not rect.isValid() or not rect.intersects(vp.rect()):
            return None
        # Focus on the square thumbnail area of the grid card (excluding filename footer)
        s = min(self._thumb_size, max(48, rect.width() - 14), max(48, rect.height() - 34))
        x_off = (rect.width() - s) // 2
        img_local = QRect(rect.left() + x_off, rect.top() + 6, s, s)
        tl = vp.mapTo(self.center_stack, img_local.topLeft())
        return QRect(tl, img_local.size())

    def _capture_selected_grid_hero(self, *, fallback_first: bool = False) -> tuple[QRect, QPixmap, PhotoRecord] | None:
        primaries = self._get_selected_primaries(from_filmstrip=False)
        target_photo = primaries[0] if primaries else (self._current_photos[0] if (fallback_first and self._current_photos) else None)
        if target_photo is None:
            return None
        try:
            row = self._current_photos.index(target_photo)
        except ValueError:
            return None
        rect = self._grid_card_image_rect_in_stack(row)
        if rect is None:
            return None
        pm = self._pixmap_for_hero_photo(target_photo)
        if pm.isNull():
            return None
        return rect, pm, target_photo

    def _capture_current_loupe_hero(self) -> tuple[QRect, QPixmap, PhotoRecord | None] | None:
        vp = self.loupe_widget.canvas.viewport()
        if vp is None or not vp.isVisible():
            return None
        pm = self.loupe_widget.canvas._pixmap_item.pixmap()
        if pm.isNull():
            return None
        tl = vp.mapTo(self.center_stack, QPoint(0, 0))
        vp_in_stack = QRectF(float(tl.x()), float(tl.y()), float(vp.width()), float(vp.height()))
        fit_r = compute_aspect_fit_rect(vp_in_stack, pm.width(), pm.height(), margin=8.0)
        cur_row = self.filmstrip.currentRow()
        photo = self._current_photos[cur_row] if (0 <= cur_row < len(self._current_photos)) else None
        return fit_r.toRect(), pm, photo

    def _compute_loupe_target_rect(self, photo: PhotoRecord, fallback_pm: QPixmap) -> QRect | None:
        vp = self.loupe_widget.canvas.viewport()
        if vp is None:
            return None
        tl = vp.mapTo(self.center_stack, QPoint(0, 0))
        w = vp.width() if vp.width() > 40 else max(300, self.center_stack.width() - 16)
        h = vp.height() if vp.height() > 40 else max(240, self.center_stack.height() - 156)
        vp_in_stack = QRectF(float(tl.x()), float(tl.y()), float(w), float(h))
        iw = int(photo.width or 0) or fallback_pm.width()
        ih = int(photo.height or 0) or fallback_pm.height()
        return compute_aspect_fit_rect(vp_in_stack, iw, ih, margin=10.0).toRect()

    def _locate_grid_card_rect_for_photo(self, photo: PhotoRecord | None) -> QRect | None:
        if photo is None or not self._current_photos:
            return None
        row = -1
        for i, rec in enumerate(self._current_photos):
            if rec.file_path == photo.file_path:
                row = i
                break
        if row < 0:
            row = 0
        it = self.grid_list.item(row)
        if it is not None:
            self.grid_list.scrollToItem(it)
        return self._grid_card_image_rect_in_stack(row)

    # ---------------- Feature #1: External Editor Round-Trip & Auto-Inherit ----------------

    def _refresh_edited_version_maps(self) -> None:
        try:
            self._edited_to_source_ids, self._source_to_edited_ids = self.db.get_edited_version_maps()
        except Exception:
            self._edited_to_source_ids, self._source_to_edited_ids = {}, {}

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and self._pending_external_edit_sources
            and self.db.get_setting(AUTO_SYNC_EDITED_SETTING_KEY, "1") != "0"
        ):
            import time as _time

            now = _time.monotonic()
            armed_at = float(getattr(self, "_pending_external_edit_armed_at", 0.0))
            last_scan = float(getattr(self, "_pending_external_edit_last_scan", 0.0))
            # Expire stale armed watch after 15 minutes so normal Alt-Tab never keeps scanning all day
            if armed_at > 0.0 and (now - armed_at) > 900.0:
                self._pending_external_edit_sources = []
                self._pending_external_edit_preexisting = set()
                return
            # Debounce rapid activations (e.g. closing local dialogs)
            if (now - last_scan) < 2.5:
                return
            self._pending_external_edit_last_scan = now
            QTimer.singleShot(300, lambda: self.sync_edited_derivatives_now(silent_if_none=True))

    def _shortcut_open_external_editor(self) -> None:
        if self._focus_in_text_editor():
            return
        if self.center_stack.currentIndex() in (0, 1):
            self.open_in_external_editor()

    def _append_external_editor_menu(self, menu: QMenu, primaries: list[PhotoRecord]) -> None:
        if not primaries:
            return
        menu.addSeparator()
        editors = load_external_editors(self.db)
        default_ed = get_default_external_editor(self.db)
        if default_ed is not None:
            act_def = QAction(f"🎨 在「{default_ed.name}」中编辑 (Ctrl+E)", self)
            act_def.triggered.connect(lambda: self.open_in_external_editor(primaries, editor=default_ed))
            menu.addAction(act_def)
        else:
            act_cfg = QAction("🎨 配置外部后期软件 (PS / DxO / LR)...", self)
            act_cfg.triggered.connect(self.open_settings_dialog)
            menu.addAction(act_cfg)

        if len(editors) > 1:
            sub = menu.addMenu("发送到其他后期软件")
            for ed in editors:
                act_ed = QAction(ed.name, self)
                act_ed.triggered.connect(lambda _c=False, e=ed: self.open_in_external_editor(primaries, editor=e))
                sub.addAction(act_ed)

        # If photo is an edited version OR has a linked edited version, offer 1-click Original vs Edited compare!
        if len(primaries) == 1 and primaries[0].photo_id is not None:
            pid = primaries[0].photo_id
            twin_pair: tuple[int, int] | None = None
            if pid in self._edited_to_source_ids:
                twin_pair = (self._edited_to_source_ids[pid], pid)
            elif pid in self._source_to_edited_ids and self._source_to_edited_ids[pid]:
                twin_pair = (pid, self._source_to_edited_ids[pid][0])
            if twin_pair is not None:
                act_twin = QAction("⚖️ 对比原片与精修版...", self)
                act_twin.triggered.connect(lambda _c=False, tp=twin_pair: self.compare_source_and_edited(tp[0], tp[1]))
                menu.addAction(act_twin)

        act_sync = QAction("🔄 扫描并继承外部精修成片", self)
        act_sync.triggered.connect(lambda: self.sync_edited_derivatives_now(sources=primaries, silent_if_none=False))
        menu.addAction(act_sync)

    def open_in_external_editor(
        self,
        photos: list[PhotoRecord] | None = None,
        *,
        editor: ExternalEditorConfig | None = None,
    ) -> bool:
        """Send *photos* to configured external editor and arm automatic edited-version return sync."""
        targets = list(photos) if photos else self._get_selected_primaries(
            from_filmstrip=(self.center_stack.currentIndex() == 1)
        )
        if not targets:
            QMessageBox.information(self, "未选中照片", "请先选中至少 1 张照片后再发送至外部后期软件。")
            return False

        # Auto-clean any manually opened target whose source file has been deleted on a mounted drive
        mounted_missing_all: list[PhotoRecord] = []
        surviving_targets: list[PhotoRecord] = []
        for p in targets:
            if p.file_path and os.path.isfile(p.file_path):
                surviving_targets.append(p)
            else:
                st = self._stack_by_primary_path.get(p.file_path)
                m_miss, _u_miss = partition_missing_opened_records(p, stack_members=(st.members if st else [p]))
                mounted_missing_all.extend(m_miss)
        if mounted_missing_all:
            res = cleanup_missing_photo_records(self.db, mounted_missing_all, thumb_dir=self.thumbnail_dir)
            self._apply_removed_photo_paths_to_views({r.file_path for r in mounted_missing_all})
            self._notify_toast(
                f"🧹 原文件已不存在，已自动清理 {res.removed_db_count} 条失效图库记录",
                duration_ms=3400,
            )
            targets = surviving_targets
            if not targets:
                return False

        ed = editor or get_default_external_editor(self.db)
        if ed is None:
            ans = QMessageBox.question(
                self,
                "尚未配置外部后期软件",
                "未自动探测到 Photoshop / Lightroom / DxO / Capture One / Topaz 等后期软件。\n\n"
                "是否立即打开「偏好设置」手动添加您的后期软件？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.open_settings_dialog()
            return False

        # Snapshot pre-existing files in target parent dirs so we cleanly detect newly exported edited outputs
        preexisting: set[str] = set()
        seen_dirs: set[str] = set()
        for p in targets:
            parent_dir = Path(p.file_path).parent
            dk = os.path.normcase(os.path.abspath(str(parent_dir)))
            if dk in seen_dirs or not parent_dir.is_dir():
                continue
            seen_dirs.add(dk)
            try:
                for entry in os.scandir(parent_dir):
                    if entry.is_file():
                        preexisting.add(os.path.normcase(os.path.abspath(entry.path)))
            except OSError:
                pass

        ok, msg = launch_external_editor(ed, [p.file_path for p in targets])
        if not ok:
            QMessageBox.warning(self, "启动外部软件失败", msg)
            return False

        import time as _time

        self._pending_external_edit_sources = list(targets)
        self._pending_external_edit_preexisting = preexisting
        self._pending_external_editor_name = ed.name
        self._pending_external_edit_armed_at = _time.monotonic()
        self._pending_external_edit_last_scan = 0.0
        self._notify_toast(f"🎨 {msg}（导出精修成片后切回窗口将自动继承鸟种与地点）", duration_ms=3600)
        return True

    def sync_edited_derivatives_now(
        self,
        *,
        sources: list[PhotoRecord] | None = None,
        silent_if_none: bool = False,
    ) -> int:
        """Scan watched or active photos for newly exported edited derivatives and inherit metadata."""
        use_pending = sources is None and bool(self._pending_external_edit_sources)
        target_sources = (
            list(sources)
            if sources is not None
            else (list(self._pending_external_edit_sources) if use_pending else list(self._current_photos))
        )
        if not target_sources:
            if not silent_if_none:
                self._notify_toast("当前视图中没有可扫描的照片")
            return 0

        matches = sync_edited_derivatives(
            self.catalog,
            target_sources,
            editor_name=self._pending_external_editor_name if use_pending else "",
            known_preexisting_paths=self._pending_external_edit_preexisting if use_pending else None,
        )
        if not matches:
            if not silent_if_none:
                self._notify_toast("未发现新的未关联精修成片")
            return 0

        self._refresh_edited_version_maps()
        if use_pending:
            for m in matches:
                self._pending_external_edit_preexisting.add(os.path.normcase(os.path.abspath(m.edited_path)))
            matched_src_ids = {m.source_photo_id for m in matches}
            remaining_pending = [
                p for p in self._pending_external_edit_sources
                if p.photo_id is None or p.photo_id not in matched_src_ids
            ]
            self._pending_external_edit_sources = remaining_pending
            if not remaining_pending:
                self._pending_external_edit_preexisting = set()
        self._card_icon_cache.clear()
        self._placeholder_cache.clear()
        self.refresh_all()

        first = matches[0]
        sp_txt = "、".join(first.inherited_species[:2]) if first.inherited_species else "原片元数据"
        if len(matches) == 1:
            self._notify_toast(
                f"✨ 已回流精修成片「{first.edited_name}」，自动继承「{sp_txt}」及地点/标签/相册！",
                duration_ms=4200,
            )
        else:
            self._notify_toast(
                f"✨ 已自动回流 {len(matches)} 张精修成片，完整继承原片鸟种、地点、标签与相册！",
                duration_ms=4200,
            )
        return len(matches)

    def compare_source_and_edited(self, source_photo_id: int, edited_photo_id: int) -> None:
        """Open Dual Compare Studio side-by-side on (Original Source, Edited Derivative)."""
        src = self.db.get_photo(source_photo_id, include_detections=False)
        ed = self.db.get_photo(edited_photo_id, include_detections=False)
        if src is None or ed is None:
            self._notify_toast("原片或精修成片记录已不存在")
            return
        stacks = [PhotoStack(primary=src, members=[src]), PhotoStack(primary=ed, members=[ed])]
        dlg = ComparePhotosDialog(self, stacks, initial_left_idx=0, initial_right_idx=1)
        dlg.exec()

    # ---------------- Feature #6: Bird-Safe Stealth Share & Live Social Preview Studio ----------------

    def open_stealth_share_dialog(self, photos: list[PhotoRecord] | None = None) -> StealthShareDialog | None:
        """Open Bird-Safe Stealth Share Studio (GPS strip + manual crop + Xiaohongshu/WeChat live preview)."""
        targets = list(photos) if photos else self._get_selected_primaries(
            from_filmstrip=(self.center_stack.currentIndex() == 1)
        )
        if not targets:
            if self._current_photos:
                targets = [self._current_photos[0]]
            else:
                QMessageBox.information(self, "暂无照片", "请先选择至少 1 张照片后再打开社媒分享导出。")
                return None

        # Pass any already-computed session bird bboxes (from Focus Detection or Auto Species ID) for 1-click ✨框鸟!
        boxes: dict[str, tuple[tuple[float, float, float, float], float]] = {}
        for k, fres in self._focus_results.items():
            if fres.primary_bird is not None:
                boxes[k] = (fres.primary_bird.bbox_norm, fres.primary_bird.detect_conf)
        for k, ares in self._session_ai_results.items():
            if ares.bird_bbox_norm is not None and k not in boxes:
                boxes[k] = (ares.bird_bbox_norm, ares.detect_conf)

        dlg = StealthShareDialog(self, targets[:9], existing_bird_boxes=boxes)
        dlg.exec()
        return dlg
