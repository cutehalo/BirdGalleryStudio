"""Configuration dialog and background QThread worker for ephemeral Grid/Loupe focus detection."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bird_gallery.focus_eval import (
    FOCUS_MODEL_CATALOG,
    FocusDetectionEngine,
    FocusEvalResult,
    PairedFocusJob,
    bind_result_to_path,
    find_existing_focus_model,
    norm_photo_key,
    plan_paired_focus_jobs,
)
from bird_gallery.gui.theme import apply_window_theme_chrome


@dataclass(slots=True)
class FocusDetectSettings:
    scope: str  # "all" | "selected"
    model_key: str
    raw_mode: str
    sharp_threshold: float
    blur_threshold: float
    action: str = "run"  # "run" | "reclassify_only"


class FocusDetectConfigDialog(QDialog):
    """Manual setup dialog opened before starting a session-only Grid focus detection pass."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        all_paths: list[str],
        selected_paths: list[str],
        data_dir: Path | None,
        has_existing_results: bool = False,
        model_key: str = "yolo11s-seg",
        raw_mode: str = "fast",
        sharp_threshold: float = 60.0,
        blur_threshold: float = 45.0,
    ) -> None:
        super().__init__(parent)
        self._all_paths = list(all_paths)
        self._selected_paths = list(selected_paths)
        self._data_dir = data_dir
        self._has_existing_results = has_existing_results
        self.chosen_settings: FocusDetectSettings | None = None

        self.setWindowTitle("对焦检测参数设置")
        self.setMinimumWidth(470)
        apply_window_theme_chrome(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        lbl_title = QLabel("🎯 双依据对焦检测（本次整理临时生效）")
        lbl_title.setObjectName("CardTitle")
        root.addWidget(lbl_title)

        lbl_note = QLabel(
            "检测结果仅保存在当前会话内存中，用于网格绿/黄/红框筛选与查看页叠加核验，关闭软件后自动清空，不写入数据库。"
            "同目录同名 JPG + RAW 文件将仅检测一张并自动双向绑定结果。"
        )
        lbl_note.setObjectName("MutedHintLabel")
        lbl_note.setWordWrap(True)
        root.addWidget(lbl_note)

        # ---- 1. Scope Card ----
        scope_card = QFrame()
        scope_card.setObjectName("InspectorCard")
        sc_l = QVBoxLayout(scope_card)
        sc_l.setContentsMargins(14, 10, 14, 10)
        sc_l.setSpacing(6)

        lbl_sc = QLabel("检测范围")
        lbl_sc.setObjectName("CardSectionTitle")
        sc_l.addWidget(lbl_sc)

        all_jobs = plan_paired_focus_jobs(self._all_paths, raw_mode=raw_mode)
        sel_jobs = plan_paired_focus_jobs(self._selected_paths, raw_mode=raw_mode)

        self.radio_all = QRadioButton(
            f"当前视图全部照片（{len(self._all_paths)} 张，同名 JPG+RAW 合并后仅测 {len(all_jobs)} 组）"
        )
        self.radio_sel = QRadioButton(
            f"仅当前选中的照片（{len(self._selected_paths)} 张，合并后测 {len(sel_jobs)} 组）"
        )
        self.radio_sel.setEnabled(len(self._selected_paths) > 0)

        self._scope_group = QButtonGroup(self)
        self._scope_group.addButton(self.radio_all, 0)
        self._scope_group.addButton(self.radio_sel, 1)
        if len(self._selected_paths) > 1 and len(self._selected_paths) < len(self._all_paths):
            self.radio_sel.setChecked(True)
        else:
            self.radio_all.setChecked(True)
        sc_l.addWidget(self.radio_all)
        sc_l.addWidget(self.radio_sel)
        root.addWidget(scope_card)

        # ---- 2. Model & RAW Decode Card ----
        model_card = QFrame()
        model_card.setObjectName("InspectorCard")
        mc_l = QVBoxLayout(model_card)
        mc_l.setContentsMargins(14, 10, 14, 10)
        mc_l.setSpacing(8)

        row_m = QHBoxLayout()
        lbl_m = QLabel("鸟主体分割模型：")
        lbl_m.setFixedWidth(108)
        self.combo_model = QComboBox()
        for mk, spec in FOCUS_MODEL_CATALOG.items():
            self.combo_model.addItem(spec["label"], mk)
        idx_m = self.combo_model.findData(model_key)
        self.combo_model.setCurrentIndex(idx_m if idx_m >= 0 else 0)
        self.combo_model.currentIndexChanged.connect(self._refresh_model_status)
        row_m.addWidget(lbl_m)
        row_m.addWidget(self.combo_model, 1)
        mc_l.addLayout(row_m)

        self.lbl_model_state = QLabel("")
        self.lbl_model_state.setObjectName("MutedHintLabel")
        mc_l.addWidget(self.lbl_model_state)

        row_r = QHBoxLayout()
        lbl_r = QLabel("RAW 解码方式：")
        lbl_r.setFixedWidth(108)
        self.combo_raw = QComboBox()
        self.combo_raw.addItem("RAW 极速预览（推荐，自动读取高清内嵌预览）", "fast")
        self.combo_raw.addItem("RAW 精测模式（真实传感器去拜耳像素，较慢）", "accurate")
        idx_r = self.combo_raw.findData(raw_mode)
        self.combo_raw.setCurrentIndex(idx_r if idx_r >= 0 else 0)
        row_r.addWidget(lbl_r)
        row_r.addWidget(self.combo_raw, 1)
        mc_l.addLayout(row_r)
        root.addWidget(model_card)

        # ---- 3. Threshold Sliders Card ----
        thr_card = QFrame()
        thr_card.setObjectName("InspectorCard")
        tc_l = QVBoxLayout(thr_card)
        tc_l.setContentsMargins(14, 10, 14, 10)
        tc_l.setSpacing(6)

        lbl_t = QLabel("合焦 / 临界 / 脱焦 判定阈值")
        lbl_t.setObjectName("CardSectionTitle")
        tc_l.addWidget(lbl_t)

        self.lbl_sharp = QLabel("")
        self.slider_sharp = QSlider(Qt.Orientation.Horizontal)
        self.slider_sharp.setRange(35, 85)
        self.slider_sharp.setValue(int(round(sharp_threshold)))
        self.slider_sharp.valueChanged.connect(self._sync_threshold_labels)
        tc_l.addWidget(self.lbl_sharp)
        tc_l.addWidget(self.slider_sharp)

        self.lbl_blur = QLabel("")
        self.slider_blur = QSlider(Qt.Orientation.Horizontal)
        self.slider_blur.setRange(20, 70)
        self.slider_blur.setValue(int(round(blur_threshold)))
        self.slider_blur.valueChanged.connect(self._sync_threshold_labels)
        tc_l.addWidget(self.lbl_blur)
        tc_l.addWidget(self.slider_blur)

        root.addWidget(thr_card)

        # ---- 4. Footer Buttons ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("SubtleActionBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        if self._has_existing_results:
            btn_reapply = QPushButton("仅应用新阈值（秒重算）")
            btn_reapply.setObjectName("SubtleActionBtn")
            btn_reapply.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_reapply.setToolTip("不重新跑模型，立即按上方新阈值刷新已检测照片的绿/黄/红分类")
            btn_reapply.clicked.connect(lambda: self._accept_with("reclassify_only"))
            btn_row.addWidget(btn_reapply)

        btn_start = QPushButton("▶ 开始检测")
        btn_start.setObjectName("PrimaryButton")
        btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_start.clicked.connect(lambda: self._accept_with("run"))
        btn_row.addWidget(btn_start)

        root.addLayout(btn_row)

        self._refresh_model_status()
        self._sync_threshold_labels()

    def _refresh_model_status(self) -> None:
        mk = str(self.combo_model.currentData() or "yolo11s-seg")
        found = find_existing_focus_model(mk, self._data_dir)
        if found is not None:
            mb = found.stat().st_size / (1024.0 * 1024.0)
            self.lbl_model_state.setText(f"✓ 本地模型已就绪（{found.name} · {mb:.1f} MB，离线秒启动）")
        else:
            self.lbl_model_state.setText("↓ 本地尚未缓存该模型：点击「开始检测」时将自动下载到本地缓存目录")

    def _sync_threshold_labels(self) -> None:
        s_v = self.slider_sharp.value()
        b_v = self.slider_blur.value()
        if b_v > s_v - 4:
            b_v = max(20, s_v - 4)
            self.slider_blur.blockSignals(True)
            self.slider_blur.setValue(b_v)
            self.slider_blur.blockSignals(False)
        self.lbl_sharp.setText(f"🟢 绿框合焦阈值：鸟体锐度 ≥ {s_v}（{b_v}～{s_v - 1} 为 🟡 黄框临界）")
        self.lbl_blur.setText(f"🔴 红框脱焦阈值：鸟体锐度 < {b_v}（或触发前景树枝/背景抢焦）")

    def _accept_with(self, action: str) -> None:
        self.chosen_settings = FocusDetectSettings(
            scope="selected" if self.radio_sel.isChecked() else "all",
            model_key=str(self.combo_model.currentData() or "yolo11s-seg"),
            raw_mode=str(self.combo_raw.currentData() or "fast"),
            sharp_threshold=float(self.slider_sharp.value()),
            blur_threshold=float(self.slider_blur.value()),
            action=action,
        )
        self.accept()


class FocusBatchDetectWorker(QThread):
    """Background worker running paired RAW+JPG focus evaluation without blocking the UI thread."""

    progress = Signal(int, int, str)        # done_groups, total_groups, current_name
    status_text = Signal(str)
    pair_ready = Signal(object)             # dict[norm_key, FocusEvalResult]
    finished_run = Signal(int, float, bool) # total_bound_photos, elapsed_s, cancelled
    failed = Signal(str)

    def __init__(
        self,
        jobs: list[PairedFocusJob],
        *,
        model_key: str,
        raw_mode: str,
        sharp_threshold: float,
        blur_threshold: float,
        data_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._jobs = list(jobs)
        self._model_key = model_key
        self._raw_mode = raw_mode
        self._sharp_threshold = float(sharp_threshold)
        self._blur_threshold = float(blur_threshold)
        self._data_dir = data_dir
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        t0 = time.perf_counter()
        bound_total = 0
        cancelled = False
        try:
            eng = FocusDetectionEngine(
                self._model_key,
                data_dir=self._data_dir,
                sharp_threshold=self._sharp_threshold,
                blur_threshold=self._blur_threshold,
                raw_mode=self._raw_mode,
            )
            self.status_text.emit("正在加载鸟主体分割模型…")
            eng.ensure_detector(
                on_progress=lambda d, t: self.status_text.emit(
                    f"下载对焦模型：{d / 1048576:.1f} / {t / 1048576:.1f} MB"
                    if t > 0
                    else f"下载对焦模型：{d / 1048576:.1f} MB"
                ),
                should_cancel=self._cancel.is_set,
            )

            total = len(self._jobs)
            for idx, job in enumerate(self._jobs, start=1):
                if self._cancel.is_set():
                    cancelled = True
                    break
                pname = Path(job.primary_path).name
                self.progress.emit(idx - 1, total, pname)
                res = eng.evaluate_photo(
                    job.primary_path,
                    af_fallback_path=job.af_fallback_path,
                    raw_mode=self._raw_mode,
                )
                mapping: dict[str, FocusEvalResult] = {}
                for bp in job.bound_paths:
                    bound_res = bind_result_to_path(res, bp)
                    mapping[norm_photo_key(bp)] = bound_res
                    bound_total += 1
                self.pair_ready.emit(mapping)
                self.progress.emit(idx, total, pname)
        except Exception as exc:
            if not self._cancel.is_set():
                self.failed.emit(str(exc))
            else:
                cancelled = True
        finally:
            self.finished_run.emit(bound_total, round(time.perf_counter() - t0, 2), cancelled)
