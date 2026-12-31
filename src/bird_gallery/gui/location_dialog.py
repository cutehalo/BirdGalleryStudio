"""Favorite Birding Locations (with Province + Prefecture/City), Embedded Map Adjuster & eBird Hotspot Center."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.china_regions import (
    PROVINCE_TO_EBIRD_CODE,
    format_province_city,
    get_city_entry,
    get_province_center,
    infer_province_city,
    list_cities,
    list_provinces,
    normalize_province_name,
)
from bird_gallery.ebird import (
    EBirdLocationService,
    extract_ebird_loc_id,
    format_region_label,
)
from bird_gallery.gui.map_picker import MAP_LAYERS, MapPickerDialog, SlippyMapWidget
from bird_gallery.gui.region_selector import ChinaRegionComboLinker
from bird_gallery.gui.table_utils import configure_modern_table, make_table_item
from bird_gallery.gui.workers import WorkerTracker
from bird_gallery.models import EBirdHotspot, FavoriteLocation


class _EBirdSyncWorker(QThread):
    finished_ok = Signal(int, str)  # count, detail
    failed = Signal(str)

    def __init__(self, db_path_str: str, regions: str) -> None:
        super().__init__()
        self.db_path_str = db_path_str
        self.regions = regions

    def run(self) -> None:
        try:
            from bird_gallery.db import GalleryDatabase

            svc = EBirdLocationService(GalleryDatabase(self.db_path_str))
            total, details = svc.sync_regions(self.regions)
            self.finished_ok.emit(total, ", ".join(details))
        except Exception as exc:
            self.failed.emit(str(exc))


class _EBirdNearbyWorker(QThread):
    finished_ok = Signal(object)  # list[EBirdHotspot]
    failed = Signal(str)

    def __init__(self, db_path_str: str, lat: float, lng: float) -> None:
        super().__init__()
        self.db_path_str = db_path_str
        self.lat = lat
        self.lng = lng

    def run(self) -> None:
        try:
            from bird_gallery.db import GalleryDatabase

            svc = EBirdLocationService(GalleryDatabase(self.db_path_str))
            spots = svc.find_nearby_hotspots(self.lat, self.lng, dist_km=25.0, try_online=True, limit=40)
            self.finished_ok.emit(spots)
        except Exception as exc:
            self.failed.emit(str(exc))


class LocationManagerDialog(QDialog):
    """Three-part dialog: Favorite Birding Spots (with Province/City) + Interactive Map Adjuster + eBird Hotspots."""

    favorites_changed = Signal()
    locations_merged = Signal()
    # (name, ebird_loc_id, lat, lng, province, city)
    apply_location_requested = Signal(str, str, object, object, str, str)

    def __init__(
        self,
        parent: QWidget | None,
        ebird_service: EBirdLocationService,
        *,
        active_photo_gps: tuple[float, float] | None = None,
        has_selected_photos: bool = False,
    ) -> None:
        super().__init__(parent)
        self.svc = ebird_service
        self.active_photo_gps = active_photo_gps
        self.has_selected_photos = has_selected_photos
        self._tracker = WorkerTracker(self)
        self._syncing_fav_combos = False
        self._syncing_filter_combos = False

        self._favorites: list[FavoriteLocation] = []
        self._known_spots: list[dict[str, object]] = []
        self._hotspots: list[EBirdHotspot] = []
        self._editing_fav_id: int | None = None

        self.setWindowTitle("📍 常用观鸟点（省/地市） · 地图选点微调 · eBird 关联中心")
        self.resize(1240, 760)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._run_hotspot_search)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # ================= LEFT PANE: Favorite Locations + Interactive Map Adjuster =================
        left_box = QGroupBox("⭐ 我的观鸟点（常用 / 观鸟记录 / 照片 · 按住 Ctrl/Shift 多选后可右键合并）")
        left_layout = QVBoxLayout(left_box)
        left_layout.setSpacing(6)

        self.fav_table = QTableWidget(0, 3)
        self.fav_table.setHorizontalHeaderLabels(["观鸟点名称", "省 · 地市", "来源 / 照片数"])
        self._fav_sort = configure_modern_table(
            self.fav_table,
            column_types=("text", "text", "number"),
            initial_widths=(190, 120, 125),
            stretch_last=True,
        )
        self.fav_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.fav_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.fav_table.customContextMenuRequested.connect(self._on_fav_table_context_menu)
        self.fav_table.setMinimumHeight(145)
        self.fav_table.itemSelectionChanged.connect(self._on_fav_row_selected)
        left_layout.addWidget(self.fav_table, 2)

        # Embedded Interactive Map Adjuster for Favorite Location
        map_grp = QGroupBox("🗺 地图选点与坐标微调（点击地图或拖动红针即可调整下方经纬度并自动识别省市）")
        map_v = QVBoxLayout(map_grp)
        map_v.setContentsMargins(6, 6, 6, 6)
        map_v.setSpacing(4)

        map_bar = QHBoxLayout()
        self.combo_map_layer = QComboBox()
        for spec in MAP_LAYERS:
            self.combo_map_layer.addItem(spec.title, spec.layer_id)
        self.combo_map_layer.currentIndexChanged.connect(lambda idx: self.preview_map.set_layer_index(idx))
        map_bar.addWidget(self.combo_map_layer, 1)

        btn_big_map = QPushButton("🔍 弹出全屏大地图选点...")
        btn_big_map.clicked.connect(self._open_fullscreen_map_for_form)
        map_bar.addWidget(btn_big_map)
        map_v.addLayout(map_bar)

        init_lat = active_photo_gps[0] if active_photo_gps else 35.8617
        init_lng = active_photo_gps[1] if active_photo_gps else 104.1954
        init_z = 13 if active_photo_gps else 4
        self.preview_map = SlippyMapWidget(
            self,
            initial_lat=init_lat,
            initial_lng=init_lng,
            initial_zoom=init_z,
        )
        self.preview_map.setMinimumHeight(215)
        if active_photo_gps:
            self.preview_map.set_pin(active_photo_gps[0], active_photo_gps[1], pan_to=True, zoom=14)
        self.preview_map.pin_changed.connect(self._on_preview_map_pin_changed)
        self.preview_map.hotspot_clicked.connect(self._on_preview_map_hotspot_clicked)
        map_v.addWidget(self.preview_map, 1)
        left_layout.addWidget(map_grp, 3)

        # Edit/Create Form with Province + Prefecture/City
        edit_grp = QGroupBox("新增 / 编辑观鸟点")
        form = QFormLayout(edit_grp)
        form.setSpacing(5)

        self.edit_fav_name = QLineEdit()
        self.edit_fav_name.setPlaceholderText("必填，如：深圳湾公园北湾鹭港 / eBird 鸟点原名")
        form.addRow("观鸟点名称:", self.edit_fav_name)

        admin_row = QHBoxLayout()
        self.combo_fav_prov = QComboBox()
        self.combo_fav_city = QComboBox()
        self.combo_fav_city.setMinimumWidth(135)
        self._fav_region_linker = ChinaRegionComboLinker(
            self.combo_fav_prov,
            self.combo_fav_city,
            prov_placeholder="选/搜省(如 gd)",
            city_placeholder="选/搜市(如 sz)",
            on_changed=self._on_fav_region_selected,
        )

        self.edit_fav_ebird_id = QLineEdit()
        self.edit_fav_ebird_id.setPlaceholderText("可选 L码")
        self.edit_fav_ebird_id.setMinimumWidth(84)

        admin_row.addWidget(QLabel("省/区:"))
        admin_row.addWidget(self.combo_fav_prov, 1)
        admin_row.addWidget(QLabel("地市:"))
        admin_row.addWidget(self.combo_fav_city, 1)
        admin_row.addWidget(QLabel("eBird:"))
        admin_row.addWidget(self.edit_fav_ebird_id, 1)
        form.addRow("行政区划:", admin_row)

        coord_row = QHBoxLayout()
        self.edit_fav_lat = QLineEdit()
        self.edit_fav_lat.setPlaceholderText("纬度 (如 22.5212)")
        self.edit_fav_lng = QLineEdit()
        self.edit_fav_lng.setPlaceholderText("经度 (如 113.9921)")
        btn_pin_from_input = QPushButton("定位到地图")
        btn_pin_from_input.clicked.connect(self._locate_form_coords_on_map)
        coord_row.addWidget(QLabel("纬度:"))
        coord_row.addWidget(self.edit_fav_lat, 1)
        coord_row.addWidget(QLabel("经度:"))
        coord_row.addWidget(self.edit_fav_lng, 1)
        coord_row.addWidget(btn_pin_from_input)
        form.addRow("精确坐标:", coord_row)

        self.edit_fav_notes = QLineEdit()
        self.edit_fav_notes.setPlaceholderText("可选备注：常见目标鸟种、生境、最佳潮汐/机位等")
        form.addRow("地点备注:", self.edit_fav_notes)

        fav_btn_row = QHBoxLayout()
        fav_btn_row.setSpacing(6)
        self.btn_save_fav = QPushButton("✓ 保存常用鸟点")
        self.btn_save_fav.setObjectName("PrimaryButton")
        self.btn_save_fav.setToolTip("保存为常用观鸟点")
        self.btn_save_fav.clicked.connect(self._save_favorite)

        self.btn_new_fav = QPushButton("清空新建")
        self.btn_new_fav.clicked.connect(self._clear_fav_form)

        self.btn_del_fav = QPushButton("🗑 删除")
        self.btn_del_fav.clicked.connect(self._delete_selected_favorite)

        self.btn_merge_fav = QPushButton("🔀 合并所选")
        self.btn_merge_fav.setEnabled(False)
        self.btn_merge_fav.setToolTip("在上方表格按住 Ctrl/Shift 多选至少 2 个观鸟点后，可点击合并或右键合并")
        self.btn_merge_fav.clicked.connect(self._merge_selected_spots)

        self.btn_apply_fav = QPushButton("📌 应用到照片")
        self.btn_apply_fav.setToolTip("将当前选中的观鸟点应用到已选照片")
        self.btn_apply_fav.setEnabled(self.has_selected_photos)
        self.btn_apply_fav.clicked.connect(self._apply_selected_favorite_to_photos)

        for b in (self.btn_save_fav, self.btn_new_fav, self.btn_merge_fav, self.btn_del_fav, self.btn_apply_fav):
            fav_btn_row.addWidget(b)
        form.addRow(fav_btn_row)

        left_layout.addWidget(edit_grp)
        splitter.addWidget(left_box)

        # ================= RIGHT PANE: eBird Hotspots Search & Sync =================
        right_box = QGroupBox("🧭 eBird 官方鸟点搜索与本地同步（按省/地市筛选或拼音快搜）")
        right_layout = QVBoxLayout(right_box)
        right_layout.setSpacing(7)

        # 1. API Key & Region Sync Bar
        sync_grp = QGroupBox("eBird API 同步设置（同步一次即可永久离线秒搜）")
        sync_layout = QVBoxLayout(sync_grp)
        sync_layout.setSpacing(5)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("API Key:"))
        self.edit_api_key = QLineEdit(self.svc.get_api_key())
        self.edit_api_key.setPlaceholderText("粘贴你的免费 eBird API Token")
        self.edit_api_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        key_row.addWidget(self.edit_api_key, 1)

        btn_save_key = QPushButton("保存Key")
        btn_save_key.clicked.connect(self._save_api_key)
        btn_get_key = QPushButton("🔑 免费申请Key")
        btn_get_key.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ebird.org/api/keygen")))
        key_row.addWidget(btn_save_key)
        key_row.addWidget(btn_get_key)
        sync_layout.addLayout(key_row)

        region_row = QHBoxLayout()
        region_row.addWidget(QLabel("同步地区:"))
        self.combo_region = QComboBox()
        self.combo_region.setEditable(True)
        presets = [
            "CN,HK,TW,MO",
            "CN-11 (北京)",
            "CN-31 (上海)",
            "CN-44 (广东)",
            "CN-53 (云南)",
            "CN-51 (四川)",
            "CN-32 (江苏)",
            "CN-33 (浙江)",
            "CN-35 (福建)",
            "CN-36 (江西)",
        ]
        self.combo_region.addItems(presets)
        self.combo_region.setCurrentText(self.svc.get_sync_regions())
        region_row.addWidget(self.combo_region, 1)

        self.btn_sync = QPushButton("🔄 同步该地区 eBird 鸟点")
        self.btn_sync.setObjectName("PrimaryButton")
        self.btn_sync.clicked.connect(self._start_region_sync)
        region_row.addWidget(self.btn_sync)
        sync_layout.addLayout(region_row)

        self.lbl_cache_status = QLabel("")
        self.lbl_cache_status.setObjectName("AccentPrimaryLabel")
        sync_layout.addWidget(self.lbl_cache_status)
        right_layout.addWidget(sync_grp)

        # 2. Province + Prefecture/City Filter & Fast Hotspot Search Bar
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("筛选省/市:"))
        self.combo_filter_prov = QComboBox()
        self.combo_filter_prov.addItem("全部省份", "")
        for p in list_provinces():
            self.combo_filter_prov.addItem(p, p)
        self.combo_filter_prov.currentIndexChanged.connect(self._on_filter_prov_changed)
        filter_row.addWidget(self.combo_filter_prov)

        self.combo_filter_city = QComboBox()
        self.combo_filter_city.setMinimumWidth(135)
        self.combo_filter_city.addItem("全部地市", "")
        self.combo_filter_city.currentIndexChanged.connect(lambda _i: self._run_hotspot_search())
        filter_row.addWidget(self.combo_filter_city)

        self.btn_gps_nearby = QPushButton("📡 按当前照片GPS搜周边")
        self.btn_gps_nearby.setEnabled(self.active_photo_gps is not None)
        if self.active_photo_gps is not None:
            self.btn_gps_nearby.setToolTip(f"当前照片 GPS: {self.active_photo_gps[0]:.4f}, {self.active_photo_gps[1]:.4f}")
        self.btn_gps_nearby.clicked.connect(self._search_nearby_by_photo_gps)
        filter_row.addWidget(self.btn_gps_nearby, 1)
        right_layout.addLayout(filter_row)

        search_row = QHBoxLayout()
        self.edit_hotspot_search = QLineEdit()
        self.edit_hotspot_search.setPlaceholderText("搜鸟点中英文名 / 地市名 / 拼音首字母(如 ymy、szw) / L码 / 粘贴eBird链接...")
        self.edit_hotspot_search.setClearButtonEnabled(True)
        self.edit_hotspot_search.textChanged.connect(lambda _t: self._search_timer.start())
        search_row.addWidget(self.edit_hotspot_search, 1)
        right_layout.addLayout(search_row)

        # 3. Hotspot Results Table
        self.hotspot_table = QTableWidget(0, 4)
        self.hotspot_table.setHorizontalHeaderLabels(["eBird 鸟点名称", "省 · 地市", "鸟种数", "L码 / 距离"])
        self._hotspot_sort = configure_modern_table(
            self.hotspot_table,
            column_types=("text", "text", "number", "number"),
            initial_widths=(210, 115, 76, 120),
            stretch_last=True,
        )
        self.hotspot_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.hotspot_table.itemSelectionChanged.connect(self._on_hotspot_row_selected)
        right_layout.addWidget(self.hotspot_table, 1)

        # 4. Hotspot Action Buttons
        hs_btn_row = QHBoxLayout()
        hs_btn_row.setSpacing(6)
        self.btn_add_hs_to_fav = QPushButton("⭐ 设为常用点")
        self.btn_add_hs_to_fav.setObjectName("PrimaryButton")
        self.btn_add_hs_to_fav.setToolTip("将选中的 eBird 鸟点添加为常用观鸟点")
        self.btn_add_hs_to_fav.clicked.connect(self._add_selected_hotspot_as_favorite)

        self.btn_bind_hs = QPushButton("🔗 带入微调")
        self.btn_bind_hs.setToolTip("带入左侧表单以便编辑名称或微调地图坐标")
        self.btn_bind_hs.clicked.connect(self._bind_hotspot_to_left_form)

        self.btn_apply_hs = QPushButton("📌 应用到照片")
        self.btn_apply_hs.setToolTip("直接将选中的 eBird 鸟点应用到已选照片")
        self.btn_apply_hs.setEnabled(self.has_selected_photos)
        self.btn_apply_hs.clicked.connect(self._apply_selected_hotspot_to_photos)

        self.btn_open_web = QPushButton("🌐 eBird 网页")
        self.btn_open_web.setToolTip("在浏览器中打开该 eBird 鸟点页面")
        self.btn_open_web.clicked.connect(self._open_selected_hotspot_web)

        for b in (self.btn_add_hs_to_fav, self.btn_bind_hs, self.btn_apply_hs, self.btn_open_web):
            hs_btn_row.addWidget(b)
        right_layout.addLayout(hs_btn_row)

        splitter.addWidget(right_box)
        splitter.setSizes([630, 590])

        # Bottom Close Row
        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        btn_close = QPushButton("完成关闭")
        btn_close.clicked.connect(self.accept)
        bottom_row.addWidget(btn_close)
        root.addLayout(bottom_row)

        self._refresh_favorites_table()
        self._update_cache_status_label()
        self._run_hotspot_search()

    def closeEvent(self, event) -> None:
        self._tracker.shutdown(800)
        self.preview_map.shutdown()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._tracker.shutdown(800)
        self.preview_map.shutdown()
        super().done(result)

    # ---------------- Cascading Province/City Helpers ----------------

    def _set_fav_admin_combos(self, province: str, city: str) -> None:
        self._fav_region_linker.set_region(province, city, emit=False)

    def _on_fav_region_selected(
        self, prov: str, city: str, lat: float | None, lng: float | None
    ) -> None:
        if city and lat is not None and lng is not None:
            self.preview_map.set_view(lat, lng, 12)
        elif prov and not self.edit_fav_lat.text().strip() and lat is not None and lng is not None:
            self.preview_map.set_view(lat, lng, 8)

    def _on_preview_map_pin_changed(self, lat: float, lng: float) -> None:
        self.edit_fav_lat.setText(f"{lat:.6f}")
        self.edit_fav_lng.setText(f"{lng:.6f}")
        prov, city = infer_province_city(lat, lng)
        if prov or city:
            self._set_fav_admin_combos(prov, city)

    def _on_preview_map_hotspot_clicked(self, hs_obj: object) -> None:
        hs: EBirdHotspot = hs_obj  # type: ignore[assignment]
        self.edit_fav_ebird_id.setText(hs.loc_id)
        self.edit_fav_name.setText(hs.loc_name)

    def _locate_form_coords_on_map(self) -> None:
        try:
            lat = float(self.edit_fav_lat.text().strip())
            lng = float(self.edit_fav_lng.text().strip())
        except ValueError:
            QMessageBox.information(self, "提示", "请先输入有效的十进制纬度与经度。")
            return
        self.preview_map.set_pin(lat, lng, pan_to=True, zoom=14, emit_signal=True)

    def _open_fullscreen_map_for_form(self) -> None:
        lat: float | None = None
        lng: float | None = None
        try:
            if self.edit_fav_lat.text().strip() and self.edit_fav_lng.text().strip():
                lat = float(self.edit_fav_lat.text().strip())
                lng = float(self.edit_fav_lng.text().strip())
        except ValueError:
            pass

        dlg = MapPickerDialog(
            self,
            self.svc,
            initial_lat=lat,
            initial_lng=lng,
            initial_province=self.combo_fav_prov.currentText().strip(),
            initial_city=self.combo_fav_city.currentText().strip(),
            initial_spot_name=self.edit_fav_name.text().strip(),
            initial_ebird_id=self.edit_fav_ebird_id.text().strip(),
            photo_count=0,
        )
        dlg.chk_save_fav.setVisible(False)
        dlg.chk_save_fav.setChecked(False)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            res = dlg.picked_result()
            if res is not None:
                self.edit_fav_lat.setText(f"{res.lat:.6f}")
                self.edit_fav_lng.setText(f"{res.lng:.6f}")
                self._set_fav_admin_combos(res.province, res.city)
                if res.spot_name:
                    self.edit_fav_name.setText(res.spot_name)
                if res.ebird_loc_id:
                    self.edit_fav_ebird_id.setText(res.ebird_loc_id)
                self.preview_map.set_pin(res.lat, res.lng, pan_to=True, zoom=15, emit_signal=False)

    # ---------------- Favorites & Known Spots Logic ----------------

    def _refresh_favorites_table(self) -> None:
        self._favorites = self.svc.list_favorites()
        self._known_spots = self.svc.db.list_all_known_spots()
        self.fav_table.setRowCount(len(self._known_spots))
        icon_map = {
            "favorite": "⭐",
            "ebird": "🌐",
            "checklist": "📋",
            "photo": "📷",
        }
        src_label_map = {
            "favorite": "常用",
            "ebird": "eBird记录",
            "checklist": "观鸟记录",
            "photo": "照片地点",
        }
        for r_idx, sp in enumerate(self._known_spots):
            src = str(sp.get("source") or "favorite")
            name = str(sp.get("name") or "")
            photo_cnt = int(sp.get("photo_count") or 0)
            prov = str(sp.get("province") or "")
            city = str(sp.get("city") or "")
            admin_lbl = format_province_city(prov, city)
            ebird_id = str(sp.get("ebird_loc_id") or "")
            lat = sp.get("lat")
            lng = sp.get("lng")

            src_txt = src_label_map.get(src, src)
            if photo_cnt > 0:
                src_txt = f"{src_txt} ({photo_cnt}张)"
            self.fav_table.setItem(
                r_idx,
                0,
                make_table_item(f"{icon_map.get(src, '📍')} {name}", sort_type="text", user_data=sp),
            )
            self.fav_table.setItem(r_idx, 1, make_table_item(admin_lbl or "-", sort_type="text"))
            self.fav_table.setItem(
                r_idx,
                2,
                make_table_item(src_txt, sort_type="number", sort_value=photo_cnt),
            )
        self._fav_sort.reapply_if_sorted()
        self.preview_map.set_overlay_data(hotspots=self._hotspots, favorites=self._favorites)
        self.btn_merge_fav.setEnabled(False)

    def _spot_for_row(self, row: int) -> dict[str, object] | None:
        if row < 0 or row >= self.fav_table.rowCount():
            return None
        it = self.fav_table.item(row, 0)
        if it is not None:
            payload = it.data(Qt.ItemDataRole.UserRole)
            if isinstance(payload, dict):
                return payload
        if 0 <= row < len(self._known_spots):
            return self._known_spots[row]
        return None

    def _selected_spot_rows(self) -> list[int]:
        sel_model = self.fav_table.selectionModel()
        if sel_model is None:
            return []
        return sorted(
            {idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < self.fav_table.rowCount()}
        )

    def _on_fav_row_selected(self) -> None:
        rows = self._selected_spot_rows()
        self.btn_merge_fav.setEnabled(len(rows) >= 2)
        if len(rows) != 1:
            return
        sp = self._spot_for_row(rows[0])
        if sp is None:
            return
        fav_id = sp.get("fav_id")
        self._editing_fav_id = int(fav_id) if fav_id is not None else None
        self.edit_fav_name.setText(str(sp.get("name") or ""))
        self._set_fav_admin_combos(str(sp.get("province") or ""), str(sp.get("city") or ""))
        self.edit_fav_ebird_id.setText(str(sp.get("ebird_loc_id") or ""))
        lat = sp.get("lat")
        lng = sp.get("lng")
        self.edit_fav_lat.setText(f"{float(lat):.6f}" if lat is not None else "")
        self.edit_fav_lng.setText(f"{float(lng):.6f}" if lng is not None else "")
        self.edit_fav_notes.setText(str(sp.get("notes") or ""))
        self.btn_save_fav.setText("✓ 更新常用观鸟点" if self._editing_fav_id is not None else "✓ 存为常用观鸟点")
        if lat is not None and lng is not None:
            self.preview_map.set_pin(float(lat), float(lng), pan_to=True, zoom=14, emit_signal=False)

    def _on_fav_table_context_menu(self, pos: QPoint) -> None:
        rows = self._selected_spot_rows()
        menu = QMenu(self)
        if len(rows) >= 2:
            act_merge = menu.addAction(f"🔀 合并选中的 {len(rows)} 个观鸟点...")
            act_merge.triggered.connect(self._merge_selected_spots)
        else:
            act_hint = menu.addAction("🔀 合并观鸟点（请按住 Ctrl/Shift 多选至少 2 项）")
            act_hint.setEnabled(False)

        if len(rows) == 1:
            sp = self._spot_for_row(rows[0])
            if sp is not None and sp.get("fav_id") is not None:
                menu.addSeparator()
                act_del = menu.addAction("🗑 删除该常用观鸟点")
                act_del.triggered.connect(self._delete_selected_favorite)

        menu.exec(self.fav_table.viewport().mapToGlobal(pos))

    def _merge_selected_spots(self) -> None:
        rows = self._selected_spot_rows()
        if len(rows) < 2:
            QMessageBox.information(self, "提示", "请先在左侧观鸟点列表中按住 Ctrl 或 Shift 多选至少 2 个观鸟点。")
            return

        selected_spots = [sp for r in rows if (sp := self._spot_for_row(r)) is not None]
        dlg = QDialog(self)
        dlg.setWindowTitle("🔀 合并观鸟点")
        dlg.resize(460, 290)
        v = QVBoxLayout(dlg)
        v.setSpacing(10)

        lbl_intro = QLabel(
            f"即将合并以下 <b>{len(selected_spots)}</b> 个观鸟点，并同步修改所有已关联照片与观鸟记录："
        )
        lbl_intro.setWordWrap(True)
        v.addWidget(lbl_intro)

        lines: list[str] = []
        for sp in selected_spots:
            p_cnt = int(sp.get("photo_count") or 0)
            c_cnt = int(sp.get("checklist_count") or 0)
            extra = []
            if p_cnt:
                extra.append(f"{p_cnt}张照片")
            if c_cnt:
                extra.append(f"{c_cnt}条记录")
            suffix = f"（{' / '.join(extra)}）" if extra else ""
            lines.append(f"• {sp['name']}{suffix}")
        lbl_list = QLabel("\n".join(lines))
        lbl_list.setWordWrap(True)
        v.addWidget(lbl_list)

        form = QFormLayout()
        combo_target = QComboBox()
        combo_target.setEditable(True)
        # Prefer first favorite as default target, else highest photo count
        default_idx = 0
        for idx, sp in enumerate(selected_spots):
            combo_target.addItem(str(sp["name"]), idx)
            if sp.get("source") == "favorite" and default_idx == 0 and selected_spots[0].get("source") != "favorite":
                default_idx = idx
        combo_target.setCurrentIndex(default_idx)
        form.addRow("保留的目标名称:", combo_target)
        v.addLayout(form)

        lbl_note = QLabel("提示：合并后会自动保留目标点的省市、eBird 编号与经纬度，并用其余被合并点补齐缺失信息。")
        lbl_note.setObjectName("SubtleHint")
        lbl_note.setWordWrap(True)
        v.addWidget(lbl_note)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(dlg.reject)
        btn_ok = QPushButton("✓ 确认合并")
        btn_ok.setObjectName("PrimaryButton")
        btn_ok.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        v.addLayout(btn_row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        target_name = combo_target.currentText().strip()
        if not target_name:
            QMessageBox.warning(self, "提示", "合并后的目标观鸟点名称不能为空。")
            return

        # Order spots with the chosen target first so its metadata takes precedence
        primary_spot = next((sp for sp in selected_spots if str(sp["name"]) == target_name), selected_spots[0])
        ordered = [primary_spot, *[sp for sp in selected_spots if sp is not primary_spot]]

        def _first_str(key: str) -> str:
            for sp in ordered:
                val = str(sp.get(key) or "").strip()
                if val:
                    return val
            return ""

        def _first_coords() -> tuple[float | None, float | None]:
            for sp in ordered:
                if sp.get("lat") is not None and sp.get("lng") is not None:
                    return float(sp["lat"]), float(sp["lng"])
            return None, None

        t_lat, t_lng = _first_coords()
        source_names = [str(sp["name"]) for sp in selected_spots]
        source_fav_ids = [int(sp["fav_id"]) for sp in selected_spots if sp.get("fav_id") is not None]
        keep_fav_id = int(primary_spot["fav_id"]) if primary_spot.get("fav_id") is not None else (
            source_fav_ids[0] if source_fav_ids else None
        )

        upd_photos, upd_checklists, _removed_favs = self.svc.db.merge_birding_spots(
            source_names,
            target_name,
            target_province=_first_str("province"),
            target_city=_first_str("city"),
            target_ebird_loc_id=_first_str("ebird_loc_id") or None,
            target_ebird_loc_name=_first_str("ebird_loc_name"),
            target_lat=t_lat,
            target_lng=t_lng,
            target_notes=_first_str("notes"),
            source_fav_ids=source_fav_ids,
            keep_fav_id=keep_fav_id,
        )

        self._clear_fav_form()
        self._refresh_favorites_table()
        self.favorites_changed.emit()
        self.locations_merged.emit()
        QMessageBox.information(
            self,
            "合并完成",
            f"已将 {len(selected_spots)} 个观鸟点合并为「{target_name}」。\n"
            f"同步更新了 {upd_photos} 张照片、{upd_checklists} 条观鸟记录。",
        )

    def _clear_fav_form(self) -> None:
        self._editing_fav_id = None
        self.fav_table.clearSelection()
        self.edit_fav_name.clear()
        self._set_fav_admin_combos("", "")
        self.edit_fav_ebird_id.clear()
        self.edit_fav_lat.clear()
        self.edit_fav_lng.clear()
        self.edit_fav_notes.clear()
        self.btn_save_fav.setText("✓ 保存常用观鸟点")

    def _save_favorite(self) -> None:
        name = self.edit_fav_name.text().strip()
        if not name:
            QMessageBox.warning(self, "提示", "请输入常用观鸟点名称。")
            return

        def _parse_float(txt: str) -> float | None:
            t = txt.strip()
            if not t:
                return None
            return float(t)

        try:
            lat = _parse_float(self.edit_fav_lat.text())
            lng = _parse_float(self.edit_fav_lng.text())
        except ValueError:
            QMessageBox.warning(self, "坐标格式有误", "纬度和经度请输入十进制数字（例如 39.992 和 116.391），或留空。")
            return

        prov = normalize_province_name(self.combo_fav_prov.currentText().strip())
        city = self.combo_fav_city.currentText().strip()
        raw_lid = self.edit_fav_ebird_id.text().strip()
        lid = extract_ebird_loc_id(raw_lid) or (raw_lid if raw_lid else None)

        import sqlite3

        try:
            self.svc.db.upsert_favorite_location(
                name,
                fav_id=self._editing_fav_id,
                province=prov,
                city=city,
                region=format_province_city(prov, city),
                ebird_loc_id=lid,
                ebird_loc_name=name if lid else "",
                lat=lat,
                lng=lng,
                notes=self.edit_fav_notes.text(),
            )
        except sqlite3.IntegrityError:
            QMessageBox.warning(
                self,
                "观鸟点名称已存在",
                f"常用列表中已存在名为「{name}」的观鸟点，请更换名称，或选中两个条目右键合并。",
            )
            return
        self._clear_fav_form()
        self._refresh_favorites_table()
        self.favorites_changed.emit()

    def _delete_selected_favorite(self) -> None:
        rows = self._selected_spot_rows()
        if not rows:
            return
        sp = self._spot_for_row(rows[0])
        if sp is None:
            return
        fav_id = sp.get("fav_id")
        if fav_id is None:
            QMessageBox.information(self, "提示", "该条目来自照片或观鸟记录，尚未保存为常用观鸟点；如需清理重复名称，可多选后右键合并。")
            return
        ans = QMessageBox.question(self, "删除常用观鸟点", f"确定从常用列表中移除「{sp['name']}」吗？（不影响已归档的照片）")
        if ans == QMessageBox.StandardButton.Yes:
            self.svc.db.delete_favorite_location(int(fav_id))
            self._clear_fav_form()
            self._refresh_favorites_table()
            self.favorites_changed.emit()

    def _apply_selected_favorite_to_photos(self) -> None:
        rows = self._selected_spot_rows()
        if not rows:
            QMessageBox.information(self, "提示", "请先在左侧表格点选一个观鸟点。")
            return
        sp = self._spot_for_row(rows[0])
        if sp is None:
            return
        self.apply_location_requested.emit(
            str(sp.get("name") or ""),
            str(sp.get("ebird_loc_id") or ""),
            sp.get("lat"),
            sp.get("lng"),
            str(sp.get("province") or ""),
            str(sp.get("city") or ""),
        )
        self.accept()

    # ---------------- eBird Hotspots Sync & Search ----------------

    def _save_api_key(self) -> None:
        self.svc.set_api_key(self.edit_api_key.text())
        self._update_cache_status_label("✓ 已保存 eBird API Key")

    def _update_cache_status_label(self, prefix: str = "") -> None:
        cnt = self.svc.db.count_ebird_hotspots()
        msg = f"本地已缓存 {cnt} 个 eBird 官方鸟点"
        if cnt == 0:
            msg += "（填入上方免费 API Key 后点击“同步”即可下载全国鸟点离线秒搜）"
        if prefix:
            msg = f"{prefix} · {msg}"
        self.lbl_cache_status.setText(msg)

    def _start_region_sync(self) -> None:
        self.svc.set_api_key(self.edit_api_key.text())
        raw_reg = self.combo_region.currentText().strip()
        if "(" in raw_reg:
            raw_reg = raw_reg.split("(", 1)[0].strip()

        self.btn_sync.setEnabled(False)
        self.lbl_cache_status.setText(f"正在从 eBird 官方服务器同步地区 [{raw_reg}] 鸟点数据，请稍候...")

        worker = _EBirdSyncWorker(str(self.svc.db.db_path), raw_reg)
        worker.finished_ok.connect(self._on_sync_done)
        worker.failed.connect(self._on_sync_failed)
        self._tracker.start(worker)

    def _on_sync_done(self, total: int, detail: str) -> None:
        self.btn_sync.setEnabled(True)
        self._update_cache_status_label(f"✓ 同步成功（共更新 {total} 个鸟点: {detail}）")
        self._run_hotspot_search()

    def _on_sync_failed(self, err: str) -> None:
        self.btn_sync.setEnabled(True)
        self._update_cache_status_label("")
        QMessageBox.warning(self, "eBird 同步提示", err)

    def _on_filter_prov_changed(self, _idx: int) -> None:
        if self._syncing_filter_combos:
            return
        prov = str(self.combo_filter_prov.currentData() or "")
        self._syncing_filter_combos = True
        try:
            self.combo_filter_city.clear()
            self.combo_filter_city.addItem("全部地市", "")
            for ce in list_cities(prov):
                self.combo_filter_city.addItem(ce.city, ce.city)
        finally:
            self._syncing_filter_combos = False
        self._run_hotspot_search()

    def _run_hotspot_search(self) -> None:
        kw = self.edit_hotspot_search.text().strip()
        prov_filter = str(self.combo_filter_prov.currentData() or "")
        city_filter = str(self.combo_filter_city.currentData() or "")
        ebird_reg_code = PROVINCE_TO_EBIRD_CODE.get(prov_filter, "")

        try:
            spots = self.svc.search_cached_hotspots(
                kw, region_filter=ebird_reg_code, limit=200, allow_network=False
            )
            if city_filter:
                spots = [s for s in spots if s.city_name == city_filter or city_filter.rstrip("市区县州盟") in (s.city_name or "")]
            spots = spots[:80]
        except Exception:
            spots = []
        self._populate_hotspot_table(spots)

    def _search_nearby_by_photo_gps(self) -> None:
        if self.active_photo_gps is None:
            return
        self.svc.set_api_key(self.edit_api_key.text())
        lat, lng = self.active_photo_gps
        self.btn_gps_nearby.setEnabled(False)
        self.lbl_cache_status.setText(f"正在搜索坐标 ({lat:.4f}, {lng:.4f}) 周边 25km 内的 eBird 鸟点...")

        worker = _EBirdNearbyWorker(str(self.svc.db.db_path), lat, lng)
        worker.finished_ok.connect(self._on_nearby_done)
        worker.failed.connect(self._on_nearby_failed)
        self._tracker.start(worker)

    def _on_nearby_done(self, spots_obj: object) -> None:
        self.btn_gps_nearby.setEnabled(True)
        spots: list[EBirdHotspot] = spots_obj  # type: ignore[assignment]
        self._update_cache_status_label(f"✓ 找到照片周边 {len(spots)} 个 eBird 鸟点")
        self._populate_hotspot_table(spots)

    def _on_nearby_failed(self, err: str) -> None:
        self.btn_gps_nearby.setEnabled(True)
        QMessageBox.warning(self, "GPS 周边搜索失败", err)

    def _populate_hotspot_table(self, spots: list[EBirdHotspot]) -> None:
        self._hotspots = spots
        self.hotspot_table.setRowCount(len(spots))
        for idx, h in enumerate(spots):
            self.hotspot_table.setItem(idx, 0, make_table_item(h.loc_name, sort_type="text", user_data=h))
            prov_lbl = format_region_label(h.country_code, h.subnational1_code)
            admin_lbl = f"{prov_lbl}·{h.city_name}" if (prov_lbl and h.city_name) else (h.city_name or prov_lbl)
            self.hotspot_table.setItem(idx, 1, make_table_item(admin_lbl, sort_type="text"))
            sp_txt = f"{h.num_species} 种" if h.num_species else "-"
            self.hotspot_table.setItem(
                idx,
                2,
                make_table_item(
                    sp_txt,
                    sort_type="number",
                    sort_value=h.num_species if h.num_species else None,
                    align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                ),
            )
            dist_txt = f"{h.distance_km:.1f}km · {h.loc_id}" if h.distance_km is not None else h.loc_id
            self.hotspot_table.setItem(
                idx,
                3,
                make_table_item(
                    dist_txt,
                    sort_type="number" if h.distance_km is not None else "text",
                    sort_value=h.distance_km,
                ),
            )
        self._hotspot_sort.reapply_if_sorted()
        self.preview_map.set_overlay_data(hotspots=spots, favorites=self._favorites)

    def _selected_hotspot(self) -> EBirdHotspot | None:
        row = self.hotspot_table.currentRow()
        if 0 <= row < self.hotspot_table.rowCount():
            it = self.hotspot_table.item(row, 0)
            if it is not None:
                payload = it.data(Qt.ItemDataRole.UserRole)
                if isinstance(payload, EBirdHotspot):
                    return payload
        if 0 <= row < len(self._hotspots):
            return self._hotspots[row]
        return None

    def _on_hotspot_row_selected(self) -> None:
        h = self._selected_hotspot()
        if h is not None and h.lat is not None and h.lng is not None:
            self.preview_map.set_view(h.lat, h.lng, 14)

    def _add_selected_hotspot_as_favorite(self) -> None:
        h = self._selected_hotspot()
        if h is None:
            QMessageBox.information(self, "提示", "请先在右侧列表点选一个 eBird 鸟点。")
            return
        fav = self.svc.save_favorite_from_hotspot(h)
        self._refresh_favorites_table()
        self.favorites_changed.emit()
        self._update_cache_status_label(f"✓ 已将「{fav.name}」（{fav.admin_label}）加入常用观鸟点并关联 {h.loc_id}")

    def _bind_hotspot_to_left_form(self) -> None:
        h = self._selected_hotspot()
        if h is None:
            QMessageBox.information(self, "提示", "请先在右侧列表点选一个 eBird 鸟点。")
            return
        self.edit_fav_name.setText(h.loc_name)
        prov, city = infer_province_city(
            h.lat,
            h.lng,
            subnational1_code=h.subnational1_code or h.country_code,
            text_hint=h.loc_name,
        )
        self._set_fav_admin_combos(prov, h.city_name or city)
        self.edit_fav_ebird_id.setText(h.loc_id)
        if h.lat is not None:
            self.edit_fav_lat.setText(f"{h.lat:.6f}")
        if h.lng is not None:
            self.edit_fav_lng.setText(f"{h.lng:.6f}")
        if h.lat is not None and h.lng is not None:
            self.preview_map.set_pin(h.lat, h.lng, pan_to=True, zoom=14, emit_signal=False)

    def _apply_selected_hotspot_to_photos(self) -> None:
        h = self._selected_hotspot()
        if h is None:
            QMessageBox.information(self, "提示", "请先在右侧列表点选一个 eBird 鸟点。")
            return
        prov, city = infer_province_city(
            h.lat,
            h.lng,
            subnational1_code=h.subnational1_code or h.country_code,
            text_hint=h.loc_name,
        )
        self.apply_location_requested.emit(
            h.loc_name,
            h.loc_id,
            h.lat,
            h.lng,
            prov,
            h.city_name or city,
        )
        self.accept()

    def _open_selected_hotspot_web(self) -> None:
        h = self._selected_hotspot()
        if h is not None:
            QDesktopServices.openUrl(QUrl(h.ebird_url))
