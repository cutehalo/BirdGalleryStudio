"""Interactive Song-aesthetic Naturalist Watermark Studio dialog with live preview and batch export."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.navigator_panel import FastFolderPickerDialog
from bird_gallery.gui.theme import apply_window_theme_chrome
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper
from bird_gallery.watermark import (
    TEMPLATE_ORDER,
    WATERMARK_TEMPLATES,
    WatermarkOptions,
    _load_source_qimage,
    batch_export_watermarked_photos,
    export_watermarked_photo,
    format_photo_date_location_line,
    format_photo_exif_line,
    render_watermarked_qimage,
    resolve_photo_species_texts,
)

WATERMARK_PREFS_KEY = "watermark_studio_prefs_v1"


class _BatchWatermarkWorker(QThread):
    """Background batch exporter for Song-aesthetic watermarked photo cards."""

    progress_changed = Signal(int, int, str)
    finished_export = Signal(list, list)  # exported_paths, errors

    def __init__(
        self,
        photos: list[PhotoRecord],
        output_dir: Path,
        options: WatermarkOptions,
        taxonomy: TaxonomyMapper,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.photos = list(photos)
        self.output_dir = output_dir
        self.options = options
        self.taxonomy = taxonomy
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            exported, errors = batch_export_watermarked_photos(
                self.photos,
                self.output_dir,
                self.options,
                taxonomy=self.taxonomy,
                on_progress=lambda cur, tot, msg: self.progress_changed.emit(cur, tot, msg),
                should_cancel=lambda: self._cancelled,
            )
            self.finished_export.emit([str(p) for p in exported], errors)
        except Exception as exc:
            self.finished_export.emit([], [(str(self.output_dir), str(exc))])


class WatermarkStudioDialog(QDialog):
    """Live preview & export studio for Song-aesthetic naturalist bird photo frames."""

    def __init__(
        self,
        parent: QWidget | None,
        photos: list[PhotoRecord],
        db: GalleryDatabase,
        taxonomy: TaxonomyMapper,
    ) -> None:
        super().__init__(parent)
        self.photos = list(photos)
        self.db = db
        self.taxonomy = taxonomy
        self._current_index = 0
        self._preview_src_cache: dict[str, QImage] = {}
        self._last_rendered_qimg: QImage | None = None
        self._batch_worker: _BatchWatermarkWorker | None = None
        self._loading_photo_fields = False

        self.setWindowTitle("宋韵博物志水印出图")
        self.resize(1040, 700)
        self.setMinimumSize(860, 580)
        apply_window_theme_chrome(self)

        self._preview_debounce = QTimer(self)
        self._preview_debounce.setSingleShot(True)
        self._preview_debounce.setInterval(45)
        self._preview_debounce.timeout.connect(self._render_live_preview)

        self._build_ui()
        self._restore_preferences()
        self._load_current_photo_into_controls()
        self._render_live_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        # ---- Left Column: Live Framed Preview Stage ----
        left_col = QVBoxLayout()
        left_col.setSpacing(8)

        stage_frame = QFrame()
        stage_frame.setObjectName("InspectorCard")
        stage_v = QVBoxLayout(stage_frame)
        stage_v.setContentsMargins(14, 14, 14, 14)

        self.lbl_preview = QLabel("正在生成预览...")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumSize(460, 420)
        stage_v.addWidget(self.lbl_preview, 1)
        left_col.addWidget(stage_frame, 1)

        # Bottom pager bar
        pager = QHBoxLayout()
        pager.setSpacing(8)
        self.btn_prev_photo = QPushButton("◀ 上一张")
        self.btn_prev_photo.setObjectName("SubtleActionBtn")
        self.btn_prev_photo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev_photo.clicked.connect(lambda: self._step_photo(-1))
        pager.addWidget(self.btn_prev_photo)

        self.lbl_photo_counter = QLabel("")
        self.lbl_photo_counter.setObjectName("SecondaryBodyLabel")
        self.lbl_photo_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pager.addWidget(self.lbl_photo_counter, 1)

        self.btn_next_photo = QPushButton("下一张 ▶")
        self.btn_next_photo.setObjectName("SubtleActionBtn")
        self.btn_next_photo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next_photo.clicked.connect(lambda: self._step_photo(1))
        pager.addWidget(self.btn_next_photo)

        multi = len(self.photos) > 1
        self.btn_prev_photo.setVisible(multi)
        self.btn_next_photo.setVisible(multi)
        left_col.addLayout(pager)
        root.addLayout(left_col, 3)

        # ---- Right Column: Controls & Export ----
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setFixedWidth(360)

        right_panel = QWidget()
        right_v = QVBoxLayout(right_panel)
        right_v.setContentsMargins(2, 0, 6, 0)
        right_v.setSpacing(10)

        # Card 1: Template selector (4 Song/Gallery styles)
        card_tpl = QFrame()
        card_tpl.setObjectName("InspectorCard")
        tpl_v = QVBoxLayout(card_tpl)
        tpl_v.setContentsMargins(12, 10, 12, 10)
        tpl_v.setSpacing(8)

        lbl_tpl = QLabel("画框风格模板")
        lbl_tpl.setObjectName("CardTitle")
        tpl_v.addWidget(lbl_tpl)

        tpl_grid = QGridLayout()
        tpl_grid.setSpacing(6)
        self.template_group = QButtonGroup(self)
        self.template_group.setExclusive(True)
        self._template_buttons: dict[str, QPushButton] = {}

        for idx, key in enumerate(TEMPLATE_ORDER):
            tpl = WATERMARK_TEMPLATES[key]
            btn = QPushButton(tpl.label)
            btn.setObjectName("SegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(30)
            self.template_group.addButton(btn, idx)
            self._template_buttons[key] = btn
            tpl_grid.addWidget(btn, idx // 2, idx % 2)
        self._template_buttons["xuanzhi"].setChecked(True)
        self.template_group.idClicked.connect(self._on_template_changed)
        tpl_v.addLayout(tpl_grid)

        self.lbl_tpl_desc = QLabel(WATERMARK_TEMPLATES["xuanzhi"].description)
        self.lbl_tpl_desc.setObjectName("MutedHintLabel")
        self.lbl_tpl_desc.setWordWrap(True)
        tpl_v.addWidget(self.lbl_tpl_desc)
        right_v.addWidget(card_tpl)

        # Card 2: Text & Seal customization
        card_txt = QFrame()
        card_txt.setObjectName("InspectorCard")
        txt_v = QVBoxLayout(card_txt)
        txt_v.setContentsMargins(12, 10, 12, 10)
        txt_v.setSpacing(7)

        lbl_txt = QLabel("博物志标注与朱砂印章")
        lbl_txt.setObjectName("CardTitle")
        txt_v.addWidget(lbl_txt)

        self.chk_species = QCheckBox("显示鸟种中文名")
        self.chk_species.setChecked(True)
        self.chk_species.toggled.connect(self._schedule_preview)
        self.edit_title = QLineEdit()
        self.edit_title.setPlaceholderText("自动填入鸟种中文名（可微调）")
        self.edit_title.textChanged.connect(self._schedule_preview)
        txt_v.addWidget(self.chk_species)
        txt_v.addWidget(self.edit_title)

        self.chk_sci = QCheckBox("显示拉丁学名（斜体）")
        self.chk_sci.setChecked(True)
        self.chk_sci.toggled.connect(self._schedule_preview)
        self.edit_sci = QLineEdit()
        self.edit_sci.setPlaceholderText("自动从名录补全拉丁学名")
        self.edit_sci.textChanged.connect(self._schedule_preview)
        txt_v.addWidget(self.chk_sci)
        txt_v.addWidget(self.edit_sci)

        self.chk_exif = QCheckBox("显示拍摄参数（机身 / 焦距 / 光圈 / 快门 / ISO）")
        self.chk_exif.setChecked(True)
        self.chk_exif.toggled.connect(self._schedule_preview)
        self.edit_exif = QLineEdit()
        self.edit_exif.setPlaceholderText("自动读取 EXIF 参数")
        self.edit_exif.textChanged.connect(self._schedule_preview)
        txt_v.addWidget(self.chk_exif)
        txt_v.addWidget(self.edit_exif)

        self.chk_date_loc = QCheckBox("显示拍摄日期与观鸟点")
        self.chk_date_loc.setChecked(True)
        self.chk_date_loc.toggled.connect(self._schedule_preview)
        self.edit_date_loc = QLineEdit()
        self.edit_date_loc.setPlaceholderText("自动填入日期与观鸟点")
        self.edit_date_loc.textChanged.connect(self._schedule_preview)
        txt_v.addWidget(self.chk_date_loc)
        txt_v.addWidget(self.edit_date_loc)

        seal_row = QHBoxLayout()
        seal_row.setSpacing(6)
        self.chk_seal = QCheckBox("朱砂印章")
        self.chk_seal.setChecked(True)
        self.chk_seal.toggled.connect(self._schedule_preview)
        seal_row.addWidget(self.chk_seal)
        self.edit_seal = QLineEdit("鸟羽集")
        self.edit_seal.setMaxLength(4)
        self.edit_seal.setPlaceholderText("1~4字印文")
        self.edit_seal.textChanged.connect(self._schedule_preview)
        seal_row.addWidget(self.edit_seal, 1)
        txt_v.addLayout(seal_row)

        credit_row = QHBoxLayout()
        credit_row.setSpacing(6)
        lbl_credit = QLabel("摄影署名")
        lbl_credit.setObjectName("SecondaryBodyLabel")
        credit_row.addWidget(lbl_credit)
        self.edit_photographer = QLineEdit()
        self.edit_photographer.setPlaceholderText("可选：追加 © 署名")
        self.edit_photographer.textChanged.connect(self._schedule_preview)
        credit_row.addWidget(self.edit_photographer, 1)
        txt_v.addLayout(credit_row)

        right_v.addWidget(card_txt)

        # Card 3: Margin & Export Spec
        card_spec = QFrame()
        card_spec.setObjectName("InspectorCard")
        spec_v = QVBoxLayout(card_spec)
        spec_v.setContentsMargins(12, 10, 12, 10)
        spec_v.setSpacing(8)

        lbl_spec = QLabel("留白与输出规格")
        lbl_spec.setObjectName("CardTitle")
        spec_v.addWidget(lbl_spec)

        margin_row = QHBoxLayout()
        lbl_m = QLabel("画框留白")
        lbl_m.setObjectName("SecondaryBodyLabel")
        margin_row.addWidget(lbl_m)
        self.slider_margin = QSlider(Qt.Orientation.Horizontal)
        self.slider_margin.setRange(70, 135)
        self.slider_margin.setValue(100)
        self.slider_margin.valueChanged.connect(self._on_margin_changed)
        margin_row.addWidget(self.slider_margin, 1)
        self.lbl_margin_val = QLabel("100%")
        self.lbl_margin_val.setObjectName("MutedHintLabel")
        self.lbl_margin_val.setFixedWidth(38)
        margin_row.addWidget(self.lbl_margin_val)
        spec_v.addLayout(margin_row)

        size_row = QHBoxLayout()
        lbl_sz = QLabel("导出尺寸")
        lbl_sz.setObjectName("SecondaryBodyLabel")
        size_row.addWidget(lbl_sz)
        self.combo_size = QComboBox()
        self.combo_size.addItem("高清分享（长边 2400px）", 2400)
        self.combo_size.addItem("高像素归档（长边 4096px）", 4096)
        self.combo_size.addItem("轻量社交（长边 1600px）", 1600)
        size_row.addWidget(self.combo_size, 1)
        spec_v.addLayout(size_row)

        fmt_row = QHBoxLayout()
        lbl_fmt = QLabel("保存格式")
        lbl_fmt.setObjectName("SecondaryBodyLabel")
        fmt_row.addWidget(lbl_fmt)
        self.combo_format = QComboBox()
        self.combo_format.addItem("JPEG 高画质 (95%)", "jpg")
        self.combo_format.addItem("PNG 无损画质", "png")
        fmt_row.addWidget(self.combo_format, 1)
        spec_v.addLayout(fmt_row)

        right_v.addWidget(card_spec)

        # Progress bar (batch export)
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        right_v.addWidget(self.progress_bar)

        self.lbl_export_status = QLabel("")
        self.lbl_export_status.setObjectName("MutedHintLabel")
        self.lbl_export_status.setWordWrap(True)
        self.lbl_export_status.setVisible(False)
        right_v.addWidget(self.lbl_export_status)

        right_v.addStretch(1)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_export_one = QPushButton("导出当前照片...")
        self.btn_export_one.setObjectName("PrimaryButton" if not multi else "SubtleActionBtn")
        self.btn_export_one.setMinimumHeight(34)
        self.btn_export_one.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_one.clicked.connect(self._export_current_photo)
        btn_row.addWidget(self.btn_export_one, 1)

        self.btn_export_all = QPushButton(f"批量导出全部 ({len(self.photos)} 张)")
        self.btn_export_all.setObjectName("PrimaryButton")
        self.btn_export_all.setMinimumHeight(34)
        self.btn_export_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_all.setVisible(multi)
        self.btn_export_all.clicked.connect(self._export_all_photos)
        btn_row.addWidget(self.btn_export_all, 1)

        right_v.addLayout(btn_row)

        btn_close = QPushButton("关闭")
        btn_close.setObjectName("SubtleActionBtn")
        btn_close.clicked.connect(self.reject)
        right_v.addWidget(btn_close)

        right_scroll.setWidget(right_panel)
        root.addWidget(right_scroll, 0)

    def _selected_template_key(self) -> str:
        checked_id = self.template_group.checkedId()
        if 0 <= checked_id < len(TEMPLATE_ORDER):
            return TEMPLATE_ORDER[checked_id]
        return "xuanzhi"

    def current_options(self) -> WatermarkOptions:
        """Build a `WatermarkOptions` snapshot from the dialog controls."""
        return WatermarkOptions(
            template_key=self._selected_template_key(),
            show_species_cn=self.chk_species.isChecked(),
            show_scientific_name=self.chk_sci.isChecked(),
            show_exif=self.chk_exif.isChecked(),
            show_date_location=self.chk_date_loc.isChecked(),
            show_seal=self.chk_seal.isChecked(),
            seal_text=self.edit_seal.text().strip(),
            photographer=self.edit_photographer.text().strip(),
            margin_scale=self.slider_margin.value() / 100.0,
            max_output_edge=int(self.combo_size.currentData() or 2400),
            output_format=str(self.combo_format.currentData() or "jpg"),
            override_title=self.edit_title.text().strip(),
            override_scientific=self.edit_sci.text().strip(),
            override_exif=self.edit_exif.text().strip(),
            override_date_location=self.edit_date_loc.text().strip(),
        )

    def _restore_preferences(self) -> None:
        raw = self.db.get_setting(WATERMARK_PREFS_KEY, "")
        if not raw:
            return
        try:
            prefs = json.loads(raw)
            if not isinstance(prefs, dict):
                return
            tpl_key = str(prefs.get("template_key") or "xuanzhi")
            if tpl_key in self._template_buttons:
                self._template_buttons[tpl_key].setChecked(True)
                self.lbl_tpl_desc.setText(WATERMARK_TEMPLATES[tpl_key].description)
            self.chk_species.setChecked(bool(prefs.get("show_species_cn", True)))
            self.chk_sci.setChecked(bool(prefs.get("show_scientific_name", True)))
            self.chk_exif.setChecked(bool(prefs.get("show_exif", True)))
            self.chk_date_loc.setChecked(bool(prefs.get("show_date_location", True)))
            self.chk_seal.setChecked(bool(prefs.get("show_seal", True)))
            if "seal_text" in prefs:
                self.edit_seal.setText(str(prefs["seal_text"])[:4])
            if "photographer" in prefs:
                self.edit_photographer.setText(str(prefs["photographer"]))
            margin_pct = int(prefs.get("margin_pct", 100))
            self.slider_margin.setValue(min(135, max(70, margin_pct)))
            self.lbl_margin_val.setText(f"{self.slider_margin.value()}%")
            idx_sz = self.combo_size.findData(int(prefs.get("max_output_edge", 2400)))
            if idx_sz >= 0:
                self.combo_size.setCurrentIndex(idx_sz)
            idx_fmt = self.combo_format.findData(str(prefs.get("output_format", "jpg")))
            if idx_fmt >= 0:
                self.combo_format.setCurrentIndex(idx_fmt)
        except Exception:
            pass

    def _save_preferences(self) -> None:
        prefs = {
            "template_key": self._selected_template_key(),
            "show_species_cn": self.chk_species.isChecked(),
            "show_scientific_name": self.chk_sci.isChecked(),
            "show_exif": self.chk_exif.isChecked(),
            "show_date_location": self.chk_date_loc.isChecked(),
            "show_seal": self.chk_seal.isChecked(),
            "seal_text": self.edit_seal.text().strip()[:4],
            "photographer": self.edit_photographer.text().strip(),
            "margin_pct": self.slider_margin.value(),
            "max_output_edge": int(self.combo_size.currentData() or 2400),
            "output_format": str(self.combo_format.currentData() or "jpg"),
        }
        self.db.set_setting(WATERMARK_PREFS_KEY, json.dumps(prefs, ensure_ascii=False))

    def _current_photo(self) -> PhotoRecord:
        return self.photos[self._current_index]

    def _load_current_photo_into_controls(self) -> None:
        photo = self._current_photo()
        self._loading_photo_fields = True
        try:
            cn_title, sci_name = resolve_photo_species_texts(photo, self.taxonomy)
            self.edit_title.setText(cn_title)
            self.edit_sci.setText(sci_name)
            self.edit_exif.setText(format_photo_exif_line(photo))
            self.edit_date_loc.setText(format_photo_date_location_line(photo))
            self.lbl_photo_counter.setText(
                f"{self._current_index + 1} / {len(self.photos)}  ·  {photo.file_name}"
                if len(self.photos) > 1
                else photo.file_name
            )
            self.btn_prev_photo.setEnabled(self._current_index > 0)
            self.btn_next_photo.setEnabled(self._current_index + 1 < len(self.photos))
        finally:
            self._loading_photo_fields = False

    def _step_photo(self, delta: int) -> None:
        nxt = self._current_index + delta
        if 0 <= nxt < len(self.photos):
            self._current_index = nxt
            self._load_current_photo_into_controls()
            self._render_live_preview()

    def _on_template_changed(self, _btn_id: int) -> None:
        key = self._selected_template_key()
        self.lbl_tpl_desc.setText(WATERMARK_TEMPLATES[key].description)
        self._schedule_preview()

    def _on_margin_changed(self, value: int) -> None:
        self.lbl_margin_val.setText(f"{value}%")
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        if not self._loading_photo_fields:
            self._preview_debounce.start()

    def _get_preview_source_qimage(self, photo: PhotoRecord) -> QImage | None:
        cached = self._preview_src_cache.get(photo.file_path)
        if cached is not None and not cached.isNull():
            return cached
        src = Path(photo.file_path)
        if not src.is_file():
            return None
        try:
            qimg = _load_source_qimage(src, max_edge=1200)
            if not qimg.isNull():
                if len(self._preview_src_cache) > 8:
                    self._preview_src_cache.clear()
                self._preview_src_cache[photo.file_path] = qimg
                return qimg
        except Exception:
            return None
        return None

    def _render_live_preview(self) -> None:
        photo = self._current_photo()
        src_qimg = self._get_preview_source_qimage(photo)
        if src_qimg is None:
            self.lbl_preview.setPixmap(QPixmap())
            self.lbl_preview.setText(f"无法加载原图文件：\n{photo.file_path}")
            self._last_rendered_qimg = None
            return

        opts = self.current_options()
        framed = render_watermarked_qimage(src_qimg, photo, opts, taxonomy=self.taxonomy)
        self._last_rendered_qimg = framed
        self._update_preview_pixmap()

    def _update_preview_pixmap(self) -> None:
        if self._last_rendered_qimg is None or self._last_rendered_qimg.isNull():
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        target_w = max(200, int(round((self.lbl_preview.width() - 8) * dpr)))
        target_h = max(200, int(round((self.lbl_preview.height() - 8) * dpr)))
        scaled = self._last_rendered_qimg.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pix = QPixmap.fromImage(scaled)
        pix.setDevicePixelRatio(dpr)
        self.lbl_preview.setText("")
        self.lbl_preview.setPixmap(pix)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview_pixmap()

    def _export_current_photo(self) -> None:
        self._save_preferences()
        photo = self._current_photo()
        opts = self.current_options()
        ext = "png" if opts.output_format == "png" else "jpg"
        sp_prefix = f"{opts.override_title}_" if (opts.show_species_cn and opts.override_title) else ""
        safe_prefix = "".join(c for c in sp_prefix if c not in r'\/:*?"<>|')
        default_name = f"{safe_prefix}{Path(photo.file_name).stem}_博物志.{ext}"
        default_path = str(Path(photo.file_path).parent / default_name)

        file_filter = "PNG 无损图片 (*.png)" if ext == "png" else "JPEG 图片 (*.jpg *.jpeg)"
        dest_str, _ = QFileDialog.getSaveFileName(self, "保存宋韵博物志水印图", default_path, file_filter)
        if not dest_str:
            return

        try:
            saved = export_watermarked_photo(photo, dest_str, opts, taxonomy=self.taxonomy)
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", f"保存水印图片失败：\n{exc}")
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("出图完成")
        box.setText(f"宋韵博物志水印图已保存：\n{saved}\n\n（原始照片保持完好未作任何改动）")
        btn_open = box.addButton("打开所在文件夹", QMessageBox.ButtonRole.ActionRole)
        box.addButton("完成", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() == btn_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved.parent)))

    def _export_all_photos(self) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.cancel()
            self.btn_export_all.setEnabled(False)
            self.btn_export_all.setText("正在停止...")
            return

        self._save_preferences()
        picker = FastFolderPickerDialog(self, f"选择批量导出 {len(self.photos)} 张水印图的目标文件夹")
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        out_dir = picker.selected_folder()
        if not out_dir:
            return

        opts = self.current_options()
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, max(1, len(self.photos)))
        self.progress_bar.setValue(0)
        self.lbl_export_status.setVisible(True)
        self.lbl_export_status.setText("正在批量生成宋韵博物志水印图...")
        self.btn_export_one.setEnabled(False)
        self.btn_export_all.setText("⏹ 停止导出")

        worker = _BatchWatermarkWorker(self.photos, Path(out_dir), opts, self.taxonomy, parent=self)
        worker.progress_changed.connect(self._on_batch_progress)
        worker.finished_export.connect(lambda exp, errs, d=out_dir: self._on_batch_finished(exp, errs, d))
        self._batch_worker = worker
        worker.start()

    def _on_batch_progress(self, cur: int, total: int, msg: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(cur)
        self.lbl_export_status.setText(msg)

    def _on_batch_finished(self, exported_paths: list[str], errors: list, out_dir: str) -> None:
        self._batch_worker = None
        self.progress_bar.setVisible(False)
        self.btn_export_one.setEnabled(True)
        self.btn_export_all.setEnabled(True)
        self.btn_export_all.setText(f"批量导出全部 ({len(self.photos)} 张)")
        err_part = f"\n失败：{len(errors)} 张" if errors else ""
        self.lbl_export_status.setText(f"批量导出完成：成功 {len(exported_paths)} 张")

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("批量出图完成")
        box.setText(f"成功导出 {len(exported_paths)} 张宋韵博物志水印图{err_part}\n保存位置：{out_dir}")
        btn_open = box.addButton("打开输出文件夹", QMessageBox.ButtonRole.ActionRole)
        box.addButton("完成", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() == btn_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(out_dir))

    def _teardown(self) -> None:
        self._save_preferences()
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.blockSignals(True)
            self._batch_worker.cancel()
            self._batch_worker.wait(3000)
        self._batch_worker = None

    def done(self, result: int) -> None:
        self._teardown()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._teardown()
        super().closeEvent(event)
