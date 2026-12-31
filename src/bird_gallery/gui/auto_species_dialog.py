"""Fused Bird-Body Detection (YOLO11-seg) + Offline Species Identification (BirdTrace-FastViT) Dialog.

Pipeline per unique photo (with automatic same-stem JPG+RAW deduplication & binding):
  1. Reuse already-detected bird bbox from session focus evaluation if present; otherwise run
     YOLO11-seg bird detection (with AF-guided 2.2x zoom fallback for distant birds).
  2. Pad the detected bird bbox by ~12% for natural head/bill/tail context and feed that cropped
     region directly into BirdTrace-FastViT-MA36-10K with the user's selected regional prior.
  3. Present interactive probability-filtered review cards (with bird-crop thumbnails, today's
     birding checklist highlights, sticker icons, and Top-5 override selector) so the user
     verifies and confirms before writing species into the catalog (with Undo support).
  4. All session predictions are kept in memory so opening any identified photo in Loupe
     immediately populates the existing Inspector AI Bird ID area without re-running inference.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from PIL import Image
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.birdtrace_ai import (
    BirdTraceInferenceResult,
    BirdTracePrediction,
    get_cached_classifier,
    get_province_species_count,
)
from bird_gallery.catalog import CatalogService
from bird_gallery.china_regions import ALL_PROVINCES
from bird_gallery.focus_eval import (
    FOCUS_MODEL_CATALOG,
    FocusDetectionEngine,
    PairedFocusJob,
    _load_rgb_for_eval,
    find_existing_focus_model,
    norm_photo_key,
    plan_paired_focus_jobs,
)
from bird_gallery.focus_point import extract_focus_points
from bird_gallery.gui.inspector_panel import compute_ai_prediction_card_colors
from bird_gallery.gui.stickers import StickerIconProvider
from bird_gallery.gui.theme import apply_window_theme_chrome, get_active_theme
from bird_gallery.models import PhotoRecord


@dataclass(slots=True)
class SessionAutoSpeciesEntry:
    """Session-only fused bird-body + BirdTrace result cached per normalized file path."""

    file_path: str
    file_name: str
    inference: BirdTraceInferenceResult
    bird_bbox_norm: tuple[float, float, float, float] | None  # padded crop box fed to BirdTrace
    detect_conf: float = 0.0
    used_bird_box: bool = False
    crop_thumb_qimg: QImage | None = None
    bound_paths: tuple[str, ...] = ()

    @property
    def top_prediction(self) -> BirdTracePrediction | None:
        return self.inference.predictions[0] if self.inference.predictions else None

    @property
    def top_confidence(self) -> float:
        top = self.top_prediction
        return float(top.confidence) if top is not None else 0.0


def bind_species_entry_to_path(entry: SessionAutoSpeciesEntry, target_path: str | Path) -> SessionAutoSpeciesEntry:
    p = Path(target_path)
    if norm_photo_key(entry.file_path) == norm_photo_key(p):
        return entry
    return replace(entry, file_path=str(p), file_name=p.name)


def _pad_bbox_norm(box: tuple[float, float, float, float], pad_ratio: float = 0.12) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = box
    bw = max(0.01, x2 - x1)
    bh = max(0.01, y2 - y1)
    px = bw * pad_ratio
    py = bh * pad_ratio
    return (
        max(0.0, x1 - px),
        max(0.0, y1 - py),
        min(1.0, x2 + px),
        min(1.0, y2 + py),
    )


def _make_crop_thumb_qimage(
    pil_img: Image.Image,
    crop_box_norm: tuple[float, float, float, float] | None,
    thumb_size: tuple[int, int] = (92, 68),
) -> QImage:
    w, h = pil_img.size
    region = pil_img
    if crop_box_norm is not None and w > 4 and h > 4:
        nx1, ny1, nx2, ny2 = crop_box_norm
        x1 = max(0, min(w - 1, int(round(nx1 * w))))
        y1 = max(0, min(h - 1, int(round(ny1 * h))))
        x2 = max(x1 + 1, min(w, int(round(nx2 * w))))
        y2 = max(y1 + 1, min(h, int(round(ny2 * h))))
        if (x2 - x1) >= 8 and (y2 - y1) >= 8:
            region = pil_img.crop((x1, y1, x2, y2))

    tw, th = thumb_size
    rw, rh = region.size
    sc = min(tw / float(max(1, rw)), th / float(max(1, rh)))
    nw = max(1, int(round(rw * sc)))
    nh = max(1, int(round(rh * sc)))
    small = region.resize((nw, nh), Image.Resampling.BILINEAR).convert("RGB")
    raw = small.tobytes("raw", "RGB")
    return QImage(raw, nw, nh, nw * 3, QImage.Format.Format_RGB888).copy()


class AutoSpeciesBatchWorker(QThread):
    """Two-stage background worker: YOLO11-seg bird-body localization -> BirdTrace-FastViT species ID."""

    progress = Signal(int, int, str)       # done_groups, total_groups, current_name
    status_text = Signal(str)
    pair_identified = Signal(object, object)  # (primary_entry, dict[norm_key, SessionAutoSpeciesEntry])
    finished_run = Signal(int, float, bool)   # total_groups_done, elapsed_s, cancelled
    failed = Signal(str)

    def __init__(
        self,
        jobs: list[PairedFocusJob],
        *,
        data_dir: Path,
        taxonomy,
        detector_model_key: str = "yolo11s-seg",
        region: str = "china",
        fallback_whole_image: bool = True,
        existing_bird_boxes: dict[str, tuple[tuple[float, float, float, float], float]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._jobs = list(jobs)
        self._data_dir = data_dir
        self._taxonomy = taxonomy
        self._detector_model_key = detector_model_key
        self._region = region
        self._fallback_whole_image = bool(fallback_whole_image)
        self._existing_bird_boxes = dict(existing_bird_boxes or {})
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        t0 = time.perf_counter()
        done_groups = 0
        cancelled = False
        try:
            # 1. Load both local ONNX models once
            self.status_text.emit("正在加载鸟主体定位模型（YOLO11-seg）…")
            focus_eng = FocusDetectionEngine(self._detector_model_key, data_dir=self._data_dir)
            detector = focus_eng.ensure_detector(
                on_progress=lambda d, tot: self.status_text.emit(
                    f"下载鸟体模型：{d / 1048576:.1f} / {tot / 1048576:.1f} MB"
                    if tot > 0
                    else f"下载鸟体模型：{d / 1048576:.1f} MB"
                ),
                should_cancel=self._cancel.is_set,
            )

            if self._cancel.is_set():
                cancelled = True
                return

            self.status_text.emit("正在加载鸟种识别模型（BirdTrace-FastViT）…")
            classifier = get_cached_classifier(self._data_dir, taxonomy=self._taxonomy)
            classifier.ensure_loaded()

            total = len(self._jobs)
            for idx, job in enumerate(self._jobs, start=1):
                if self._cancel.is_set():
                    cancelled = True
                    break

                primary_p = Path(job.primary_path)
                self.progress.emit(idx - 1, total, primary_p.name)
                try:
                    af_info = extract_focus_points(primary_p)
                    if af_info is None and job.af_fallback_path:
                        af_info = extract_focus_points(job.af_fallback_path)
                    orient = af_info.orientation if af_info is not None else 1
                    rgb, _src = _load_rgb_for_eval(primary_p, raw_mode="fast", orientation_hint=orient)
                except Exception:
                    continue

                img_h, img_w = rgb.shape[:2]
                bird_box_norm: tuple[float, float, float, float] | None = None
                det_conf = 0.0

                # Reuse already-detected bird bbox from session focus pass when available!
                cached_box = self._existing_bird_boxes.get(norm_photo_key(primary_p))
                if cached_box is not None:
                    bird_box_norm, det_conf = cached_box
                else:
                    dets = detector.detect(rgb)
                    # Stage 1B: AF-guided 2.2x zoom fallback for distant birds
                    if not dets and af_info and af_info.boxes and img_w >= 800 and img_h >= 600:
                        primary_af = next((b for b in af_info.boxes if b.primary), af_info.boxes[0])
                        rw = max(320, int(round(img_w * 0.45)))
                        rh = max(240, int(round(img_h * 0.45)))
                        zx1 = max(0, min(img_w - rw, int(round(primary_af.nx * img_w - rw * 0.5))))
                        zy1 = max(0, min(img_h - rh, int(round(primary_af.ny * img_h - rh * 0.5))))
                        zdets = detector.detect(rgb[zy1 : zy1 + rh, zx1 : zx1 + rw])
                        if zdets:
                            (bx1, by1, bx2, by2), c, _zm = max(zdets, key=lambda d: d[1])
                            dets = [
                                (
                                    (
                                        (zx1 + bx1 * rw) / float(img_w),
                                        (zy1 + by1 * rh) / float(img_h),
                                        (zx1 + bx2 * rw) / float(img_w),
                                        (zy1 + by2 * rh) / float(img_h),
                                    ),
                                    c,
                                    _zm,
                                )
                            ]

                    if dets:
                        # Prefer bird hit by AF point if present, else largest confident bird
                        primary_af = (
                            next((b for b in af_info.boxes if b.primary), af_info.boxes[0])
                            if (af_info and af_info.boxes)
                            else None
                        )

                        def _det_score(item) -> tuple[int, float]:
                            (x1, y1, x2, y2), sc, _m = item
                            hit = 0
                            if primary_af is not None:
                                if (x1 - 0.02) <= primary_af.nx <= (x2 + 0.02) and (y1 - 0.02) <= primary_af.ny <= (
                                    y2 + 0.02
                                ):
                                    hit = 1
                            area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
                            return (hit, sc * (0.4 + min(1.0, (area**0.5) * 2.5)))

                        best_box, best_conf, _ = max(dets, key=_det_score)
                        bird_box_norm = best_box
                        det_conf = float(best_conf)

                padded_crop: tuple[float, float, float, float] | None = None
                used_bird_box = False
                if bird_box_norm is not None:
                    padded_crop = _pad_bbox_norm(bird_box_norm, pad_ratio=0.12)
                    used_bird_box = True
                elif not self._fallback_whole_image:
                    # User opted to skip photos with no detected bird
                    empty_inf = BirdTraceInferenceResult(
                        predictions=[],
                        elapsed_ms=0.0,
                        used_crop=False,
                        region_label=self._region,
                    )
                    pil_im = Image.fromarray(rgb)
                    thumb = _make_crop_thumb_qimage(pil_im, None)
                    entry = SessionAutoSpeciesEntry(
                        file_path=str(primary_p),
                        file_name=primary_p.name,
                        inference=empty_inf,
                        bird_bbox_norm=None,
                        detect_conf=0.0,
                        used_bird_box=False,
                        crop_thumb_qimg=thumb,
                        bound_paths=job.bound_paths,
                    )
                    mapping = {norm_photo_key(bp): bind_species_entry_to_path(entry, bp) for bp in job.bound_paths}
                    done_groups += 1
                    self.pair_identified.emit(entry, mapping)
                    self.progress.emit(idx, total, primary_p.name)
                    continue

                pil_im = Image.fromarray(rgb)
                infer_res = classifier.predict_pil(
                    pil_im,
                    crop_box_norm=padded_crop,
                    top_k=5,
                    region=self._region,
                )
                thumb_qimg = _make_crop_thumb_qimage(pil_im, padded_crop)
                entry = SessionAutoSpeciesEntry(
                    file_path=str(primary_p),
                    file_name=primary_p.name,
                    inference=infer_res,
                    bird_bbox_norm=padded_crop,
                    detect_conf=round(det_conf, 3),
                    used_bird_box=used_bird_box,
                    crop_thumb_qimg=thumb_qimg,
                    bound_paths=job.bound_paths,
                )
                mapping = {norm_photo_key(bp): bind_species_entry_to_path(entry, bp) for bp in job.bound_paths}
                done_groups += 1
                self.pair_identified.emit(entry, mapping)
                self.progress.emit(idx, total, primary_p.name)
        except Exception as exc:
            if not self._cancel.is_set():
                self.failed.emit(str(exc))
                return
            cancelled = True
        self.finished_run.emit(done_groups, round(time.perf_counter() - t0, 2), cancelled)


class AutoSpeciesReviewDialog(QDialog):
    """Interactive two-stage Bird-Body + BirdTrace Species ID & Probability Review Studio."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        catalog: CatalogService,
        all_photos: list[PhotoRecord],
        selected_photos: list[PhotoRecord],
        data_dir: Path,
        session_ai_results: dict[str, SessionAutoSpeciesEntry],
        existing_bird_boxes: dict[str, tuple[tuple[float, float, float, float], float]] | None = None,
        initial_model_key: str = "yolo11s-seg",
        initial_region: str = "china",
        on_results_updated: Callable[[dict[str, SessionAutoSpeciesEntry]], None] | None = None,
        on_apply_assignments: Callable[[list[tuple[list[PhotoRecord], str]]], int] | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self._all_photos = list(all_photos)
        self._selected_photos = list(selected_photos)
        self._data_dir = data_dir
        self._session_ai_results = session_ai_results
        self._existing_bird_boxes = dict(existing_bird_boxes or {})
        self._on_results_updated = on_results_updated
        self._on_apply_assignments = on_apply_assignments

        self._photo_by_norm: dict[str, PhotoRecord] = {
            norm_photo_key(p.file_path): p for p in self._all_photos if p.file_path
        }
        self._stickers = StickerIconProvider()
        self._worker: AutoSpeciesBatchWorker | None = None

        # Per-group review state: list of primary SessionAutoSpeciesEntry
        self._group_entries: list[SessionAutoSpeciesEntry] = []
        self._checked_by_key: dict[str, bool] = {}
        self._chosen_species_by_key: dict[str, str] = {}
        self._checklist_cache_by_date: dict[str, tuple[set[str], set[str]]] = {}

        self._prob_tier: str = "all"  # "all" | "high" | "mid" | "low" | "checklist"
        self._min_prob_pct: int = 0
        self.applied_count: int = 0

        self.setWindowTitle("自动定位鸟体 + 鸟种识别核验台")
        self.resize(1040, 720)
        self.setMinimumSize(880, 580)
        apply_window_theme_chrome(self)

        self._build_ui(initial_model_key=initial_model_key, initial_region=initial_region)
        self._preload_existing_session_entries()

    # ---------------- UI Construction ----------------

    def _build_ui(self, *, initial_model_key: str, initial_region: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # ---- 1. Header & Config Card ----
        cfg_card = QFrame()
        cfg_card.setObjectName("InspectorCard")
        cl = QVBoxLayout(cfg_card)
        cl.setContentsMargins(14, 10, 14, 10)
        cl.setSpacing(8)

        hdr = QHBoxLayout()
        lbl_t = QLabel("🦜 自动定位鸟体 → 选区识别鸟种（概率筛查确认后再填入）")
        lbl_t.setObjectName("CardTitle")
        hdr.addWidget(lbl_t)
        hdr.addStretch(1)
        self.lbl_run_status = QLabel("请确认参数后点击「开始识别」")
        self.lbl_run_status.setObjectName("MutedHintLabel")
        hdr.addWidget(self.lbl_run_status)
        cl.addLayout(hdr)

        row1 = QHBoxLayout()
        row1.setSpacing(10)

        all_jobs = plan_paired_focus_jobs([p.file_path for p in self._all_photos], raw_mode="fast")
        sel_jobs = plan_paired_focus_jobs([p.file_path for p in self._selected_photos], raw_mode="fast")
        self.radio_all = QRadioButton(f"全部照片 ({len(self._all_photos)}张 / {len(all_jobs)}组)")
        self.radio_sel = QRadioButton(f"仅选中 ({len(self._selected_photos)}张 / {len(sel_jobs)}组)")
        self.radio_sel.setEnabled(len(self._selected_photos) > 0)
        self._scope_group = QButtonGroup(self)
        self._scope_group.addButton(self.radio_all, 0)
        self._scope_group.addButton(self.radio_sel, 1)
        if 1 <= len(self._selected_photos) < len(self._all_photos):
            self.radio_sel.setChecked(True)
        else:
            self.radio_all.setChecked(True)
        row1.addWidget(self.radio_all)
        row1.addWidget(self.radio_sel)

        lbl_m = QLabel("鸟体模型:")
        lbl_m.setObjectName("MutedHintLabel")
        self.combo_model = QComboBox()
        for mk, spec in FOCUS_MODEL_CATALOG.items():
            self.combo_model.addItem(spec["label"], mk)
        idx_m = self.combo_model.findData(initial_model_key)
        self.combo_model.setCurrentIndex(idx_m if idx_m >= 0 else 0)
        row1.addWidget(lbl_m)
        row1.addWidget(self.combo_model)

        lbl_r = QLabel("地域分布:")
        lbl_r.setObjectName("MutedHintLabel")
        self.combo_region = QComboBox()
        self.combo_region.addItem("全国（中国名录优先）", "china")
        self.combo_region.addItem("全球（不限地域）", "world")
        for prov in ALL_PROVINCES:
            cnt = get_province_species_count(prov)
            self.combo_region.addItem(f"{prov}（{cnt}种）" if cnt > 0 else prov, prov)
        idx_r = self.combo_region.findData(initial_region)
        self.combo_region.setCurrentIndex(idx_r if idx_r >= 0 else 0)
        row1.addWidget(lbl_r)
        row1.addWidget(self.combo_region)
        row1.addStretch(1)

        self.btn_start = QPushButton("▶ 开始识别")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.setMinimumWidth(104)
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self._start_batch)
        row1.addWidget(self.btn_start)

        self.btn_stop = QPushButton("停止")
        self.btn_stop.setObjectName("SubtleActionBtn")
        self.btn_stop.setMinimumWidth(64)
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop_batch)
        row1.addWidget(self.btn_stop)
        cl.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.chk_fallback_whole = QCheckBox("未检出鸟体时自动用整图兜底识别")
        self.chk_fallback_whole.setChecked(True)
        row2.addWidget(self.chk_fallback_whole)

        reused_n = sum(1 for p in self._all_photos if norm_photo_key(p.file_path) in self._existing_bird_boxes)
        model_ready = find_existing_focus_model(str(self.combo_model.currentData() or "yolo11s-seg"), self._data_dir)
        hint_bits = ["同名 JPG+RAW 自动合并只识别一次，识别结果在进入查看页后同步显示于右侧 AI 识鸟区"]
        if reused_n > 0:
            hint_bits.append(f"可复用已检鸟体框 {reused_n} 张")
        if model_ready is None:
            hint_bits.append("首次使用将自动下载鸟体模型")
        lbl_sub = QLabel(" · ".join(hint_bits))
        lbl_sub.setObjectName("MutedHintLabel")
        row2.addWidget(lbl_sub, 1)

        self.progress = QProgressBar()
        self.progress.setFixedWidth(150)
        self.progress.setFixedHeight(10)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        row2.addWidget(self.progress)
        cl.addLayout(row2)

        root.addWidget(cfg_card)

        # ---- 2. Probability Screening & Sort Bar (2 airy rows, zero text clipping) ----
        flt_card = QFrame()
        flt_card.setObjectName("InspectorCard")
        fl_root = QVBoxLayout(flt_card)
        fl_root.setContentsMargins(12, 8, 12, 8)
        fl_root.setSpacing(6)

        fl_row1 = QHBoxLayout()
        fl_row1.setSpacing(6)

        self._tier_group = QButtonGroup(self)
        self._tier_group.setExclusive(True)
        self.btn_tier_all = QPushButton("全部 (0)")
        self.btn_tier_high = QPushButton("🟢 ≥80% (0)")
        self.btn_tier_mid = QPushButton("🟡 50~79% (0)")
        self.btn_tier_low = QPushButton("🟠 <50% (0)")
        self.btn_tier_cl = QPushButton("📋 当日记录 (0)")
        for btn, tkey, obj in (
            (self.btn_tier_all, "all", "FocusFilterAll"),
            (self.btn_tier_high, "high", "FocusFilterSharp"),
            (self.btn_tier_mid, "mid", "FocusFilterMarginal"),
            (self.btn_tier_low, "low", "FocusFilterOof"),
            (self.btn_tier_cl, "checklist", "FocusFilterNoBird"),
        ):
            btn.setObjectName(obj)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("tier_key", tkey)
            if tkey == "all":
                btn.setChecked(True)
            self._tier_group.addButton(btn)
            fl_row1.addWidget(btn)
        self._tier_group.buttonClicked.connect(lambda b: self._on_tier_changed(str(b.property("tier_key") or "all")))

        fl_row1.addStretch(1)

        btn_chk_vis = QPushButton("全选筛出")
        btn_chk_vis.setObjectName("CompactActionBtn")
        btn_chk_vis.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_chk_vis.clicked.connect(lambda: self._bulk_set_checked("visible"))
        btn_chk_80 = QPushButton("仅选≥80%")
        btn_chk_80.setObjectName("CompactActionBtn")
        btn_chk_80.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_chk_80.clicked.connect(lambda: self._bulk_set_checked("high80"))
        btn_unchk = QPushButton("全不选")
        btn_unchk.setObjectName("CompactActionBtn")
        btn_unchk.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_unchk.clicked.connect(lambda: self._bulk_set_checked("none"))
        fl_row1.addWidget(btn_chk_vis)
        fl_row1.addWidget(btn_chk_80)
        fl_row1.addWidget(btn_unchk)
        fl_root.addLayout(fl_row1)

        fl_row2 = QHBoxLayout()
        fl_row2.setSpacing(10)
        self.lbl_min_prob = QLabel("最低概率 ≥ 0%")
        self.lbl_min_prob.setObjectName("MutedHintLabel")
        self.lbl_min_prob.setMinimumWidth(92)
        self.slider_min_prob = QSlider(Qt.Orientation.Horizontal)
        self.slider_min_prob.setRange(0, 95)
        self.slider_min_prob.setSingleStep(5)
        self.slider_min_prob.setValue(0)
        self.slider_min_prob.setFixedWidth(180)
        self.slider_min_prob.valueChanged.connect(self._on_min_prob_changed)
        fl_row2.addWidget(self.lbl_min_prob)
        fl_row2.addWidget(self.slider_min_prob)

        fl_row2.addSpacing(12)
        lbl_sort = QLabel("排序：")
        lbl_sort.setObjectName("MutedHintLabel")
        self.combo_sort = QComboBox()
        self.combo_sort.setMinimumWidth(140)
        self.combo_sort.addItem("概率：高 → 低", "prob_desc")
        self.combo_sort.addItem("概率：低 → 高", "prob_asc")
        self.combo_sort.addItem("按鸟种分组", "species")
        self.combo_sort.addItem("按文件名", "name")
        self.combo_sort.currentIndexChanged.connect(self._rebuild_rows)
        fl_row2.addWidget(lbl_sort)
        fl_row2.addWidget(self.combo_sort)
        fl_row2.addStretch(1)
        fl_root.addLayout(fl_row2)

        root.addWidget(flt_card)

        # ---- 3. Scrollable Review Cards List ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rows_host = QWidget()
        self.rows_host.setObjectName("TransparentContainer")
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(2, 2, 6, 4)
        self.rows_layout.setSpacing(6)
        self.scroll.setWidget(self.rows_host)
        root.addWidget(self.scroll, 1)

        # ---- 4. Bottom Confirm Apply Bar ----
        bot = QHBoxLayout()
        bot.setSpacing(10)

        self.chk_skip_assigned = QCheckBox("跳过已有鸟种的照片（保护已手工归类项）")
        self.chk_skip_assigned.setChecked(True)
        self.chk_skip_assigned.toggled.connect(self._update_apply_button_label)
        bot.addWidget(self.chk_skip_assigned)

        self.lbl_checked_summary = QLabel("已勾选 0 组")
        self.lbl_checked_summary.setObjectName("MutedHintLabel")
        bot.addWidget(self.lbl_checked_summary)
        bot.addStretch(1)

        btn_close = QPushButton("关闭（保留识别结果供查看页参考）")
        btn_close.setObjectName("SubtleActionBtn")
        btn_close.clicked.connect(self.reject)
        bot.addWidget(btn_close)

        self.btn_apply = QPushButton("✓ 确认填入已勾选鸟种 (0 张)")
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._apply_checked_species)
        bot.addWidget(self.btn_apply)

        root.addLayout(bot)

    # ---------------- Session Preload & Checklist Matching ----------------

    def _preload_existing_session_entries(self) -> None:
        """If current view photos already have session AI results, display them right away for review."""
        if not self._session_ai_results:
            self._rebuild_rows()
            return
        jobs = plan_paired_focus_jobs([p.file_path for p in self._all_photos], raw_mode="fast")
        loaded = 0
        for job in jobs:
            entry = None
            for bp in job.bound_paths:
                cand = self._session_ai_results.get(norm_photo_key(bp))
                if cand is not None:
                    entry = replace(cand, bound_paths=job.bound_paths)
                    break
            if entry is not None:
                self._register_entry(entry)
                loaded += 1
        if loaded > 0:
            self.lbl_run_status.setText(f"已加载本次会话已识别结果 {loaded} 组（可继续筛查确认或重新识别）")
        self._rebuild_rows()

    def _date_checklist_keys(self, date_str: str) -> tuple[set[str], set[str]]:
        key = (date_str or "")[:10]
        if not key:
            return set(), set()
        cached = self._checklist_cache_by_date.get(key)
        if cached is not None:
            return cached
        tax = self.catalog.taxonomy
        cn_keys: set[str] = set()
        sci_keys: set[str] = set()
        try:
            cls_list = self.catalog.db.get_checklists_by_date(key)
            for cl in cls_list:
                for it in cl.items:
                    raw_cn = (it.common_name_cn or "").strip()
                    raw_sci = (it.scientific_name or "").strip()
                    if raw_cn:
                        cn_keys.add(raw_cn)
                        cn_keys.update(a for a in tax.aliases_for_cn(raw_cn) if a)
                    if raw_sci:
                        sci_keys.add(tax.normalize_scientific(raw_sci))
                    taxon = (tax.lookup_by_cn(raw_cn) if raw_cn else None) or (tax.lookup(raw_sci) if raw_sci else None)
                    if taxon is not None:
                        if taxon.common_name_cn:
                            cn_keys.add(taxon.common_name_cn)
                            cn_keys.update(a for a in tax.aliases_for_cn(taxon.common_name_cn) if a)
                        if taxon.scientific_name:
                            sci_keys.add(tax.normalize_scientific(taxon.scientific_name))
        except Exception:
            pass
        self._checklist_cache_by_date[key] = (cn_keys, sci_keys)
        return cn_keys, sci_keys

    def _is_entry_checklist_match(self, entry: SessionAutoSpeciesEntry) -> bool:
        top = entry.top_prediction
        if top is None:
            return False
        photo = self._photo_by_norm.get(norm_photo_key(entry.file_path))
        if photo is None or not photo.taken_date:
            return False
        cn_keys, sci_keys = self._date_checklist_keys(photo.taken_date)
        if not cn_keys and not sci_keys:
            return False
        tax = self.catalog.taxonomy
        for cn in (top.common_name_cn, top.display_name):
            s = (cn or "").strip()
            if s and (s in cn_keys or any(a in cn_keys for a in tax.aliases_for_cn(s))):
                return True
        if top.scientific_name and tax.normalize_scientific(top.scientific_name) in sci_keys:
            return True
        return False

    def _display_species_name(self, pred: BirdTracePrediction) -> str:
        tax = self.catalog.taxonomy
        if pred.common_name_cn or pred.scientific_name:
            disp = tax.display_name_for(pred.common_name_cn, pred.scientific_name)
            if disp:
                return disp
        return pred.display_name

    # ---------------- Worker Control ----------------

    def _start_batch(self) -> None:
        self._stop_batch(silent=True)
        targets = self._selected_photos if (self.radio_sel.isChecked() and self._selected_photos) else self._all_photos
        jobs = plan_paired_focus_jobs([p.file_path for p in targets if p.file_path], raw_mode="fast")
        if not jobs:
            self.lbl_run_status.setText("当前范围没有可识别的照片")
            return

        mkey = str(self.combo_model.currentData() or "yolo11s-seg")
        region = str(self.combo_region.currentData() or "china")
        self.catalog.db.set_setting("ai_birdtrace_region", region)

        self._group_entries.clear()
        self._checked_by_key.clear()
        self._chosen_species_by_key.clear()
        self._rebuild_rows()

        self.btn_start.setEnabled(False)
        self.btn_stop.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setMaximum(max(1, len(jobs)))
        self.progress.setValue(0)
        self.lbl_run_status.setText(f"准备识别 {len(jobs)} 组照片…")

        worker = AutoSpeciesBatchWorker(
            jobs,
            data_dir=self._data_dir,
            taxonomy=self.catalog.taxonomy,
            detector_model_key=mkey,
            region=region,
            fallback_whole_image=self.chk_fallback_whole.isChecked(),
            existing_bird_boxes=self._existing_bird_boxes,
            parent=self,
        )
        worker.progress.connect(self._on_progress)
        worker.status_text.connect(self.lbl_run_status.setText)
        worker.pair_identified.connect(self._on_pair_identified)
        worker.finished_run.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        worker.start()

    def _stop_batch(self, *, silent: bool = False) -> None:
        if self._worker is not None:
            self._worker.cancel()
            if self._worker.isRunning():
                self._worker.wait(2500)
            self._worker = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setVisible(False)
        self.progress.setVisible(False)
        if not silent:
            self.lbl_run_status.setText(f"已中止（已完成 {len(self._group_entries)} 组）")

    def _on_progress(self, done: int, total: int, fname: str) -> None:
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(done)
        if done < total:
            self.lbl_run_status.setText(f"正在定位并识别 ({done + 1}/{total})：{fname}")

    def _register_entry(self, entry: SessionAutoSpeciesEntry) -> None:
        ekey = norm_photo_key(entry.file_path)
        self._group_entries = [e for e in self._group_entries if norm_photo_key(e.file_path) != ekey]
        self._group_entries.append(entry)
        top = entry.top_prediction
        if top is not None and round(top.confidence * 100.0, 1) > 0.0:
            disp_cn = self._display_species_name(top)
            self._chosen_species_by_key[ekey] = disp_cn
            # Auto-check high-confidence (>=80%) or checklist-matched (>=50%) candidates by default
            auto_chk = (top.confidence >= 0.80) or (self._is_entry_checklist_match(entry) and top.confidence >= 0.50)
            self._checked_by_key[ekey] = auto_chk
        else:
            self._chosen_species_by_key[ekey] = ""
            self._checked_by_key[ekey] = False

    def _on_pair_identified(self, entry: SessionAutoSpeciesEntry, mapping: dict[str, SessionAutoSpeciesEntry]) -> None:
        self._session_ai_results.update(mapping)
        if self._on_results_updated is not None:
            self._on_results_updated(mapping)
        self._register_entry(entry)
        self._rebuild_rows()

    def _on_finished(self, done_groups: int, elapsed_s: float, cancelled: bool) -> None:
        self._worker = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setVisible(False)
        self.progress.setVisible(False)
        if cancelled:
            self.lbl_run_status.setText(f"已中止：完成 {done_groups} 组（{elapsed_s:.1f}s）")
        else:
            self.lbl_run_status.setText(f"✓ 识别完成：{done_groups} 组（{elapsed_s:.1f}s）· 请按概率筛查后点击「确认填入」")
        self._rebuild_rows()

    def _on_failed(self, err: str) -> None:
        self._worker = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setVisible(False)
        self.progress.setVisible(False)
        self.lbl_run_status.setText(f"识别失败：{err}")

    # ---------------- Probability Filtering & Rendering ----------------

    def _on_tier_changed(self, tier_key: str) -> None:
        self._prob_tier = tier_key
        self._rebuild_rows()

    def _on_min_prob_changed(self, val: int) -> None:
        self._min_prob_pct = int(val)
        self.lbl_min_prob.setText(f"最低概率 ≥ {val}%")
        self._rebuild_rows()

    def _filtered_entries(self) -> list[SessionAutoSpeciesEntry]:
        out: list[SessionAutoSpeciesEntry] = []
        for e in self._group_entries:
            pct = e.top_confidence * 100.0
            if pct < float(self._min_prob_pct):
                continue
            if self._prob_tier == "high" and pct < 80.0:
                continue
            elif self._prob_tier == "mid" and not (50.0 <= pct < 80.0):
                continue
            elif self._prob_tier == "low" and pct >= 50.0:
                continue
            elif self._prob_tier == "checklist" and not self._is_entry_checklist_match(e):
                continue
            out.append(e)

        sort_mode = str(self.combo_sort.currentData() or "prob_desc")
        if sort_mode == "prob_desc":
            out.sort(key=lambda x: (-x.top_confidence, x.file_name.lower()))
        elif sort_mode == "prob_asc":
            out.sort(key=lambda x: (x.top_confidence, x.file_name.lower()))
        elif sort_mode == "species":
            out.sort(
                key=lambda x: (
                    self._chosen_species_by_key.get(norm_photo_key(x.file_path), "zzz"),
                    -x.top_confidence,
                )
            )
        else:
            out.sort(key=lambda x: x.file_name.lower())
        return out

    def _bulk_set_checked(self, mode: str) -> None:
        if mode == "none":
            for k in list(self._checked_by_key.keys()):
                self._checked_by_key[k] = False
        elif mode == "high80":
            for e in self._group_entries:
                ek = norm_photo_key(e.file_path)
                self._checked_by_key[ek] = bool(e.top_confidence >= 0.80 and self._chosen_species_by_key.get(ek))
        elif mode == "visible":
            for e in self._filtered_entries():
                ek = norm_photo_key(e.file_path)
                if self._chosen_species_by_key.get(ek):
                    self._checked_by_key[ek] = True
        self._rebuild_rows()

    def _update_tier_counts(self) -> None:
        n_all = len(self._group_entries)
        n_hi = sum(1 for e in self._group_entries if e.top_confidence >= 0.80)
        n_mid = sum(1 for e in self._group_entries if 0.50 <= e.top_confidence < 0.80)
        n_low = sum(1 for e in self._group_entries if e.top_confidence < 0.50)
        n_cl = sum(1 for e in self._group_entries if self._is_entry_checklist_match(e))
        self.btn_tier_all.setText(f"全部 ({n_all})")
        self.btn_tier_high.setText(f"🟢 ≥80% ({n_hi})")
        self.btn_tier_mid.setText(f"🟡 50~79% ({n_mid})")
        self.btn_tier_low.setText(f"🟠 <50% ({n_low})")
        self.btn_tier_cl.setText(f"📋 当日记录 ({n_cl})")

    def _update_apply_button_label(self) -> None:
        skip_assigned = self.chk_skip_assigned.isChecked()
        groups_ok = 0
        photos_ok = 0
        for e in self._group_entries:
            ek = norm_photo_key(e.file_path)
            if not self._checked_by_key.get(ek, False):
                continue
            sp = (self._chosen_species_by_key.get(ek) or "").strip()
            if not sp:
                continue
            members = [self._photo_by_norm[norm_photo_key(bp)] for bp in e.bound_paths if norm_photo_key(bp) in self._photo_by_norm]
            if skip_assigned:
                members = [m for m in members if not m.has_assigned_species]
            if members:
                groups_ok += 1
                photos_ok += len(members)
        self.lbl_checked_summary.setText(f"已勾选 {groups_ok} 组（共 {photos_ok} 张待填入）")
        self.btn_apply.setText(f"✓ 确认填入已勾选鸟种 ({photos_ok} 张)")
        self.btn_apply.setEnabled(photos_ok > 0 and self._worker is None)

    def _rebuild_rows(self) -> None:
        self._update_tier_counts()

        while self.rows_layout.count():
            it = self.rows_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

        visible = self._filtered_entries()
        if not visible:
            empty = QLabel(
                "点击上方「▶ 开始识别」：将自动先定位鸟主体选区，再调用 BirdTrace 识别鸟种，并按概率排列供你筛查确认。"
                if not self._group_entries
                else "当前概率筛选条件下没有匹配的结果，请调低最低概率或切换上方分档。"
            )
            empty.setObjectName("MutedHintLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setMinimumHeight(180)
            self.rows_layout.addWidget(empty)
            self.rows_layout.addStretch(1)
            self._update_apply_button_label()
            return

        tok = get_active_theme()
        for entry in visible:
            self.rows_layout.addWidget(self._build_entry_row(entry, tok))
        self.rows_layout.addStretch(1)
        self._update_apply_button_label()

    def _build_entry_row(self, entry: SessionAutoSpeciesEntry, tok) -> QFrame:
        ekey = norm_photo_key(entry.file_path)
        top = entry.top_prediction
        conf = entry.top_confidence
        is_cl_match = self._is_entry_checklist_match(entry)

        border_hex, bg_css, badge_fg = compute_ai_prediction_card_colors(
            conf,
            is_checklist_match=is_cl_match,
            tok=tok,
        )

        card = QFrame()
        card.setObjectName("AutoSpeciesRowCard")
        card.setStyleSheet(
            f"QFrame#AutoSpeciesRowCard {{"
            f" background-color: {bg_css};"
            f" border: 1.5px solid {border_hex};"
            f" border-radius: 9px;"
            f"}}"
        )
        hl = QHBoxLayout(card)
        hl.setContentsMargins(10, 7, 10, 7)
        hl.setSpacing(10)

        # 1. Checkbox
        chk = QCheckBox()
        chk.setChecked(bool(self._checked_by_key.get(ekey, False)))
        chk.setEnabled(bool(self._chosen_species_by_key.get(ekey)))
        chk.toggled.connect(lambda val, k=ekey: self._on_row_checked(k, val))
        hl.addWidget(chk)

        # 2. Cropped bird-body thumbnail
        lbl_thumb = QLabel()
        lbl_thumb.setFixedSize(88, 64)
        lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_thumb.setStyleSheet("background-color: rgba(0,0,0,0.22); border-radius: 6px;")
        if entry.crop_thumb_qimg is not None and not entry.crop_thumb_qimg.isNull():
            lbl_thumb.setPixmap(QPixmap.fromImage(entry.crop_thumb_qimg))
        hl.addWidget(lbl_thumb)

        # 3. File info & detection badge
        info_col = QVBoxLayout()
        info_col.setSpacing(3)
        bound_exts = [Path(bp).suffix.upper().lstrip(".") for bp in entry.bound_paths]
        pair_tag = f"  [{'+'.join(dict.fromkeys(bound_exts))}]" if len(entry.bound_paths) > 1 else ""
        lbl_fname = QLabel(f"{entry.file_name}{pair_tag}")
        lbl_fname.setStyleSheet("font-weight: 600;")
        info_col.addWidget(lbl_fname)

        photo = self._photo_by_norm.get(ekey)
        meta_parts: list[str] = []
        if entry.used_bird_box:
            meta_parts.append(f"✓ 鸟体选区 ({entry.detect_conf * 100:.0f}%)")
        else:
            meta_parts.append("整图兜底")
        if photo is not None and photo.taken_date:
            meta_parts.append(photo.taken_date)
        if photo is not None and photo.has_assigned_species:
            cur_sp = " / ".join(self.catalog.taxonomy.display_name_for(s) for s in photo.all_species_cn)
            meta_parts.append(f"已归类：{cur_sp}")
        lbl_meta = QLabel(" · ".join(meta_parts))
        lbl_meta.setObjectName("MutedHintLabel")
        info_col.addWidget(lbl_meta)
        hl.addLayout(info_col, 2)

        # 4. Sticker icon + Top-5 species selector + Probability badge
        pred_col = QVBoxLayout()
        pred_col.setSpacing(4)

        top_line = QHBoxLayout()
        top_line.setSpacing(6)

        if top is not None and round(top.confidence * 100.0, 1) > 0.0:
            disp_top = self._display_species_name(top)
            icon = self._stickers.get_species_icon(disp_top, top.scientific_name)
            if icon is not None and not icon.isNull():
                lbl_ic = QLabel()
                lbl_ic.setPixmap(icon.pixmap(QSize(22, 22)))
                top_line.addWidget(lbl_ic)

            combo_cand = QComboBox()
            combo_cand.setMinimumWidth(235)
            visible_preds = [pr for pr in entry.inference.predictions if round(pr.confidence * 100.0, 1) > 0.0]
            chosen_now = self._chosen_species_by_key.get(ekey, disp_top)
            sel_idx = 0
            for c_i, pr in enumerate(visible_preds):
                d_cn = self._display_species_name(pr)
                combo_cand.addItem(f"{d_cn}  ({pr.confidence * 100:.1f}%)", d_cn)
                if d_cn == chosen_now:
                    sel_idx = c_i
            combo_cand.setCurrentIndex(sel_idx)
            combo_cand.currentIndexChanged.connect(
                lambda _i, k=ekey, cb=combo_cand: self._on_row_species_changed(k, str(cb.currentData() or ""))
            )
            top_line.addWidget(combo_cand, 1)

            lbl_pct = QLabel(f"{conf * 100:.1f}%")
            lbl_pct.setStyleSheet(
                f"background-color: {border_hex}; color: {badge_fg}; "
                "border-radius: 6px; padding: 2px 8px; font-weight: 700; font-size: 12px;"
            )
            lbl_pct.setFixedWidth(62)
            lbl_pct.setAlignment(Qt.AlignmentFlag.AlignCenter)
            top_line.addWidget(lbl_pct)
        else:
            lbl_none = QLabel("未检出鸟体 / 无有效候选")
            lbl_none.setObjectName("MutedHintLabel")
            top_line.addWidget(lbl_none, 1)

        pred_col.addLayout(top_line)

        if is_cl_match:
            lbl_cl = QLabel("📋 命中当日观鸟记录")
            lbl_cl.setStyleSheet(f"color: {badge_fg}; font-size: 11px; font-weight: 600;")
            pred_col.addWidget(lbl_cl)
        elif top is not None and top.scientific_name:
            lbl_sci = QLabel(f"{top.scientific_name}" + (f" · {top.region_badge}" if top.region_badge else ""))
            lbl_sci.setObjectName("MutedHintLabel")
            pred_col.addWidget(lbl_sci)

        hl.addLayout(pred_col, 3)
        return card

    def _on_row_checked(self, ekey: str, checked: bool) -> None:
        self._checked_by_key[ekey] = bool(checked)
        self._update_apply_button_label()

    def _on_row_species_changed(self, ekey: str, species_cn: str) -> None:
        self._chosen_species_by_key[ekey] = species_cn
        self._update_apply_button_label()

    def _apply_checked_species(self) -> None:
        skip_assigned = self.chk_skip_assigned.isChecked()
        assignments: list[tuple[list[PhotoRecord], str]] = []
        for e in self._group_entries:
            ek = norm_photo_key(e.file_path)
            if not self._checked_by_key.get(ek, False):
                continue
            sp = (self._chosen_species_by_key.get(ek) or "").strip()
            if not sp:
                continue
            members = [
                self._photo_by_norm[norm_photo_key(bp)]
                for bp in e.bound_paths
                if norm_photo_key(bp) in self._photo_by_norm
            ]
            if skip_assigned:
                members = [m for m in members if not m.has_assigned_species]
            if members:
                assignments.append((members, sp))

        if not assignments:
            return
        if self._on_apply_assignments is not None:
            self.applied_count = int(self._on_apply_assignments(assignments))
        self.accept()

    def done(self, result: int) -> None:
        self._stop_batch(silent=True)
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_batch(silent=True)
        super().closeEvent(event)
