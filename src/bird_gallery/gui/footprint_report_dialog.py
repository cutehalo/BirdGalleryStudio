"""Interactive Birding Footprint Map & Song-Aesthetic Annual Big-Year Report Poster Studio."""

from __future__ import annotations

import json
import math
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.china_regions import gcj02_to_wgs84, wgs84_to_gcj02
from bird_gallery.db import GalleryDatabase
from bird_gallery.footprint_report import (
    POSTER_THEMES,
    POSTER_THEME_ORDER,
    BirdingReportData,
    ProvinceFootprint,
    SpotFootprint,
    build_birding_report,
    export_annual_report_poster,
    render_annual_report_poster,
)
from bird_gallery.gui.map_picker import (
    MAP_LAYERS,
    TileCacheManager,
    latlng_to_world_px,
    world_px_to_latlng,
)
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme

POSTER_PREFS_KEY = "annual_report_poster_prefs_v1"
_TILE_SIZE = 256


class FootprintMapWidget(QWidget):
    """Interactive China birding footprint map displaying glowing province & birding-spot bubbles."""

    province_clicked = Signal(str)  # canonical province name
    spot_clicked = Signal(str)  # spot name

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(460, 420)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._tile_mgr = TileCacheManager()
        self._tile_mgr.bridge.tile_loaded.connect(self._on_tile_loaded)
        self._layer = MAP_LAYERS[0]  # Gaode Chinese vector map

        # Default China view
        self._center_lat = 35.2
        self._center_lng = 104.5
        self._zoom = 4
        self._mode = "provinces"  # "provinces" | "spots"
        self._provinces: list[ProvinceFootprint] = []
        self._spots: list[SpotFootprint] = []
        self._selected_key: str = ""
        self._hit_bubbles: list[tuple[str, str, float, float, float, str]] = []  # (kind, key, sx, sy, radius, tip)

        self._dragging = False
        self._drag_moved = False
        self._drag_start_pos = QPoint()
        self._drag_start_world = (0.0, 0.0)

    def shutdown(self) -> None:
        self._tile_mgr.shutdown()

    def _on_tile_loaded(self, layer_id: str, z: int, x: int, y: int, img: QImage) -> None:
        self._tile_mgr.put_mem_cache(layer_id, z, x, y, img)
        if layer_id == self._layer.layer_id:
            self.update()

    def set_layer_by_id(self, layer_id: str) -> None:
        for spec in MAP_LAYERS:
            if spec.layer_id == layer_id:
                self._layer = spec
                self.update()
                return

    def set_data(self, provinces: list[ProvinceFootprint], spots: list[SpotFootprint]) -> None:
        self._provinces = list(provinces)
        self._spots = [s for s in spots if s.lat is not None and s.lng is not None]
        self.update()

    def set_display_mode(self, mode: str) -> None:
        self._mode = "spots" if mode == "spots" else "provinces"
        self.update()

    def set_selected_key(self, key: str) -> None:
        self._selected_key = key
        self.update()

    def reset_china_view(self) -> None:
        self._center_lat = 35.2
        self._center_lng = 104.5
        self._zoom = 4
        self.update()

    def focus_on(self, lat: float, lng: float, zoom: int = 6) -> None:
        self._center_lat = max(-80.0, min(80.0, lat))
        self._center_lng = max(-180.0, min(180.0, lng))
        self._zoom = max(3, min(15, zoom))
        self.update()

    def _display_latlng(self, lat: float, lng: float) -> tuple[float, float]:
        if self._layer.uses_gcj02:
            return wgs84_to_gcj02(lat, lng)
        return (lat, lng)

    def _latlng_to_screen(self, lat: float, lng: float) -> tuple[float, float]:
        dlat, dlng = self._display_latlng(lat, lng)
        clat, clng = self._display_latlng(self._center_lat, self._center_lng)
        cx, cy = latlng_to_world_px(clat, clng, self._zoom)
        wx, wy = latlng_to_world_px(dlat, dlng, self._zoom)
        sx = self.width() * 0.5 + (wx - cx)
        sy = self.height() * 0.5 + (wy - cy)
        return (sx, sy)

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        tok = get_active_theme()
        bg = QColor("#0F1A1D" if tok.is_dark else "#E8F0ED")
        p.fillRect(self.rect(), bg)

        # 1. Draw cached / live slippy map tiles
        clat, clng = self._display_latlng(self._center_lat, self._center_lng)
        center_wx, center_wy = latlng_to_world_px(clat, clng, self._zoom)
        half_w = self.width() * 0.5
        half_h = self.height() * 0.5

        min_tx = int(math.floor((center_wx - half_w) / _TILE_SIZE))
        max_tx = int(math.floor((center_wx + half_w) / _TILE_SIZE))
        min_ty = int(math.floor((center_wy - half_h) / _TILE_SIZE))
        max_ty = int(math.floor((center_wy + half_h) / _TILE_SIZE))

        any_tile_drawn = False
        for ty in range(min_ty, max_ty + 1):
            for tx in range(min_tx, max_tx + 1):
                tile = self._tile_mgr.get_or_request(self._layer, self._zoom, tx, ty)
                if tile is not None and not tile.isNull():
                    sx = int(round(half_w + tx * _TILE_SIZE - center_wx))
                    sy = int(round(half_h + ty * _TILE_SIZE - center_wy))
                    p.drawImage(sx, sy, tile)
                    any_tile_drawn = True

        # Subtle dark tint over bright tiles when app is in dark theme so emerald bubbles & map labels both stay crisp
        if any_tile_drawn and tok.is_dark:
            p.fillRect(self.rect(), QColor(12, 19, 24, 82))
        elif not any_tile_drawn:
            # Offline fallback: subtle Song-style latitude/longitude graticule
            grid_pen = QPen(QColor(255, 255, 255, 24) if tok.is_dark else QColor(30, 65, 55, 26), 1.0)
            p.setPen(grid_pen)
            for lon in range(70, 145, 10):
                x0, y0 = self._latlng_to_screen(55.0, float(lon))
                x1, y1 = self._latlng_to_screen(15.0, float(lon))
                p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
            for lat in range(15, 60, 10):
                x0, y0 = self._latlng_to_screen(float(lat), 70.0)
                x1, y1 = self._latlng_to_screen(float(lat), 140.0)
                p.drawLine(QPointF(x0, y0), QPointF(x1, y1))

        # 2. Draw glowing footprint bubbles (provinces or individual birding spots)
        self._hit_bubbles = []
        if self._mode == "provinces":
            max_sp = max([1] + [pr.species_count for pr in self._provinces])
            items_to_draw = [
                (
                    "province",
                    pr.province_canon,
                    pr.display_name,
                    pr.lat,
                    pr.lng,
                    pr.species_count,
                    f"{pr.display_name} · {pr.species_count} 种鸟 · {pr.photo_count} 张照片（点击查看详情）",
                )
                for pr in self._provinces
            ]
        else:
            max_sp = max([1] + [s.species_count for s in self._spots])
            items_to_draw = [
                (
                    "spot",
                    s.name,
                    s.name if len(s.name) <= 10 else s.name[:9] + "…",
                    float(s.lat),
                    float(s.lng),
                    s.species_count,
                    f"{s.name} · {s.species_count} 种鸟 · {s.photo_count} 张照片 · {s.visit_days} 天（点击定位）",
                )
                for s in self._spots
                if s.lat is not None and s.lng is not None
            ]

        # Draw smaller bubbles first so larger / selected bubbles sit cleanly on top
        items_to_draw.sort(key=lambda row: (row[1] == self._selected_key, row[5]))

        font_num = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
        font_lbl = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        fm_lbl = QFontMetricsF(font_lbl)

        for kind, key, label, lat, lng, sp_cnt, tip in items_to_draw:
            sx, sy = self._latlng_to_screen(lat, lng)
            if sx < -40 or sx > self.width() + 40 or sy < -40 or sy > self.height() + 40:
                continue
            ratio = math.sqrt(max(0.0, sp_cnt) / float(max_sp))
            radius = 12.0 + ratio * 14.0
            is_sel = key == self._selected_key

            # Outer glowing halo
            halo_col = QColor(245, 158, 11, 88) if is_sel else QColor(16, 185, 129, 72)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo_col)
            p.drawEllipse(QPointF(sx, sy), radius + 6.0, radius + 6.0)

            # Core solid bubble
            core_col = QColor("#F59E0B") if is_sel else QColor("#10B981")
            border_col = QColor("#FEF3C7") if is_sel else QColor("#ECFDF5")
            p.setBrush(core_col)
            p.setPen(QPen(border_col, 2.0))
            p.drawEllipse(QPointF(sx, sy), radius, radius)

            # Species count inside bubble
            p.setFont(font_num)
            p.setPen(QColor("#0B1410") if is_sel else QColor("#FFFFFF"))
            p.drawText(
                QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0),
                Qt.AlignmentFlag.AlignCenter,
                str(sp_cnt),
            )

            # Floating pill caption below bubble
            lw = fm_lbl.horizontalAdvance(label) + 12.0
            lh = fm_lbl.height() + 4.0
            lbl_rect = QRectF(sx - lw * 0.5, sy + radius + 3.0, lw, lh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 22, 26, 200))
            p.drawRoundedRect(lbl_rect, 6.0, 6.0)
            p.setFont(font_lbl)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, label)

            self._hit_bubbles.append((kind, key, sx, sy, radius + 6.0, tip))

        # Empty-state hint overlay
        if not items_to_draw:
            hint_rect = QRectF(self.width() * 0.5 - 190, self.height() * 0.5 - 26, 380, 52)
            p.setBrush(QColor(15, 23, 30, 210))
            p.setPen(QPen(QColor(148, 163, 184, 90), 1.0))
            p.drawRoundedRect(hint_rect, 10, 10)
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.setPen(QColor("#E2E8F0"))
            p.drawText(hint_rect, Qt.AlignmentFlag.AlignCenter, "该时间范围内暂未记录带省市/坐标的观鸟足迹")

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta > 0 and self._zoom < 15:
            self._zoom += 1
            self.update()
        elif delta < 0 and self._zoom > 3:
            self._zoom -= 1
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_moved = False
            self._drag_start_pos = event.position().toPoint()
            clat, clng = self._display_latlng(self._center_lat, self._center_lng)
            self._drag_start_world = latlng_to_world_px(clat, clng, self._zoom)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if self._dragging:
            dx = pos.x() - self._drag_start_pos.x()
            dy = pos.y() - self._drag_start_pos.y()
            if abs(dx) > 2 or abs(dy) > 2:
                self._drag_moved = True
            start_wx, start_wy = self._drag_start_world
            nlat, nlng = world_px_to_latlng(start_wx - dx, start_wy - dy, self._zoom)
            if self._layer.uses_gcj02:
                nlat, nlng = gcj02_to_wgs84(nlat, nlng)
            self._center_lat = max(-80.0, min(80.0, nlat))
            self._center_lng = max(-180.0, min(180.0, nlng))
            self.update()
            return

        hit = self._hit_test(pos.x(), pos.y())
        if hit is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            QToolTip.showText(event.globalPosition().toPoint(), hit[5], self)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if not self._drag_moved:
                pos = event.position().toPoint()
                hit = self._hit_test(pos.x(), pos.y())
                if hit is not None:
                    kind, key = hit[0], hit[1]
                    self._selected_key = key
                    self.update()
                    if kind == "province":
                        self.province_clicked.emit(key)
                    else:
                        self.spot_clicked.emit(key)
        super().mouseReleaseEvent(event)

    def _hit_test(self, x: float, y: float) -> tuple[str, str, float, float, float, str] | None:
        for item in reversed(self._hit_bubbles):
            dx = x - item[2]
            dy = y - item[3]
            if dx * dx + dy * dy <= item[4] * item[4]:
                return item
        return None


class FootprintReportDialog(QDialog):
    """Unified studio dialog for Personal Birding Footprint Map + Song-Aesthetic Annual Report Poster."""

    species_jump_requested = Signal(str)  # Emits common_name_cn to jump straight to that species in MainWindow

    def __init__(self, parent: QWidget | None, db: GalleryDatabase) -> None:
        super().__init__(parent)
        self.db = db
        self._stickers = StickerIconProvider()
        self._report: BirdingReportData = build_birding_report(self.db, year=None)
        self._last_poster_qimg: QImage | None = None
        self._selected_province: str = ""

        self.setWindowTitle("观鸟足迹地图与年度报告")
        self.resize(1140, 740)
        self.setMinimumSize(920, 620)
        apply_window_theme_chrome(self)

        self._poster_debounce = QTimer(self)
        self._poster_debounce.setSingleShot(True)
        self._poster_debounce.setInterval(60)
        self._poster_debounce.timeout.connect(self._render_poster_preview)

        self._build_ui()
        self._restore_poster_prefs()
        self._populate_year_selector()
        self._refresh_views()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # ---- Top Header Bar ----
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        lbl_title = QLabel("🗺️ 观鸟足迹地图与年度报告")
        lbl_title.setObjectName("CardTitle")
        top_row.addWidget(lbl_title)

        self.combo_year = QComboBox()
        self.combo_year.setMinimumWidth(138)
        self.combo_year.currentIndexChanged.connect(self._on_year_changed)
        top_row.addWidget(self.combo_year)

        top_row.addStretch(1)

        from bird_gallery.gui.motion_preview_18 import RadialCompletionRingWidget

        self.footprint_completion_ring = RadialCompletionRingWidget(diameter=44, parent=self)
        self.footprint_completion_ring.setToolTip("全国 34 省观鸟足迹点亮进度")
        top_row.addWidget(self.footprint_completion_ring)

        self.lbl_kpi_summary = QLabel("")
        self.lbl_kpi_summary.setObjectName("AccentSecondaryLabel")
        top_row.addWidget(self.lbl_kpi_summary)

        root.addLayout(top_row)

        # ---- Main Tabs ----
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_footprint_tab(), "🗺️ 观鸟足迹地图")
        self.tabs.addTab(self._build_poster_tab(), "📜 年度报告海报")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # ---- Bottom Close Row ----
        bot = QHBoxLayout()
        lbl_tip = QLabel("提示：双击右侧省份鸟种清单中的任意鸟种，可直接跳转至主界面筛选查看该鸟种照片")
        lbl_tip.setObjectName("MutedHintLabel")
        bot.addWidget(lbl_tip, 1)

        btn_close = QPushButton("关闭")
        btn_close.setObjectName("SubtleActionBtn")
        btn_close.clicked.connect(self.reject)
        bot.addWidget(btn_close)
        root.addLayout(bot)

    def _build_footprint_tab(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(12)

        # Left: Map + quick toolbar
        left_v = QVBoxLayout()
        left_v.setSpacing(6)

        map_bar = QHBoxLayout()
        map_bar.setSpacing(6)
        self.btn_mode_prov = QPushButton("按省份点亮")
        self.btn_mode_spot = QPushButton("按观鸟点展示")
        for b in (self.btn_mode_prov, self.btn_mode_spot):
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            map_bar.addWidget(b)
        self.btn_mode_prov.setChecked(True)
        self.map_mode_group = QButtonGroup(self)
        self.map_mode_group.setExclusive(True)
        self.map_mode_group.addButton(self.btn_mode_prov, 0)
        self.map_mode_group.addButton(self.btn_mode_spot, 1)
        self.map_mode_group.idClicked.connect(self._on_map_mode_changed)

        map_bar.addStretch(1)

        self.combo_map_layer = QComboBox()
        for spec in MAP_LAYERS:
            self.combo_map_layer.addItem(spec.title, spec.layer_id)
        self.combo_map_layer.setMinimumWidth(185)
        map_bar.addWidget(self.combo_map_layer)

        self.btn_reset_map = QPushButton("重置全中国视野")
        self.btn_reset_map.setObjectName("SubtleActionBtn")
        self.btn_reset_map.setCursor(Qt.CursorShape.PointingHandCursor)
        map_bar.addWidget(self.btn_reset_map)
        left_v.addLayout(map_bar)

        map_frame = QFrame()
        map_frame.setObjectName("InspectorCard")
        mf_l = QVBoxLayout(map_frame)
        mf_l.setContentsMargins(4, 4, 4, 4)
        self.map_widget = FootprintMapWidget()
        self.map_widget.province_clicked.connect(self._select_province)
        self.map_widget.spot_clicked.connect(self._select_spot)
        self.combo_map_layer.currentIndexChanged.connect(
            lambda _i: self.map_widget.set_layer_by_id(str(self.combo_map_layer.currentData() or "gaode_vec"))
        )
        self.btn_reset_map.clicked.connect(self.map_widget.reset_china_view)
        mf_l.addWidget(self.map_widget, 1)
        left_v.addWidget(map_frame, 1)
        layout.addLayout(left_v, 3)

        # Right: Lit Provinces Leaderboard + Selected Province Species List
        right_v = QVBoxLayout()
        right_v.setSpacing(8)

        lbl_prov_hdr = QLabel("已点亮省市足迹（点击定位并查看鸟种）")
        lbl_prov_hdr.setObjectName("CardTitle")
        right_v.addWidget(lbl_prov_hdr)

        self.prov_list = QListWidget()
        self.prov_list.setMinimumWidth(300)
        self.prov_list.setMaximumHeight(230)
        self.prov_list.currentRowChanged.connect(self._on_province_list_row_changed)
        right_v.addWidget(self.prov_list)

        self.lbl_detail_hdr = QLabel("选中地区记录鸟种")
        self.lbl_detail_hdr.setObjectName("CardTitle")
        right_v.addWidget(self.lbl_detail_hdr)

        self.lbl_detail_sub = QLabel("")
        self.lbl_detail_sub.setObjectName("MutedHintLabel")
        self.lbl_detail_sub.setWordWrap(True)
        right_v.addWidget(self.lbl_detail_sub)

        self.species_list = QListWidget()
        self.species_list.setIconSize(QSize(24, 24))
        self.species_list.itemDoubleClicked.connect(self._on_species_double_clicked)
        right_v.addWidget(self.species_list, 1)

        layout.addLayout(right_v, 2)
        return page

    def _build_poster_tab(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(14)

        # Left: Live Poster Preview
        preview_card = QFrame()
        preview_card.setObjectName("InspectorCard")
        pv_l = QVBoxLayout(preview_card)
        pv_l.setContentsMargins(12, 12, 12, 12)
        self.lbl_poster_preview = QLabel("正在渲染年度海报...")
        self.lbl_poster_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_poster_preview.setMinimumSize(360, 480)
        pv_l.addWidget(self.lbl_poster_preview, 1)
        layout.addWidget(preview_card, 3)

        # Right: Poster Customization & Export
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFixedWidth(370)

        panel = QWidget()
        rv = QVBoxLayout(panel)
        rv.setContentsMargins(2, 0, 6, 0)
        rv.setSpacing(10)

        # Card 1: 4 Song Poster Themes
        card_theme = QFrame()
        card_theme.setObjectName("InspectorCard")
        tv = QVBoxLayout(card_theme)
        tv.setContentsMargins(12, 10, 12, 10)
        tv.setSpacing(8)
        lbl_t = QLabel("海报宋韵配色")
        lbl_t.setObjectName("CardTitle")
        tv.addWidget(lbl_t)

        tgrid = QGridLayout()
        tgrid.setSpacing(6)
        self.poster_theme_group = QButtonGroup(self)
        self.poster_theme_group.setExclusive(True)
        self._poster_theme_btns: dict[str, QPushButton] = {}
        for idx, key in enumerate(POSTER_THEME_ORDER):
            btn = QPushButton(POSTER_THEMES[key].label)
            btn.setObjectName("SegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(30)
            self.poster_theme_group.addButton(btn, idx)
            self._poster_theme_btns[key] = btn
            tgrid.addWidget(btn, idx // 2, idx % 2)
        self._poster_theme_btns["xuanzhi"].setChecked(True)
        self.poster_theme_group.idClicked.connect(lambda _i: self._poster_debounce.start())
        tv.addLayout(tgrid)
        rv.addWidget(card_theme)

        # Card 2: Personalization
        card_meta = QFrame()
        card_meta.setObjectName("InspectorCard")
        mv = QVBoxLayout(card_meta)
        mv.setContentsMargins(12, 10, 12, 10)
        mv.setSpacing(7)
        lbl_m = QLabel("标题与署名印章")
        lbl_m.setObjectName("CardTitle")
        mv.addWidget(lbl_m)

        self.edit_poster_title = QLineEdit()
        self.edit_poster_title.setPlaceholderText("留空默认使用「2026 年度观鸟报告 / 生涯总览」")
        self.edit_poster_title.textChanged.connect(lambda _t: self._poster_debounce.start())
        mv.addWidget(QLabel("海报标题"))
        mv.addWidget(self.edit_poster_title)

        self.edit_author = QLineEdit()
        self.edit_author.setPlaceholderText("可选：填入您的观鸟人昵称")
        self.edit_author.textChanged.connect(lambda _t: self._poster_debounce.start())
        mv.addWidget(QLabel("观鸟人署名"))
        mv.addWidget(self.edit_author)

        self.edit_seal = QLineEdit("鸟羽集")
        self.edit_seal.setMaxLength(4)
        self.edit_seal.setPlaceholderText("1~4 字朱砂印文")
        self.edit_seal.textChanged.connect(lambda _t: self._poster_debounce.start())
        mv.addWidget(QLabel("朱砂印章（1~4字）"))
        mv.addWidget(self.edit_seal)
        rv.addWidget(card_meta)

        # Card 3: Highlights Summary
        card_hl = QFrame()
        card_hl.setObjectName("InspectorCard")
        hv = QVBoxLayout(card_hl)
        hv.setContentsMargins(12, 10, 12, 10)
        hv.setSpacing(6)
        lbl_h = QLabel("统计亮点摘要")
        lbl_h.setObjectName("CardTitle")
        hv.addWidget(lbl_h)

        self.lbl_highlights = QLabel("")
        self.lbl_highlights.setObjectName("SecondaryBodyLabel")
        self.lbl_highlights.setWordWrap(True)
        hv.addWidget(self.lbl_highlights)
        rv.addWidget(card_hl)

        rv.addStretch(1)

        self.btn_export_poster = QPushButton("导出高清年度海报 (1080×1920)...")
        self.btn_export_poster.setObjectName("PrimaryButton")
        self.btn_export_poster.setMinimumHeight(36)
        self.btn_export_poster.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_poster.clicked.connect(self._export_poster)
        rv.addWidget(self.btn_export_poster)

        scroll.setWidget(panel)
        layout.addWidget(scroll, 0)
        return page

    def _selected_poster_theme_key(self) -> str:
        cid = self.poster_theme_group.checkedId()
        if 0 <= cid < len(POSTER_THEME_ORDER):
            return POSTER_THEME_ORDER[cid]
        return "xuanzhi"

    def _restore_poster_prefs(self) -> None:
        raw = self.db.get_setting(POSTER_PREFS_KEY, "")
        if not raw:
            return
        try:
            prefs = json.loads(raw)
            if not isinstance(prefs, dict):
                return
            tk = str(prefs.get("theme_key") or "xuanzhi")
            if tk in self._poster_theme_btns:
                self._poster_theme_btns[tk].setChecked(True)
            if "author_name" in prefs:
                self.edit_author.setText(str(prefs["author_name"]))
            if "seal_text" in prefs:
                self.edit_seal.setText(str(prefs["seal_text"])[:4])
        except Exception:
            pass

    def _save_poster_prefs(self) -> None:
        prefs = {
            "theme_key": self._selected_poster_theme_key(),
            "author_name": self.edit_author.text().strip(),
            "seal_text": self.edit_seal.text().strip()[:4],
        }
        self.db.set_setting(POSTER_PREFS_KEY, json.dumps(prefs, ensure_ascii=False))

    def _populate_year_selector(self) -> None:
        self.combo_year.blockSignals(True)
        self.combo_year.clear()
        self.combo_year.addItem("全部生涯（总览）", None)
        for y in self._report.available_years:
            self.combo_year.addItem(f"{y} 年度", y)
        self.combo_year.blockSignals(False)

    def _on_year_changed(self) -> None:
        yr = self.combo_year.currentData()
        self._report = build_birding_report(self.db, year=str(yr) if yr else None)
        self._refresh_views()

    def _on_map_mode_changed(self, btn_id: int) -> None:
        self.map_widget.set_display_mode("spots" if btn_id == 1 else "provinces")

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self._render_poster_preview()

    def _refresh_views(self) -> None:
        r = self._report
        from bird_gallery.gui.motion_preview_18 import set_odometer_label_text

        lifer_lbl = f"年度加新 {r.new_lifers} 种" if r.year else f"生涯 {r.total_species} 种"
        set_odometer_label_text(
            self.lbl_kpi_summary,
            f"已点亮 {r.provinces_count}/34 省 · {r.cities_count} 地市 · {r.spots_count} 鸟点 · {lifer_lbl} · {r.total_photos} 张鸟片",
        )
        self.footprint_completion_ring.set_progress(r.provinces_count / 34.0)

        # Update Footprint Map & Province List
        self.map_widget.set_data(r.provinces, r.spots)
        self.prov_list.blockSignals(True)
        self.prov_list.clear()
        for pr in r.provinces:
            txt = f"{pr.display_name}    ·    {pr.species_count} 种鸟 / {pr.photo_count} 张"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, pr.province_canon)
            self.prov_list.addItem(it)
        self.prov_list.blockSignals(False)

        if r.provinces:
            self.prov_list.setCurrentRow(0)
            self._show_province_detail(r.provinces[0])
        else:
            self.lbl_detail_hdr.setText("暂未点亮省市足迹")
            self.lbl_detail_sub.setText("为照片或观鸟报告关联观鸟点 / 省市后，地图将自动点亮您的全国观鸟足迹。")
            self.species_list.clear()

        # Highlights text for Poster tab
        hl_lines = [
            f"• 记录鸟种：{r.total_species} 种（实拍 {r.photographed_species} 种，{'年度加新' if r.year else '累计'} {r.new_lifers} 种）",
            f"• 足迹覆盖：{r.provinces_count} 省 · {r.cities_count} 地市 · {r.spots_count} 个观鸟点（出勤 {r.active_days} 天）",
            f"• 最丰收的一天：{r.busiest_day_summary or '暂无'}",
            f"• 主力器材：{r.favorite_camera or '未记录'} / {r.favorite_focal_mm or '未记录'}",
            f"• 最早 / 最晚出勤：{r.earliest_time + ' ~ ' + r.latest_time if (r.earliest_time and r.latest_time) else '未记录'}",
        ]
        self.lbl_highlights.setText("\n".join(hl_lines))
        self._render_poster_preview()

    def _on_province_list_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._report.provinces):
            pr = self._report.provinces[row]
            self._selected_province = pr.province_canon
            self.map_widget.set_selected_key(pr.province_canon)
            self.map_widget.focus_on(pr.lat, pr.lng, zoom=5)
            self._show_province_detail(pr)

    def _select_province(self, prov_canon: str) -> None:
        for idx, pr in enumerate(self._report.provinces):
            if pr.province_canon == prov_canon:
                self.prov_list.blockSignals(True)
                self.prov_list.setCurrentRow(idx)
                self.prov_list.blockSignals(False)
                self._show_province_detail(pr)
                break

    def _select_spot(self, spot_name: str) -> None:
        for sp in self._report.spots:
            if sp.name == spot_name:
                self.lbl_detail_hdr.setText(f"📍 {sp.name}（{sp.species_count} 种鸟）")
                admin = " · ".join(p for p in (sp.province, sp.city) if p)
                self.lbl_detail_sub.setText(
                    f"{admin + ' · ' if admin else ''}收录 {sp.photo_count} 张照片 · 到访 {sp.visit_days} 天"
                )
                self._populate_species_list(sp.species_list)
                break

    def _show_province_detail(self, pr: ProvinceFootprint) -> None:
        self.lbl_detail_hdr.setText(f"{pr.display_name} · 已记录 {pr.species_count} 种鸟")
        cities_str = "、".join(pr.cities[:8]) + (" 等" if len(pr.cities) > 8 else "")
        spots_str = "、".join(pr.spots[:5]) + (" 等" if len(pr.spots) > 5 else "")
        parts = []
        if cities_str:
            parts.append(f"地市：{cities_str}")
        if spots_str:
            parts.append(f"鸟点：{spots_str}")
        self.lbl_detail_sub.setText("  |  ".join(parts) if parts else f"收录 {pr.photo_count} 张鸟片")
        self._populate_species_list(pr.species_list)

    def _populate_species_list(self, species_names: list[str]) -> None:
        self.species_list.clear()
        for sp_cn in species_names:
            it = QListWidgetItem(sp_cn)
            it.setData(Qt.ItemDataRole.UserRole, sp_cn)
            ic = self._stickers.get_species_icon(sp_cn)
            if ic is not None and not ic.isNull():
                it.setIcon(ic)
            self.species_list.addItem(it)

    def _on_species_double_clicked(self, item: QListWidgetItem) -> None:
        sp_cn = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if sp_cn:
            self.species_jump_requested.emit(sp_cn)
            self.accept()

    def _render_poster_preview(self) -> None:
        self._last_poster_qimg = render_annual_report_poster(
            self._report,
            theme_key=self._selected_poster_theme_key(),
            author_name=self.edit_author.text().strip(),
            seal_text=self.edit_seal.text().strip(),
            custom_title=self.edit_poster_title.text().strip(),
        )
        self._update_poster_pixmap()

    def _update_poster_pixmap(self) -> None:
        if self._last_poster_qimg is None or self._last_poster_qimg.isNull():
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        tw = max(240, int(round((self.lbl_poster_preview.width() - 8) * dpr)))
        th = max(320, int(round((self.lbl_poster_preview.height() - 8) * dpr)))
        scaled = self._last_poster_qimg.scaled(
            tw,
            th,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pix = QPixmap.fromImage(scaled)
        pix.setDevicePixelRatio(dpr)
        self.lbl_poster_preview.setText("")
        self.lbl_poster_preview.setPixmap(pix)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_poster_pixmap()

    def _export_poster(self) -> None:
        self._save_poster_prefs()
        yr_tag = self._report.year or "生涯总览"
        default_name = f"鸟羽集_{yr_tag}_年度观鸟报告.png"
        default_dir = Path.home() / "Pictures"
        if not default_dir.exists():
            default_dir = Path.home()
        dest_str, _ = QFileDialog.getSaveFileName(
            self,
            "保存年度观鸟报告海报",
            str(default_dir / default_name),
            "PNG 高清无损海报 (*.png);;JPEG 图片 (*.jpg *.jpeg)",
        )
        if not dest_str:
            return
        try:
            saved = export_annual_report_poster(
                self._report,
                dest_str,
                theme_key=self._selected_poster_theme_key(),
                author_name=self.edit_author.text().strip(),
                seal_text=self.edit_seal.text().strip(),
                custom_title=self.edit_poster_title.text().strip(),
            )
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", f"保存年度报告海报失败：\n{exc}")
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("海报导出完成")
        box.setText(f"高清年度观鸟报告海报已保存至：\n{saved}")
        btn_open = box.addButton("打开所在文件夹", QMessageBox.ButtonRole.ActionRole)
        box.addButton("完成", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() == btn_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved.parent)))

    def _teardown(self) -> None:
        if getattr(self, "_teardown_done", False):
            return
        self._teardown_done = True
        self._save_poster_prefs()
        self.map_widget.shutdown()

    def done(self, result: int) -> None:
        self._teardown()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._teardown()
        super().closeEvent(event)
