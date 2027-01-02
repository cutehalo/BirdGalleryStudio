"""Interactive Bird Field Guide ('鸟种图鉴') with China/Global scope, Life List ('点亮模式'), and Pinyin search."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.catalog import CatalogService, FieldGuideOverview
from bird_gallery.gui.cover_crop_dialog import CoverCropDialog
from bird_gallery.gui.field_guide_renderer import AsyncSpeciesCoverLoader, ResponsiveGridLayoutController
from bird_gallery.gui.motion import RippleGridDelegate
from bird_gallery.gui.regional_map_view import RegionalBirdStatsView
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme, render_species_guide_pixmap
from bird_gallery.models import FieldGuideSpeciesCard, FilterQuery
from bird_gallery.paths import resolve_best_preview_path


def _resolve_cover_render_path(
    thumbnail_path: str | None,
    file_path: str | None,
    *,
    thumbnail_dir,
    has_crop: bool,
) -> Path | None:
    """When a cover has a custom crop region, prefer the original photo for crisp high-res cropping."""
    if has_crop and file_path:
        orig = Path(file_path)
        if orig.is_file():
            return orig
    return resolve_best_preview_path(thumbnail_path, file_path, thumbnail_dir=thumbnail_dir)


class SpeciesCoverPickerDialog(QDialog):
    """Visual picker dialog allowing the user to select or reset a bird species's Field Guide cover photo."""

    def __init__(self, parent: QWidget | None, catalog: CatalogService, species_cn: str) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self.species_cn = species_cn
        self.selected_photo_id: int | None = None
        self.selected_crop: tuple[float, float, float, float] | None = None
        self.cleared_custom: bool = False

        self.setWindowTitle(f"更换图鉴封面 · {species_cn}")
        self.resize(740, 540)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        lbl_title = QLabel(f"为「{species_cn}」选择图鉴代表封面照")
        lbl_title.setObjectName("CardTitle")
        root.addWidget(lbl_title)

        lbl_hint = QLabel("单击选中照片后点击「裁切选区并设为封面」（或双击照片进入裁切），也可直接设为封面（不裁切）：")
        lbl_hint.setObjectName("MutedHintLabel")
        lbl_hint.setWordWrap(True)
        root.addWidget(lbl_hint)

        self.photo_list = QListWidget()
        self.photo_list.setObjectName("PhotoGrid")
        self.photo_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.photo_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.photo_list.setMovement(QListWidget.Movement.Static)
        self.photo_list.setUniformItemSizes(True)
        self.photo_list.setIconSize(QSize(180, 128))
        self.photo_list.setGridSize(QSize(204, 186))
        self.photo_list.setWordWrap(True)
        self.photo_list.setSpacing(6)
        self.photo_list.itemDoubleClicked.connect(self._on_crop_and_apply_clicked)
        root.addWidget(self.photo_list, 1)

        self._species_aliases = self.catalog.taxonomy.aliases_for_cn(species_cn)
        photos = self.catalog.db.query_photos(
            FilterQuery(
                exact_species_cn=species_cn,
                exact_species_aliases=self._species_aliases,
                include_rejected=False,
                limit=500,
            )
        )
        cover_info = self.catalog.db.get_species_cover_info(species_cn, aliases=self._species_aliases)
        current_cover_id = cover_info[0] if cover_info is not None else None
        self._current_cover_id = current_cover_id
        self._current_cover_crop = cover_info[1] if cover_info is not None else None
        self._photos_by_id = {p.photo_id: p for p in photos if p.photo_id is not None}

        thumb_dir = self.catalog.config.thumbnail_dir
        for idx, photo in enumerate(photos):
            if photo.photo_id is None:
                continue
            is_cur = current_cover_id is not None and photo.photo_id == current_cover_id
            cur_crop = self._current_cover_crop if is_cur else None
            img_path = _resolve_cover_render_path(
                photo.thumbnail_path,
                photo.file_path,
                thumbnail_dir=thumb_dir,
                has_crop=cur_crop is not None,
            )
            pix = render_species_guide_pixmap(
                img_path,
                width=176,
                height=124,
                is_lit=True,
                photo_count=0,
                cover_crop=cur_crop,
            )
            prefix = ("★ 当前封面(已裁切)\n" if cur_crop is not None else "★ 当前封面\n") if is_cur else ""
            sub_parts = [p for p in (photo.taken_date or "", photo.display_location) if p]
            sub_txt = " · ".join(sub_parts) if sub_parts else photo.file_name
            if len(sub_txt) > 24:
                sub_txt = sub_txt[:22] + "…"
            item = QListWidgetItem(QIcon(pix), f"{prefix}{sub_txt}")
            item.setData(Qt.ItemDataRole.UserRole, photo.photo_id)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            item.setToolTip(f"{photo.file_name}\n拍摄日期：{photo.taken_date or '未知'}\n地点：{photo.display_location or '未填'}")
            self.photo_list.addItem(item)
            if is_cur or (current_cover_id is None and idx == 0):
                self.photo_list.setCurrentItem(item)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_reset = QPushButton("恢复默认封面")
        self.btn_reset.setObjectName("SubtleActionBtn")
        self.btn_reset.setEnabled(current_cover_id is not None)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.clicked.connect(self._on_reset_clicked)
        btn_row.addWidget(self.btn_reset)

        btn_row.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("SubtleActionBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        self.btn_apply = QPushButton("直接设为封面")
        self.btn_apply.setObjectName("SubtleActionBtn")
        self.btn_apply.setEnabled(self.photo_list.count() > 0)
        self.btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        btn_row.addWidget(self.btn_apply)

        self.btn_crop_apply = QPushButton("✂️ 裁切选区并设为封面...")
        self.btn_crop_apply.setObjectName("PrimaryButton")
        self.btn_crop_apply.setMinimumWidth(164)
        self.btn_crop_apply.setMinimumHeight(32)
        self.btn_crop_apply.setEnabled(self.photo_list.count() > 0)
        self.btn_crop_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_crop_apply.clicked.connect(self._on_crop_and_apply_clicked)
        btn_row.addWidget(self.btn_crop_apply)

        root.addLayout(btn_row)

    def _on_apply_clicked(self) -> None:
        item = self.photo_list.currentItem()
        if item is None:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(pid, int):
            self.catalog.db.set_species_cover(self.species_cn, pid, crop_rect=None, aliases=self._species_aliases)
            self.selected_photo_id = pid
            self.selected_crop = None
            self.accept()

    def _on_crop_and_apply_clicked(self) -> None:
        item = self.photo_list.currentItem()
        if item is None:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(pid, int):
            return
        photo = self._photos_by_id.get(pid)
        if photo is None:
            self._on_apply_clicked()
            return
        src_path = _resolve_cover_render_path(
            photo.thumbnail_path,
            photo.file_path,
            thumbnail_dir=self.catalog.config.thumbnail_dir,
            has_crop=True,
        )
        if src_path is None:
            self._on_apply_clicked()
            return
        taxon = self.catalog.taxonomy.lookup_by_cn(self.species_cn)
        init_crop = self._current_cover_crop if pid == self._current_cover_id else None
        dlg = CoverCropDialog(
            self,
            src_path,
            self.species_cn,
            scientific_name=taxon.scientific_name if taxon else "",
            family_cn=taxon.family_cn if taxon else "",
            initial_crop=init_crop,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            crop = dlg.selected_crop()
            self.catalog.db.set_species_cover(self.species_cn, pid, crop_rect=crop, aliases=self._species_aliases)
            self.selected_photo_id = pid
            self.selected_crop = crop
            self.accept()

    def _on_reset_clicked(self) -> None:
        self.catalog.db.clear_species_cover(self.species_cn, aliases=self._species_aliases)
        self.cleared_custom = True
        self.accept()


_UNRESOLVED_COVER = object()


class _FieldGuideCardModel(QAbstractListModel):
    """O(1) virtualized model for Field Guide species cards with zero-stat path cache & async cover loader."""

    def __init__(self, parent: QWidget | None = None, thumbnail_dir=None) -> None:
        super().__init__(parent)
        self._thumbnail_dir = thumbnail_dir
        self._cards: list[FieldGuideSpeciesCard] = []
        self._resolved_covers: list[object] = []
        self._icon_cache: OrderedDict[tuple, QIcon] = OrderedDict()
        self._cached_theme_sig: tuple[str, str] = ("", "")
        self.cover_loader = AsyncSpeciesCoverLoader(self, max_cache=480, max_threads=3)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._cards)

    def set_cards(self, cards: list[FieldGuideSpeciesCard]) -> None:
        tok = get_active_theme()
        theme_sig = (tok.skin, tok.mode)
        if theme_sig != self._cached_theme_sig:
            self._icon_cache.clear()
            self._cached_theme_sig = theme_sig
        self.cover_loader.reset_generation(clear_cache=False)
        self.beginResetModel()
        self._cards = cards
        self._resolved_covers = [_UNRESOLVED_COVER] * len(cards)
        self.endResetModel()

    def clear_cache(self) -> None:
        self._icon_cache.clear()
        self._resolved_covers = [_UNRESOLVED_COVER] * len(self._cards)
        self.cover_loader.reset_generation(clear_cache=True)

    def card_at(self, row: int) -> FieldGuideSpeciesCard | None:
        if 0 <= row < len(self._cards):
            return self._cards[row]
        return None

    def _resolve_cover_once(self, row: int, card: FieldGuideSpeciesCard) -> str | None:
        if not card.is_lit:
            return None
        cached = self._resolved_covers[row]
        if cached is not _UNRESOLVED_COVER:
            return cached  # type: ignore[return-value]
        cover_path = _resolve_cover_render_path(
            card.cover_thumbnail_path,
            card.cover_file_path,
            thumbnail_dir=self._thumbnail_dir,
            has_crop=card.cover_crop is not None,
        )
        res = str(cover_path) if cover_path is not None else None
        self._resolved_covers[row] = res
        return res

    def fast_card_spec(self, row: int) -> tuple[FieldGuideSpeciesCard, str | None, AsyncSpeciesCoverLoader] | None:
        if not (0 <= row < len(self._cards)):
            return None
        card = self._cards[row]
        return (card, self._resolve_cover_once(row, card), self.cover_loader)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        row = index.row()
        if not index.isValid() or not (0 <= row < len(self._cards)):
            return None
        card = self._cards[row]

        if role == Qt.ItemDataRole.UserRole:
            return card.common_name_cn
        if role == Qt.ItemDataRole.UserRole + 1:
            return card.is_lit
        if role == Qt.ItemDataRole.DisplayRole:
            return ""
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            tok = get_active_theme()
            return QColor(tok.text_primary if card.is_lit else tok.text_muted)
        if role == Qt.ItemDataRole.DecorationRole:
            cover = self._resolve_cover_once(row, card)
            tok = get_active_theme()
            ckey = (
                tok.skin,
                tok.mode,
                cover,
                card.cover_crop,
                card.is_lit,
                card.photo_count,
                card.common_name_cn,
                card.scientific_name,
                card.family_cn,
            )
            cached = self._icon_cache.get(ckey)
            if cached is not None:
                self._icon_cache.move_to_end(ckey)
                return cached
            pix = render_species_guide_pixmap(
                cover,
                width=208,
                height=196,
                is_lit=card.is_lit,
                photo_count=card.photo_count,
                species_cn=card.common_name_cn,
                scientific_name=card.scientific_name,
                family_cn=card.family_cn,
                cover_crop=card.cover_crop,
            )
            icon = QIcon(pix)
            self._icon_cache[ckey] = icon
            while len(self._icon_cache) > 160:
                self._icon_cache.popitem(last=False)
            return icon
        if role == Qt.ItemDataRole.ToolTipRole:
            if card.is_lit:
                first_seen = f"\n首次拍摄: {card.first_seen_date}" if card.first_seen_date else ""
                return (
                    f"【已点亮】{card.common_name_cn} ({card.scientific_name})\n"
                    f"分类：{card.order_cn} > {card.family_cn}\n"
                    f"收录照片：{card.photo_count} 张{first_seen}\n"
                    f"双击查看该鸟种全部照片"
                )
            return (
                f"【未点亮】{card.common_name_cn} ({card.scientific_name})\n"
                f"分类：{card.order_cn} > {card.family_cn}\n"
                f"英文名：{card.common_name_en}"
            )
        return None


class _FieldGuideItemProxy:
    __slots__ = ("_model", "row")

    def __init__(self, model: _FieldGuideCardModel, row: int) -> None:
        self._model = model
        self.row = row

    def data(self, role: int):
        return self._model.data(self._model.index(self.row, 0), role)


class _FieldGuideListView(QListView):
    """Virtualized Field Guide grid with QListWidget-compatible count/itemAt/doubleClicked helpers."""

    itemDoubleClicked = Signal(object)

    def __init__(self, model: _FieldGuideCardModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._guide_model = model
        self.setModel(model)
        # SinglePass + uniform grid sizes gives instant exact scrollbar bounds & zero-drift scroll restore
        self.setLayoutMode(QListView.LayoutMode.SinglePass)
        self.doubleClicked.connect(
            lambda idx: self.itemDoubleClicked.emit(_FieldGuideItemProxy(self._guide_model, idx.row()))
            if idx.isValid()
            else None
        )

    def count(self) -> int:
        return self._guide_model.rowCount()

    def itemAt(self, pos: QPoint) -> _FieldGuideItemProxy | None:
        idx = self.indexAt(pos)
        return _FieldGuideItemProxy(self._guide_model, idx.row()) if idx.isValid() else None


class FieldGuideView(QWidget):
    """Visual checklist of bird species showing photographed ('lit') vs unphotographed birds."""

    species_selected = Signal(str)  # Emits common_name_cn to filter gallery photos
    assign_selected_photos_to_species = Signal(str)  # Emits common_name_cn

    def __init__(self, catalog: CatalogService) -> None:
        super().__init__()
        self.catalog = catalog
        self._scope = "china"  # "china" | "world"
        self._status_filter = "all"
        self._families_by_order: dict[str, list[str]] = {}
        self._updating_combos = False

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(120)
        self._search_debounce.timeout.connect(self.refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 10)
        root.setSpacing(12)

        # 1. Compact Hero Life-List Dashboard Card (slimmed to give grid extra breathing room)
        self.banner = QFrame()
        self.banner.setObjectName("GuideHeroBanner")
        banner_layout = QVBoxLayout(self.banner)
        banner_layout.setContentsMargins(16, 10, 16, 10)
        banner_layout.setSpacing(7)

        top_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_inline = QHBoxLayout()
        title_inline.setSpacing(10)
        self.lbl_title = QLabel("")
        self.lbl_title.setObjectName("GuideHeroTitle")
        self._sync_hero_title()
        title_inline.addWidget(self.lbl_title)
        self.lbl_matched_info = QLabel("")
        self.lbl_matched_info.setObjectName("AccentSecondaryLabel")
        title_inline.addWidget(self.lbl_matched_info)
        title_inline.addStretch(1)
        title_col.addLayout(title_inline)

        hint_lbl = QLabel("支持拼音首字母检索（如 ptcn 翠鸟） · 双击卡片看照片 · 右键可换封面或归入照片")
        hint_lbl.setObjectName("MutedHintLabel")
        title_col.addWidget(hint_lbl)
        top_row.addLayout(title_col, 1)

        # Crisp KPI Stat Cluster on the right
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(18)

        self.lbl_kpi_lit = QLabel("0")
        self.lbl_kpi_lit.setObjectName("GuideKpiPrimary")
        self.lbl_kpi_orders = QLabel("0 目 · 0 科")
        self.lbl_kpi_orders.setObjectName("GuideKpiPill")
        self.lbl_kpi_pct = QLabel("0.0%")
        self.lbl_kpi_pct.setObjectName("GuideKpiSecondary")
        self.lbl_kpi_photos = QLabel("0")
        self.lbl_kpi_photos.setObjectName("GuideKpiNeutral")

        for val_lbl, cap_txt in (
            (self.lbl_kpi_lit, "已点亮鸟种"),
            (self.lbl_kpi_orders, "覆盖目科"),
            (self.lbl_kpi_pct, "名录覆盖率"),
            (self.lbl_kpi_photos, "收录鸟片"),
        ):
            box = QVBoxLayout()
            box.setSpacing(1)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
            cap = QLabel(cap_txt)
            cap.setAlignment(Qt.AlignmentFlag.AlignRight)
            cap.setObjectName("MutedHintLabel")
            box.addWidget(val_lbl)
            box.addWidget(cap)
            kpi_row.addLayout(box)

        top_row.addLayout(kpi_row)
        banner_layout.addLayout(top_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        banner_layout.addWidget(self.progress_bar)

        # Kept updated for programmatic consumers/tests without consuming redundant vertical height
        self.lbl_stats = QLabel("已点亮 0 / 0 种 (0.0%) · 共收录 0 张鸟片")
        self.lbl_stats.setVisible(False)
        root.addWidget(self.banner)

        # 2. Filter Bar (Segmented Scope + Segmented Lit Status + Order/Family + Spotlight Search)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)

        scope_cap = QFrame()
        scope_cap.setObjectName("SegmentedCapsule")
        scope_cap_l = QHBoxLayout(scope_cap)
        scope_cap_l.setContentsMargins(3, 3, 3, 3)
        scope_cap_l.setSpacing(2)

        self.btn_scope_china = QPushButton("中国名录")
        self.btn_scope_world = QPushButton("全球名录")
        self.btn_scope_region = QPushButton("地区统计")
        for b in (self.btn_scope_china, self.btn_scope_world, self.btn_scope_region):
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            scope_cap_l.addWidget(b)
        self.btn_scope_china.setChecked(True)
        filter_row.addWidget(scope_cap)

        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self.scope_group.addButton(self.btn_scope_china, 0)
        self.scope_group.addButton(self.btn_scope_world, 1)
        self.scope_group.addButton(self.btn_scope_region, 2)
        self.scope_group.idClicked.connect(self._on_scope_changed)

        self.checklist_filters_host = QWidget()
        self.checklist_filters_host.setObjectName("TransparentContainer")
        cf_lay = QHBoxLayout(self.checklist_filters_host)
        cf_lay.setContentsMargins(0, 0, 0, 0)
        cf_lay.setSpacing(8)

        status_cap = QFrame()
        status_cap.setObjectName("SegmentedCapsule")
        status_cap_l = QHBoxLayout(status_cap)
        status_cap_l.setContentsMargins(3, 3, 3, 3)
        status_cap_l.setSpacing(2)

        self.btn_all = QPushButton("全部")
        self.btn_lit = QPushButton("已点亮")
        self.btn_unlit = QPushButton("未点亮")
        for b in (self.btn_all, self.btn_lit, self.btn_unlit):
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            status_cap_l.addWidget(b)
        self.btn_all.setChecked(True)
        cf_lay.addWidget(status_cap)

        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_group.addButton(self.btn_all, 0)
        self.filter_group.addButton(self.btn_lit, 1)
        self.filter_group.addButton(self.btn_unlit, 2)
        self.filter_group.idClicked.connect(self._on_status_btn_clicked)

        self.combo_order = QComboBox()
        self.combo_order.setMinimumWidth(124)
        self.combo_order.currentIndexChanged.connect(self._on_order_changed)
        cf_lay.addWidget(self.combo_order)

        self.combo_family = QComboBox()
        self.combo_family.setMinimumWidth(132)
        self.combo_family.currentIndexChanged.connect(self._on_family_changed)
        cf_lay.addWidget(self.combo_family)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("SpotlightSearch")
        self.search_edit.setPlaceholderText("搜索鸟名 / 拼音首字母(如 ptcn、btb、hlpl) / 全拼 / 学名 / 科属...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _t: self._search_debounce.start())
        cf_lay.addWidget(self.search_edit, 1)

        filter_row.addWidget(self.checklist_filters_host, 1)
        self._filter_row_spacer = QWidget()
        self._filter_row_spacer.setObjectName("TransparentContainer")
        self._filter_row_spacer.setVisible(False)
        filter_row.addWidget(self._filter_row_spacer, 1)
        root.addLayout(filter_row)

        # 3. Stacked Content: Page 0 = Virtualized Checklist Grid | Page 1 = BirdReport-style Regional Map & Stats
        self.content_stack = QStackedWidget()

        self._grid_model = _FieldGuideCardModel(self, thumbnail_dir=self.catalog.config.thumbnail_dir)
        self.grid = _FieldGuideListView(self._grid_model)
        self.grid.setObjectName("FieldGuideGrid")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(QSize(208, 196))
        self.grid.setGridSize(QSize(222, 210))
        self.grid.setWordWrap(False)
        self.grid.setSpacing(0)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.verticalScrollBar().setSingleStep(42)
        self.grid.verticalScrollBar().valueChanged.connect(self._sync_visible_cover_window)
        self._grid_model.cover_loader.rows_ready.connect(self._on_cover_rows_ready)
        self._responsive_grid = ResponsiveGridLayoutController(
            self.grid,
            ideal_card_w=208,
            min_card_w=176,
            max_card_w=252,
            aspect_h_over_w=0.942,
            cell_pad=14,
            on_layout_changed=self._sync_visible_cover_window,
        )
        self._ripple_delegate = RippleGridDelegate(self.grid)
        self.grid.setItemDelegate(self._ripple_delegate)
        self.grid.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._on_context_menu)
        self.content_stack.addWidget(self.grid)

        self.regional_view = RegionalBirdStatsView(self.catalog, self)
        self.regional_view.species_selected.connect(self.species_selected.emit)
        self.regional_view.cover_picker_requested.connect(self.open_cover_picker)
        self.content_stack.addWidget(self.regional_view)

        root.addWidget(self.content_stack, 1)

    def _sync_visible_cover_window(self) -> None:
        vp = self.grid.viewport()
        if vp is None:
            return
        grid_sz = self.grid.gridSize()
        cell_w = max(1, grid_sz.width())
        cell_h = max(1, grid_sz.height())
        cols = max(1, vp.width() // cell_w)
        scroll_y = self.grid.verticalScrollBar().value()
        first_row = max(0, (scroll_y // cell_h) * cols - cols * 3)
        vis_rows = (vp.height() // cell_h + 4) * cols
        self._grid_model.cover_loader.set_visible_row_range(first_row, first_row + vis_rows + cols * 3)

    def _on_cover_rows_ready(self, rows: set[int]) -> None:
        vp = self.grid.viewport()
        if vp is None or not rows:
            return
        vp_rect = vp.rect()
        total = self._grid_model.rowCount()
        dirty = None
        for r in rows:
            if 0 <= r < total:
                rect = self.grid.visualRect(self._grid_model.index(r, 0))
                if rect.isValid() and rect.intersects(vp_rect):
                    dirty = rect if dirty is None else dirty.united(rect)
        if dirty is not None:
            vp.update(dirty)

    def _active_taxonomy_label(self) -> str:
        from bird_gallery.taxonomy import TAXONOMY_STANDARD_ZHENG4

        return "郑四版" if self.catalog.taxonomy.display_standard == TAXONOMY_STANDARD_ZHENG4 else "AviList"

    def _sync_hero_title(self) -> None:
        std_lbl = self._active_taxonomy_label()
        scope_label = f"中国鸟类名录（{std_lbl}）" if self._scope == "china" else f"全球鸟类名录（{std_lbl}）"
        self.lbl_title.setText(f"个人观鸟生涯图鉴  ·  {scope_label}")

    def _on_scope_changed(self, btn_id: int) -> None:
        if btn_id == 2:
            self._scope = "region"
            self.banner.setVisible(False)
            self.checklist_filters_host.setVisible(False)
            self._filter_row_spacer.setVisible(True)
            self.content_stack.setCurrentIndex(1)
            self.regional_view.refresh()
            return

        self._scope = "china" if btn_id == 0 else "world"
        self.banner.setVisible(True)
        self.checklist_filters_host.setVisible(True)
        self._filter_row_spacer.setVisible(False)
        self.content_stack.setCurrentIndex(0)
        self._sync_hero_title()
        self._updating_combos = True
        self.combo_order.clear()
        self.combo_family.clear()
        self._updating_combos = False
        self.refresh()

    def _on_status_btn_clicked(self, btn_id: int) -> None:
        self._status_filter = {0: "all", 1: "lit", 2: "unlit"}.get(btn_id, "all")
        self.refresh()

    def _on_order_changed(self) -> None:
        if self._updating_combos:
            return
        self._updating_combos = True
        selected_order = self.combo_order.currentData()
        self.combo_family.clear()
        self.combo_family.addItem("全部科", None)
        if selected_order and selected_order in self._families_by_order:
            for fam in self._families_by_order[selected_order]:
                self.combo_family.addItem(fam, fam)
        self._updating_combos = False
        self.refresh()

    def _on_family_changed(self) -> None:
        if not self._updating_combos:
            self.refresh()

    def capture_view_state(self) -> dict[str, object]:
        """Snapshot active sub-view, scrollbar position, and current row before leaving Field Guide."""
        return {
            "scope": self._scope,
            "content_idx": int(self.content_stack.currentIndex()),
            "grid_scroll_y": int(self.grid.verticalScrollBar().value()),
            "grid_current_row": int(self.grid.currentIndex().row()) if self.grid.currentIndex().isValid() else -1,
            "regional_scroll_y": int(self.regional_view.species_grid.verticalScrollBar().value()),
            "regional_current_row": (
                int(self.regional_view.species_grid.currentIndex().row())
                if self.regional_view.species_grid.currentIndex().isValid()
                else -1
            ),
        }

    def restore_view_state(self, state: dict[str, object] | None) -> None:
        """Restore Field Guide scrollbar position & selection after returning from Photo Grid."""
        if not state:
            return
        content_idx = int(state.get("content_idx", 0))
        if content_idx in (0, 1):
            self.content_stack.setCurrentIndex(content_idx)

        def _apply_scroll() -> None:
            if content_idx == 1:
                view = self.regional_view.species_grid
                target_y = int(state.get("regional_scroll_y", 0))
                cur_row = int(state.get("regional_current_row", -1))
            else:
                view = self.grid
                target_y = int(state.get("grid_scroll_y", 0))
                cur_row = int(state.get("grid_current_row", -1))

            view.doItemsLayout()
            model = view.model()
            if model is not None and 0 <= cur_row < model.rowCount():
                idx = model.index(cur_row, 0)
                if idx.isValid():
                    view.selectionModel().setCurrentIndex(
                        idx, view.selectionModel().SelectionFlag.NoUpdate
                    )
            sb = view.verticalScrollBar()
            sb.setValue(max(0, min(sb.maximum(), target_y)))

        _apply_scroll()
        QTimer.singleShot(0, _apply_scroll)

    def refresh(self, *, preserve_scroll: bool = False) -> None:
        saved_state = self.capture_view_state() if preserve_scroll else None
        if self._scope == "region":
            self.regional_view.refresh()
            if saved_state is not None:
                self.restore_view_state(saved_state)
            return
        self._sync_hero_title()
        selected_order = self.combo_order.currentData()
        selected_family = self.combo_family.currentData()

        overview: FieldGuideOverview = self.catalog.get_field_guide(
            scope=self._scope,
            status_filter=self._status_filter,
            order_cn=selected_order,
            family_cn=selected_family,
            keyword=self.search_edit.text(),
            max_cards=1600 if self._scope == "china" else 360,
        )
        self._families_by_order = overview.families_by_order

        if self.combo_order.count() <= 1 or self.combo_order.count() != len(overview.orders) + 1:
            self._updating_combos = True
            prev_order = selected_order
            self.combo_order.clear()
            self.combo_order.addItem("全部目", None)
            for ord_name in overview.orders:
                self.combo_order.addItem(ord_name, ord_name)
            if prev_order:
                idx = self.combo_order.findData(prev_order)
                if idx >= 0:
                    self.combo_order.setCurrentIndex(idx)
            if self.combo_family.count() == 0:
                self.combo_family.addItem("全部科", None)
            self._updating_combos = False

        total = max(1, overview.total_checklist_count)
        pct = (overview.lit_count / total) * 100.0
        lit_orders = {c.order_cn for c in overview.cards if c.is_lit and c.order_cn}
        lit_families = {c.family_cn for c in overview.cards if c.is_lit and c.family_cn}
        sp_tree = self.catalog.get_photographed_species_tree()
        ord_total = len(sp_tree) if sp_tree else len(lit_orders)
        fam_total = sum(len(fams) for _, _, fams in sp_tree) if sp_tree else len(lit_families)
        from bird_gallery.gui.motion_preview_18 import set_odometer_label_text

        set_odometer_label_text(self.lbl_kpi_lit, f"{overview.lit_count} / {overview.total_checklist_count}")
        self.lbl_kpi_orders.setText(f"{ord_total} 目 · {fam_total} 科")
        set_odometer_label_text(self.lbl_kpi_pct, f"{pct:.1f}%")
        set_odometer_label_text(self.lbl_kpi_photos, str(overview.total_bird_photos))
        self.lbl_stats.setText(
            f"点亮进度：{overview.lit_count} / {overview.total_checklist_count} 种  ·  共收录 {overview.total_bird_photos} 张归类鸟片"
        )
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(overview.lit_count)

        if overview.matched_count > len(overview.cards):
            self.lbl_matched_info.setText(
                f"匹配 {overview.matched_count} 种（当前展示前 {len(overview.cards)} 张卡片，输入拼音/选择目科可精准筛选）"
            )
        else:
            self.lbl_matched_info.setText(f"当前展示 {len(overview.cards)} 种")

        self._grid_model.set_cards(list(overview.cards))
        if saved_state is not None:
            self.restore_view_state(saved_state)
        elif overview.cards:
            self._ripple_delegate.trigger_ripple()

    def _on_item_double_clicked(self, item: object) -> None:
        species_cn = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if species_cn:
            self.species_selected.emit(species_cn)

    def _on_context_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        if item is None:
            return
        species_cn = str(item.data(Qt.ItemDataRole.UserRole) or "")
        is_lit = bool(item.data(Qt.ItemDataRole.UserRole + 1))
        if not species_cn:
            return

        menu = QMenu(self)
        act_view = QAction(f"🔍 查看「{species_cn}」的所有照片", self)
        act_view.triggered.connect(lambda: self.species_selected.emit(species_cn))
        menu.addAction(act_view)

        if is_lit:
            act_cover = QAction(f"🖼️ 更换「{species_cn}」图鉴封面...", self)
            act_cover.triggered.connect(lambda: self.open_cover_picker(species_cn))
            menu.addAction(act_cover)

            sp_aliases = self.catalog.taxonomy.aliases_for_cn(species_cn)
            if self.catalog.db.get_species_cover_photo_id(species_cn, aliases=sp_aliases) is not None:
                act_reset_cover = QAction(f"↺ 恢复「{species_cn}」默认封面", self)

                def _reset_cover() -> None:
                    self.catalog.db.clear_species_cover(species_cn, aliases=sp_aliases)
                    self.invalidate_cache()
                    self.refresh()

                act_reset_cover.triggered.connect(_reset_cover)
                menu.addAction(act_reset_cover)

        menu.addSeparator()
        act_assign = QAction(f"📌 将当前选中的照片归类为「{species_cn}」", self)
        act_assign.triggered.connect(lambda: self.assign_selected_photos_to_species.emit(species_cn))
        menu.addAction(act_assign)

        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def invalidate_cache(self) -> None:
        """Drop cached rendered card pixmaps so updated covers or thumbnails re-render immediately."""
        self._grid_model.clear_cache()
        self.regional_view.invalidate_cache()

    def get_species_card_hero_snapshot(
        self,
        species_cn: str,
        target_widget: QWidget,
    ) -> tuple[QRect, QPixmap] | None:
        """Return (visual_rect_in_target_widget, cover_pixmap) for *species_cn* if currently visible."""
        if self._scope == "region" or not species_cn:
            return None
        vp = self.grid.viewport()
        if vp is None or not vp.isVisible():
            return None
        cards = self._grid_model._cards
        row = -1
        for i, c in enumerate(cards):
            if c.common_name_cn == species_cn:
                row = i
                break
        if row < 0:
            return None
        idx = self._grid_model.index(row, 0)
        rect = self.grid.visualRect(idx)
        if not rect.isValid() or not rect.intersects(vp.rect()):
            return None
        top_left = vp.mapTo(target_widget, rect.topLeft())
        mapped = QRect(top_left, rect.size()).adjusted(6, 6, -6, -42)
        if mapped.width() < 16 or mapped.height() < 16:
            mapped = QRect(top_left, rect.size())

        # Prefer already-cached fast cover pixmap from AsyncSpeciesCoverLoader (zero blocking I/O)
        spec = self._grid_model.fast_card_spec(row)
        pix = QPixmap()
        if spec is not None:
            card_obj, cover_path, loader = spec
            if cover_path:
                cached_pm = loader.get_resize_fallback(cover_path, card_obj.cover_crop)
                if cached_pm is not None and not cached_pm.isNull():
                    pix = cached_pm
        if pix.isNull():
            ic = self._grid_model.data(idx, Qt.ItemDataRole.DecorationRole)
            if isinstance(ic, QIcon) and not ic.isNull():
                pix = ic.pixmap(208, 196)
        if pix.isNull():
            return None
        return mapped, pix

    def open_cover_picker(self, species_cn: str) -> bool:
        """Open visual cover picker for *species_cn*; returns True if cover changed."""
        dlg = SpeciesCoverPickerDialog(self, self.catalog, species_cn)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.invalidate_cache()
            self.refresh()
            return True
        return False
