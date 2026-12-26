"""Standalone Interactive Bird Focus Detection Demo (双依据对焦检测演示).

Usage:
    python scripts/run_focus_detect_demo.py [optional_folder_or_image_path]
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(ROOT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "src"))

from focus_eval_engine import (
    IMAGE_EXTENSIONS,
    MODEL_CATALOG,
    RAW_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    FocusDetectionEngine,
    FocusEvalResult,
    _load_rgb_for_eval,
    reclassify_result,
)

# Dark Nordic Studio palette consistent with BirdGalleryStudio
DARK_QSS = """
QMainWindow, QWidget {
    background-color: #11161A;
    color: #E6EDF3;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#TopBar, QFrame#KpiBar, QFrame#PanelCard {
    background-color: #171E24;
    border: 1px solid #26313B;
    border-radius: 10px;
}
QFrame#VerdictCard {
    background-color: #1C252C;
    border: 1px solid #2E3C47;
    border-radius: 10px;
}
QPushButton {
    background-color: #212B33;
    color: #E6EDF3;
    border: 1px solid #32414E;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #2A3742;
    border-color: #466075;
}
QPushButton:disabled {
    color: #6B7B8A;
    background-color: #182026;
    border-color: #222C34;
}
QPushButton#PrimaryBtn {
    background-color: #2B8A6E;
    color: #FFFFFF;
    border: 1px solid #34A383;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #339D7E;
}
QPushButton#StopBtn {
    background-color: #8C333B;
    color: #FFFFFF;
    border: 1px solid #B0434C;
}
QPushButton#FilterPill {
    background-color: #1B232A;
    border: 1px solid #2A3640;
    border-radius: 14px;
    padding: 4px 10px;
    font-size: 12px;
}
QPushButton#FilterPill:checked {
    background-color: #23493E;
    border-color: #34D399;
    color: #D8FFF0;
    font-weight: 600;
}
QComboBox {
    background-color: #1B232A;
    color: #E6EDF3;
    border: 1px solid #303F4B;
    border-radius: 6px;
    padding: 5px 10px;
    min-height: 22px;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}
QComboBox QAbstractItemView {
    background-color: #1A2229;
    color: #E6EDF3;
    border: 1px solid #354756;
    selection-background-color: #2B8A6E;
}
QListWidget {
    background-color: #13191E;
    border: 1px solid #232E37;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}
QListWidget::item {
    padding: 7px 8px;
    border-radius: 6px;
    margin: 1px 0px;
}
QListWidget::item:hover {
    background-color: #1E2830;
}
QListWidget::item:selected {
    background-color: #214037;
    border: 1px solid #34D399;
    color: #F4FFF9;
}
QProgressBar {
    background-color: #101519;
    border: 1px solid #27343F;
    border-radius: 5px;
    text-align: center;
    height: 10px;
    font-size: 10px;
}
QProgressBar::chunk {
    background-color: #34D399;
    border-radius: 4px;
}
QCheckBox {
    spacing: 6px;
    color: #CFD8E3;
    font-size: 12px;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #27333D;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
    background: #34D399;
}
QLabel#Muted {
    color: #8A9AA9;
    font-size: 12px;
}
QLabel#SectionTitle {
    color: #D7E3EE;
    font-weight: 700;
    font-size: 13px;
}
"""

VERDICT_COLORS = {
    "sharp": "#34D399",
    "marginal": "#FBBF24",
    "out_of_focus": "#F87171",
    "no_bird": "#94A3B8",
    "error": "#F43F5E",
}

VERDICT_EMOJI = {
    "sharp": "●",
    "marginal": "●",
    "out_of_focus": "●",
    "no_bird": "○",
    "error": "×",
}


def _rgb_to_qpixmap(rgb) -> QPixmap:
    h, w = rgb.shape[:2]
    qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class BatchFocusWorker(QObject):
    """Background worker evaluating a list of photos sequentially (keeps UI 100% responsive)."""

    progress = Signal(int, int, str)  # done, total, current_name
    photo_done = Signal(object)       # FocusEvalResult
    status_text = Signal(str)
    finished = Signal()

    def __init__(
        self,
        paths: list[Path],
        *,
        model_key: str,
        raw_mode: str,
        sharp_thresh: float,
        blur_thresh: float,
    ) -> None:
        super().__init__()
        self._paths = paths
        self._model_key = model_key
        self._raw_mode = raw_mode
        self._sharp_thresh = sharp_thresh
        self._blur_thresh = blur_thresh
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            eng = FocusDetectionEngine(
                self._model_key,
                sharp_threshold=self._sharp_thresh,
                blur_threshold=self._blur_thresh,
                raw_mode=self._raw_mode,
            )
            self.status_text.emit(f"正在加载 {MODEL_CATALOG[self._model_key]['label']}...")
            eng.ensure_detector(
                on_progress=lambda d, t: self.status_text.emit(
                    f"首次下载模型中：{d/1024/1024:.1f} / {t/1024/1024:.1f} MB" if t else f"下载中 {d/1024/1024:.1f} MB"
                )
            )
            total = len(self._paths)
            for idx, p in enumerate(self._paths, start=1):
                if self._cancel.is_set():
                    self.status_text.emit(f"已中止（已完成 {idx - 1}/{total} 张）")
                    break
                self.progress.emit(idx - 1, total, p.name)
                res = eng.evaluate_photo(p, raw_mode=self._raw_mode)
                self.photo_done.emit(res)
                self.progress.emit(idx, total, p.name)
        except Exception as exc:
            self.status_text.emit(f"检测出错：{exc}")
        finally:
            self.finished.emit()


class FocusOverlayCanvas(QWidget):
    """Interactive zoomable photo viewer with bird mask contour, bbox, camera AF box, and peak-sharp patch."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(460, 360)
        self._pixmap: QPixmap | None = None
        self._result: FocusEvalResult | None = None
        self._zoom: float = 1.0  # 1.0 = fit to canvas
        self._pan: QPointF = QPointF(0.0, 0.0)
        self._dragging = False
        self._drag_start = QPointF()

        self.show_mask = True
        self.show_bbox = True
        self.show_af = True
        self.show_peak = True

    def set_photo(self, pixmap: QPixmap | None, result: FocusEvalResult | None) -> None:
        self._pixmap = pixmap
        self._result = result
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self.update()

    def set_overlays(self, *, mask: bool, bbox: bool, af: bool, peak: bool) -> None:
        self.show_mask = mask
        self.show_bbox = bbox
        self.show_af = af
        self.show_peak = peak
        self.update()

    def reset_view(self) -> None:
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self.update()

    def zoom_to_bird(self) -> None:
        if self._pixmap is None or self._result is None or self._result.primary_bird is None:
            return
        bx1, by1, bx2, by2 = self._result.primary_bird.bbox_norm
        bw = max(0.05, bx2 - bx1)
        bh = max(0.05, by2 - by1)
        fit_r = self._fit_rect()
        if fit_r.isEmpty():
            return
        target_z = min(6.0, max(1.6, 0.65 / max(bw, bh)))
        self._zoom = target_z
        cx_n = (bx1 + bx2) * 0.5 - 0.5
        cy_n = (by1 + by2) * 0.5 - 0.5
        self._pan = QPointF(-cx_n * fit_r.width() * self._zoom, -cy_n * fit_r.height() * self._zoom)
        self.update()

    def _fit_rect(self) -> QRectF:
        if self._pixmap is None or self._pixmap.isNull():
            return QRectF()
        pw, ph = float(self._pixmap.width()), float(self._pixmap.height())
        vw, vh = max(1.0, float(self.width()) - 24.0), max(1.0, float(self.height()) - 24.0)
        sc = min(vw / pw, vh / ph)
        dw, dh = pw * sc, ph * sc
        return QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)

    def _display_rect(self) -> QRectF:
        fr = self._fit_rect()
        if fr.isEmpty():
            return fr
        dw = fr.width() * self._zoom
        dh = fr.height() * self._zoom
        cx = self.width() * 0.5 + self._pan.x()
        cy = self.height() * 0.5 + self._pan.y()
        return QRectF(cx - dw * 0.5, cy - dh * 0.5, dw, dh)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if self._pixmap is None:
            return
        delta = event.angleDelta().y()
        factor = 1.18 if delta > 0 else 1.0 / 1.18
        new_z = max(1.0, min(10.0, self._zoom * factor))
        if new_z <= 1.01:
            self._zoom = 1.0
            self._pan = QPointF(0.0, 0.0)
        else:
            pos = event.position()
            center = QPointF(self.width() * 0.5, self.height() * 0.5)
            rel = pos - center - self._pan
            ratio = new_z / self._zoom
            self._pan = pos - center - rel * ratio
            self._zoom = new_z
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._zoom > 1.01:
            self._dragging = True
            self._drag_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            diff = event.position() - self._drag_start
            self._drag_start = event.position()
            self._pan += diff
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._dragging = False
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self._zoom > 1.05:
            self.reset_view()
        else:
            self.zoom_to_bird()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#0C1014"))

        if self._pixmap is None or self._pixmap.isNull():
            p.setPen(QColor("#6E7E8D"))
            f = QFont(self.font())
            f.setPointSize(11)
            p.setFont(f)
            p.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "点击左上角「选择文件夹 / 照片」，或直接把鸟照文件夹拖入窗口\n支持 Sony .ARW / Canon .CR3 / Nikon .NEF / Fuji .RAF / JPG",
            )
            p.end()
            return

        dr = self._display_rect()
        p.drawPixmap(dr, self._pixmap, QRectF(0, 0, self._pixmap.width(), self._pixmap.height()))

        res = self._result
        if res is not None:
            # 1. Bird segmentation contour mask
            if self.show_mask and res.primary_bird and len(res.primary_bird.contour_norm) >= 3:
                poly = QPolygonF(
                    [QPointF(dr.x() + x * dr.width(), dr.y() + y * dr.height()) for x, y in res.primary_bird.contour_norm]
                )
                path = QPainterPath()
                path.addPolygon(poly)
                path.closeSubpath()
                c_ver = QColor(VERDICT_COLORS.get(res.verdict, "#34D399"))
                fill_c = QColor(c_ver)
                fill_c.setAlpha(28)
                p.fillPath(path, fill_c)
                edge_c = QColor(c_ver)
                edge_c.setAlpha(210)
                p.setPen(QPen(edge_c, 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)

            # 2. Bird detection bboxes (all birds; primary highlighted)
            if self.show_bbox and res.all_birds:
                for b in res.all_birds:
                    is_pri = b is res.primary_bird
                    x1, y1, x2, y2 = b.bbox_norm
                    br = QRectF(
                        dr.x() + x1 * dr.width(),
                        dr.y() + y1 * dr.height(),
                        (x2 - x1) * dr.width(),
                        (y2 - y1) * dr.height(),
                    )
                    pen_c = QColor("#38BDF8" if is_pri else "#94A3B8")
                    pen_c.setAlpha(210 if is_pri else 120)
                    pen = QPen(pen_c, 1.6 if is_pri else 1.1, Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(br)

                    if is_pri:
                        lbl = f"鸟主体 {b.detect_conf*100:.0f}% · 锐度 {b.sharpness_score:.1f}"
                        f = QFont(self.font())
                        f.setPixelSize(11)
                        f.setBold(True)
                        p.setFont(f)
                        fm = p.fontMetrics()
                        tw = fm.horizontalAdvance(lbl) + 12
                        th = fm.height() + 6
                        ly = max(dr.y() + 4, br.y() - th - 4)
                        tag_r = QRectF(br.x(), ly, tw, th)
                        p.fillRect(tag_r, QColor(12, 20, 26, 205))
                        p.setPen(QColor("#E2F5FF"))
                        p.drawText(tag_r, Qt.AlignmentFlag.AlignCenter, lbl)

            # 3. Peak sharpest sub-region highlight (amber corner brackets)
            if self.show_peak and res.primary_bird and res.primary_bird.peak_patch_norm:
                px1, py1, px2, py2 = res.primary_bird.peak_patch_norm
                pr = QRectF(
                    dr.x() + px1 * dr.width(),
                    dr.y() + py1 * dr.height(),
                    (px2 - px1) * dr.width(),
                    (py2 - py1) * dr.height(),
                )
                p.setPen(QPen(QColor("#FBBF24"), 2.0))
                cl = max(6.0, min(14.0, min(pr.width(), pr.height()) * 0.25))
                # Draw 4 clean brackets
                for sx, sy, dx, dy in (
                    (pr.left(), pr.top(), 1, 1),
                    (pr.right(), pr.top(), -1, 1),
                    (pr.left(), pr.bottom(), 1, -1),
                    (pr.right(), pr.bottom(), -1, -1),
                ):
                    p.drawLine(QPointF(sx, sy), QPointF(sx + dx * cl, sy))
                    p.drawLine(QPointF(sx, sy), QPointF(sx, sy + dy * cl))

            # 4. Camera AF Focus Point box (crisp Sony-style micro reticle or native box)
            if self.show_af and res.af_info and res.af_info.boxes:
                for af_b in res.af_info.boxes:
                    cx = dr.x() + af_b.nx * dr.width()
                    cy = dr.y() + af_b.ny * dr.height()
                    bw = max(16.0, af_b.nw * dr.width())
                    bh = max(16.0, af_b.nh * dr.height())
                    # Keep Sony/Bird-Eye micro box sleek if raw AF box is tiny
                    bw = min(bw, max(26.0, dr.width() * 0.045))
                    bh = min(bh, max(26.0, dr.height() * 0.045))
                    ar = QRectF(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
                    af_col = QColor("#EF4444" if res.focus_stolen else ("#22C55E" if res.af_status == "hit_mask" else "#F59E0B"))
                    p.setPen(QPen(QColor(0, 0, 0, 190), 3.4))
                    p.drawRect(ar)
                    p.setPen(QPen(af_col, 1.8))
                    p.drawRect(ar)
                    # Tiny center crosshair
                    p.drawLine(QPointF(cx - 3.5, cy), QPointF(cx + 3.5, cy))
                    p.drawLine(QPointF(cx, cy - 3.5), QPointF(cx, cy + 3.5))

        # Bottom-right zoom badge
        if self._zoom > 1.02:
            z_txt = f"{self._zoom:.1f}x（双击复位）"
            p.fillRect(QRectF(self.width() - 122, self.height() - 30, 110, 22), QColor(12, 18, 22, 195))
            p.setPen(QColor("#CBD5E1"))
            p.drawText(QRectF(self.width() - 122, self.height() - 30, 110, 22), Qt.AlignmentFlag.AlignCenter, z_txt)

        p.end()


class CropLoupeWidget(QWidget):
    """True 1:1 native-pixel inspector crop widget (switchable between Bird Peak vs Camera AF Point)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(210)
        self._pm: QPixmap | None = None
        self._caption: str = "1:1 实拍细节放大窗"

    def set_crop(self, pm: QPixmap | None, caption: str) -> None:
        self._pm = pm
        self._caption = caption
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(r, 8, 8)
        p.fillPath(clip, QColor("#0B0F13"))
        p.setClipPath(clip)

        if self._pm is not None and not self._pm.isNull():
            # Draw true 1:1 centered pixels without downscaling blur!
            pw, ph = self._pm.width(), self._pm.height()
            sx = max(0, (pw - self.width()) // 2)
            sy = max(0, (ph - self.height()) // 2)
            sw = min(pw, self.width())
            sh = min(ph, self.height())
            dx = (self.width() - sw) // 2
            dy = (self.height() - sh) // 2
            p.drawPixmap(dx, dy, self._pm, sx, sy, sw, sh)
        else:
            p.setPen(QColor("#6E7E8D"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "选中已检测照片查看 1:1 鸟体细节")

        # Bottom translucent caption bar
        bar = QRectF(0, self.height() - 24, self.width(), 24)
        p.fillRect(bar, QColor(10, 15, 20, 195))
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        p.setPen(QColor("#D8E6F2"))
        p.drawText(bar.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._caption)

        p.setClipping(False)
        p.setPen(QPen(QColor("#2B3844"), 1.0))
        p.drawPath(clip)
        p.end()


class FocusDemoWindow(QMainWindow):
    def __init__(self, initial_target: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("鸟羽集 · 双依据对焦检测 Demo（鸟体分割锐度 + 相机对焦点校验）")
        self.resize(1380, 860)
        self.setAcceptDrops(True)

        self._all_paths: list[Path] = []
        self._results_by_path: dict[str, FocusEvalResult] = {}
        self._current_rgb = None
        self._current_path: str = ""
        self._loupe_mode: str = "bird"  # "bird" | "af"
        self._active_filter: str = "all"

        self._worker_thread: QThread | None = None
        self._worker: BatchFocusWorker | None = None

        self._build_ui()
        if initial_target is not None and initial_target.exists():
            self._load_target_paths([initial_target], auto_start=True)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ---- 1. Top Control Bar ----
        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(12, 9, 12, 9)
        tl.setSpacing(8)

        self.btn_open_dir = QPushButton("📁 打开文件夹")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir.clicked.connect(self._choose_folder)
        tl.addWidget(self.btn_open_dir)

        self.btn_open_files = QPushButton("🖼 选择照片")
        self.btn_open_files.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_files.clicked.connect(self._choose_files)
        tl.addWidget(self.btn_open_files)

        self.combo_ext = QComboBox()
        self.combo_ext.addItem("智能去重 (JPG+RAW 同名只测一次)", "dedup")
        self.combo_ext.addItem("仅 JPG/PNG", "jpg")
        self.combo_ext.addItem("仅 RAW (.ARW/.CR3/.NEF…)", "raw")
        self.combo_ext.addItem("全部文件 (不去重)", "all")
        tl.addWidget(self.combo_ext)

        self.combo_model = QComboBox()
        for mk, spec in MODEL_CATALOG.items():
            self.combo_model.addItem(spec["label"], mk)
        self.combo_model.setCurrentIndex(1)  # Default: yolo11s-seg (high recall on small/occluded birds)
        tl.addWidget(self.combo_model)

        self.combo_raw_mode = QComboBox()
        self.combo_raw_mode.addItem("RAW 极速预览 (推荐)", "fast")
        self.combo_raw_mode.addItem("RAW 精测 (真实马赛克像素)", "accurate")
        tl.addWidget(self.combo_raw_mode)

        tl.addStretch(1)

        self.btn_start = QPushButton("▶ 开始对焦检测")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self._start_batch)
        tl.addWidget(self.btn_start)

        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.setObjectName("StopBtn")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop_batch)
        tl.addWidget(self.btn_stop)

        root.addWidget(top)

        # ---- 2. Live KPI & Success-Rate Bar ----
        kpi = QFrame()
        kpi.setObjectName("KpiBar")
        kl = QHBoxLayout(kpi)
        kl.setContentsMargins(14, 8, 14, 8)
        kl.setSpacing(14)

        self.lbl_rate = QLabel("合焦成功率：--")
        f_rate = QFont(self.font())
        f_rate.setPointSize(12)
        f_rate.setBold(True)
        self.lbl_rate.setFont(f_rate)
        self.lbl_rate.setStyleSheet("color: #34D399;")
        kl.addWidget(self.lbl_rate)

        self.lbl_counts = QLabel("已检测 0 / 0 张 · 🟢 合焦 0 · 🟡 临界 0 · 🔴 脱焦 0 · ⚪ 无鸟 0")
        kl.addWidget(self.lbl_counts)

        self.lbl_af_stats = QLabel("对焦点命中率：--")
        self.lbl_af_stats.setObjectName("Muted")
        kl.addWidget(self.lbl_af_stats)

        kl.addStretch(1)

        self.lbl_status = QLabel("就绪（可拖入照片或文件夹开始测试）")
        self.lbl_status.setObjectName("Muted")
        kl.addWidget(self.lbl_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(160)
        self.progress_bar.setValue(0)
        kl.addWidget(self.progress_bar)

        root.addWidget(kpi)

        # ---- 3. Main 3-Column Splitter ----
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        # Left column: Filters + Sort + Photo List
        left = QFrame()
        left.setObjectName("PanelCard")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(8)

        frow = QHBoxLayout()
        frow.setSpacing(4)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        for fid, (fkey, label) in enumerate(
            [("all", "全部"), ("sharp", "🟢合焦"), ("marginal", "🟡临界"), ("out_of_focus", "🔴脱焦"), ("no_bird", "⚪无鸟")]
        ):
            btn = QPushButton(label)
            btn.setObjectName("FilterPill")
            btn.setCheckable(True)
            btn.setProperty("fkey", fkey)
            if fid == 0:
                btn.setChecked(True)
            self._filter_group.addButton(btn, fid)
            frow.addWidget(btn)
        self._filter_group.buttonClicked.connect(self._on_filter_changed)
        ll.addLayout(frow)

        srow = QHBoxLayout()
        lbl_s = QLabel("排序：")
        lbl_s.setObjectName("Muted")
        self.combo_sort = QComboBox()
        self.combo_sort.addItem("按文件名", "name")
        self.combo_sort.addItem("鸟体锐度：高 → 低", "sharp_desc")
        self.combo_sort.addItem("鸟体锐度：低 → 高", "sharp_asc")
        self.combo_sort.currentIndexChanged.connect(self._rebuild_list)
        srow.addWidget(lbl_s)
        srow.addWidget(self.combo_sort, 1)
        ll.addLayout(srow)

        self.photo_list = QListWidget()
        self.photo_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.photo_list.currentItemChanged.connect(self._on_list_selection_changed)
        ll.addWidget(self.photo_list, 1)

        split.addWidget(left)

        # Center column: Main Overlay Canvas + Layer toggles
        center = QFrame()
        center.setObjectName("PanelCard")
        cl = QVBoxLayout(center)
        cl.setContentsMargins(10, 10, 10, 10)
        cl.setSpacing(8)

        ov_row = QHBoxLayout()
        ov_row.setSpacing(12)
        self.chk_mask = QCheckBox("鸟体轮廓 Mask")
        self.chk_mask.setChecked(True)
        self.chk_bbox = QCheckBox("鸟体框")
        self.chk_bbox.setChecked(True)
        self.chk_af = QCheckBox("相机对焦点")
        self.chk_af.setChecked(True)
        self.chk_peak = QCheckBox("最锐热区")
        self.chk_peak.setChecked(True)
        for cb in (self.chk_mask, self.chk_bbox, self.chk_af, self.chk_peak):
            cb.toggled.connect(self._sync_overlay_flags)
            ov_row.addWidget(cb)
        ov_row.addStretch(1)

        btn_zoom_bird = QPushButton("🔍 聚焦鸟体")
        btn_zoom_bird.clicked.connect(lambda: self.canvas.zoom_to_bird())
        btn_reset_zoom = QPushButton("适配全图")
        btn_reset_zoom.clicked.connect(lambda: self.canvas.reset_view())
        ov_row.addWidget(btn_zoom_bird)
        ov_row.addWidget(btn_reset_zoom)
        cl.addLayout(ov_row)

        self.canvas = FocusOverlayCanvas()
        cl.addWidget(self.canvas, 1)

        split.addWidget(center)

        # Right column: 1:1 Crop Loupe + Dual-Evidence Report + Live Threshold Sliders
        right = QFrame()
        right.setObjectName("PanelCard")
        right.setMinimumWidth(330)
        right.setMaximumWidth(390)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.setSpacing(10)

        # 1:1 Loupe header + toggle
        lhdr = QHBoxLayout()
        lbl_l = QLabel("1:1 原图细节核验")
        lbl_l.setObjectName("SectionTitle")
        lhdr.addWidget(lbl_l)
        lhdr.addStretch(1)
        self.btn_loupe_bird = QPushButton("看鸟体")
        self.btn_loupe_bird.setObjectName("FilterPill")
        self.btn_loupe_bird.setCheckable(True)
        self.btn_loupe_bird.setChecked(True)
        self.btn_loupe_af = QPushButton("看对焦点")
        self.btn_loupe_af.setObjectName("FilterPill")
        self.btn_loupe_af.setCheckable(True)
        self._loupe_group = QButtonGroup(self)
        self._loupe_group.addButton(self.btn_loupe_bird, 0)
        self._loupe_group.addButton(self.btn_loupe_af, 1)
        self._loupe_group.idClicked.connect(self._on_loupe_mode_changed)
        lhdr.addWidget(self.btn_loupe_bird)
        lhdr.addWidget(self.btn_loupe_af)
        rl.addLayout(lhdr)

        self.loupe = CropLoupeWidget()
        rl.addWidget(self.loupe)

        # Verdict summary card
        vcard = QFrame()
        vcard.setObjectName("VerdictCard")
        vl = QVBoxLayout(vcard)
        vl.setContentsMargins(12, 10, 12, 10)
        vl.setSpacing(6)

        self.lbl_verdict_badge = QLabel("等待检测")
        fv = QFont(self.font())
        fv.setPointSize(14)
        fv.setBold(True)
        self.lbl_verdict_badge.setFont(fv)
        vl.addWidget(self.lbl_verdict_badge)

        self.lbl_verdict_reason = QLabel("选择照片并点击「开始对焦检测」即可查看双依据分析。")
        self.lbl_verdict_reason.setWordWrap(True)
        self.lbl_verdict_reason.setStyleSheet("color: #C2D1DF; font-size: 12px;")
        vl.addWidget(self.lbl_verdict_reason)
        rl.addWidget(vcard)

        # Evidence 1 & 2 Details
        lbl_ev = QLabel("双依据诊断明细")
        lbl_ev.setObjectName("SectionTitle")
        rl.addWidget(lbl_ev)

        self.lbl_ev_bird = QLabel("依据 1 · 鸟体 1:1 锐度：--")
        self.lbl_ev_bird.setWordWrap(True)
        self.lbl_ev_af = QLabel("依据 2 · 相机对焦点：--")
        self.lbl_ev_af.setWordWrap(True)
        self.lbl_ev_exif = QLabel("拍摄参数：--")
        self.lbl_ev_exif.setObjectName("Muted")
        self.lbl_ev_exif.setWordWrap(True)
        rl.addWidget(self.lbl_ev_bird)
        rl.addWidget(self.lbl_ev_af)
        rl.addWidget(self.lbl_ev_exif)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #283440;")
        rl.addWidget(sep)

        # Live Sensitivity Sliders (instant re-verdict!)
        lbl_thr = QLabel("判定阈值实时校准（拖动即刻生效，无需重跑）")
        lbl_thr.setObjectName("SectionTitle")
        rl.addWidget(lbl_thr)

        self.lbl_sharp_thr = QLabel("合焦阈值（≥ 60 判为合焦）")
        self.lbl_sharp_thr.setObjectName("Muted")
        self.slider_sharp = QSlider(Qt.Orientation.Horizontal)
        self.slider_sharp.setRange(35, 85)
        self.slider_sharp.setValue(60)
        self.slider_sharp.valueChanged.connect(self._on_thresholds_changed)
        rl.addWidget(self.lbl_sharp_thr)
        rl.addWidget(self.slider_sharp)

        self.lbl_blur_thr = QLabel("脱焦阈值（< 45 判为脱焦）")
        self.lbl_blur_thr.setObjectName("Muted")
        self.slider_blur = QSlider(Qt.Orientation.Horizontal)
        self.slider_blur.setRange(20, 70)
        self.slider_blur.setValue(45)
        self.slider_blur.valueChanged.connect(self._on_thresholds_changed)
        rl.addWidget(self.lbl_blur_thr)
        rl.addWidget(self.slider_blur)

        rl.addStretch(1)
        split.addWidget(right)
        split.setSizes([310, 720, 350])
        root.addWidget(split, 1)

    # ---------------- Drag & Drop / File Selection ----------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
        if paths:
            self._load_target_paths(paths, auto_start=True)

    def _choose_folder(self) -> None:
        start_dir = r"h:\12360330" if Path(r"h:\12360330").is_dir() else str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "选择包含鸟照的文件夹", start_dir)
        if d:
            self._load_target_paths([Path(d)], auto_start=True)

    def _choose_files(self) -> None:
        start_dir = r"h:\12360330" if Path(r"h:\12360330").is_dir() else str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择鸟照文件",
            start_dir,
            "图片与 RAW (*.jpg *.jpeg *.png *.arw *.cr3 *.cr2 *.nef *.raf *.dng *.orf *.rw2);;所有文件 (*.*)",
        )
        if files:
            self._load_target_paths([Path(f) for f in files], auto_start=True)

    def _collect_filtered_paths(self, inputs: list[Path]) -> list[Path]:
        mode = str(self.combo_ext.currentData() or "dedup")
        raw_list: list[Path] = []
        for inp in inputs:
            if inp.is_dir():
                for f in sorted(inp.iterdir()):
                    if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS:
                        raw_list.append(f)
            elif inp.is_file() and inp.suffix.lower() in SUPPORTED_EXTENSIONS:
                raw_list.append(inp)

        if mode == "jpg":
            return [p for p in raw_list if p.suffix.lower() in IMAGE_EXTENSIONS]
        if mode == "raw":
            return [p for p in raw_list if p.suffix.lower() in RAW_EXTENSIONS]
        if mode == "dedup":
            # Prefer JPG when both DSC08702.JPG and DSC08702.ARW exist in the same folder
            by_stem: dict[tuple[Path, str], Path] = {}
            for p in raw_list:
                key = (p.parent, p.stem.lower())
                cur = by_stem.get(key)
                if cur is None:
                    by_stem[key] = p
                elif cur.suffix.lower() in RAW_EXTENSIONS and p.suffix.lower() in IMAGE_EXTENSIONS:
                    by_stem[key] = p
            return sorted(by_stem.values(), key=lambda x: x.name.lower())
        return raw_list

    def _load_target_paths(self, inputs: list[Path], *, auto_start: bool = False) -> None:
        self._stop_batch()
        self._all_paths = self._collect_filtered_paths(inputs)
        self._results_by_path.clear()
        self._current_rgb = None
        self._current_path = ""
        self.canvas.set_photo(None, None)
        self.loupe.set_crop(None, "1:1 实拍细节放大窗")
        self._rebuild_list()
        self._update_kpis()
        if not self._all_paths:
            self.lbl_status.setText("所选路径未找到支持的 JPG/RAW 照片")
            return
        self.lbl_status.setText(f"已加载 {len(self._all_paths)} 张照片")
        if auto_start:
            self._start_batch()

    # ---------------- Batch Worker Lifecycle ----------------

    def _start_batch(self) -> None:
        if not self._all_paths:
            self._choose_folder()
            return
        self._stop_batch()
        self._results_by_path.clear()
        self._rebuild_list()
        self._update_kpis()

        self.btn_start.setEnabled(False)
        self.btn_stop.setVisible(True)
        self.progress_bar.setMaximum(max(1, len(self._all_paths)))
        self.progress_bar.setValue(0)

        mkey = str(self.combo_model.currentData() or "yolo11s-seg")
        rmode = str(self.combo_raw_mode.currentData() or "fast")
        s_thr = float(self.slider_sharp.value())
        b_thr = float(min(s_thr - 4, self.slider_blur.value()))

        self._worker_thread = QThread(self)
        self._worker = BatchFocusWorker(
            list(self._all_paths),
            model_key=mkey,
            raw_mode=rmode,
            sharp_thresh=s_thr,
            blur_thresh=b_thr,
        )
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.photo_done.connect(self._on_photo_done)
        self._worker.status_text.connect(self.lbl_status.setText)
        self._worker.finished.connect(self._on_batch_finished)
        self._worker_thread.start()

    def _stop_batch(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
        if self._worker_thread is not None and self._worker_thread.isRunning():
            self._worker_thread.quit()
            self._worker_thread.wait(3000)
        self._worker_thread = None
        self._worker = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setVisible(False)

    def _on_progress(self, done: int, total: int, fname: str) -> None:
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(done)
        if done < total:
            self.lbl_status.setText(f"正在检测 ({done + 1}/{total})：{fname}")

    def _on_photo_done(self, res: FocusEvalResult) -> None:
        self._results_by_path[res.file_path] = res
        self._update_kpis()
        self._rebuild_list(preserve_selection=True)
        # Auto-select first evaluated photo so canvas lights up right away
        if self.photo_list.currentRow() < 0 and self.photo_list.count() > 0:
            self.photo_list.setCurrentRow(0)
        elif res.file_path == self._current_path:
            self._show_photo(Path(res.file_path))

    def _on_batch_finished(self) -> None:
        if self._worker_thread is not None:
            self._worker_thread.quit()
            self._worker_thread.wait(2000)
        self._worker_thread = None
        self._worker = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setVisible(False)
        done_n = len(self._results_by_path)
        if done_n > 0:
            avg_ms = sum(r.elapsed_ms for r in self._results_by_path.values()) / done_n
            self.lbl_status.setText(f"检测完成：{done_n} 张，平均 {avg_ms:.0f} ms/张")

    # ---------------- Live Thresholds, Filtering & Display ----------------

    def _on_thresholds_changed(self) -> None:
        s_v = self.slider_sharp.value()
        b_v = self.slider_blur.value()
        if b_v > s_v - 4:
            b_v = max(20, s_v - 4)
            self.slider_blur.blockSignals(True)
            self.slider_blur.setValue(b_v)
            self.slider_blur.blockSignals(False)
        self.lbl_sharp_thr.setText(f"合焦阈值（≥ {s_v} 判为合焦）")
        self.lbl_blur_thr.setText(f"脱焦阈值（< {b_v} 判为脱焦）")

        for r in self._results_by_path.values():
            reclassify_result(r, sharp_threshold=float(s_v), blur_threshold=float(b_v))

        self._update_kpis()
        self._rebuild_list(preserve_selection=True)
        if self._current_path and self._current_path in self._results_by_path:
            self._update_inspector(self._results_by_path[self._current_path])
            self.canvas.update()

    def _on_filter_changed(self, btn) -> None:
        self._active_filter = str(btn.property("fkey") or "all")
        self._rebuild_list(preserve_selection=True)

    def _update_kpis(self) -> None:
        results = list(self._results_by_path.values())
        n_sharp = sum(1 for r in results if r.verdict == "sharp")
        n_marg = sum(1 for r in results if r.verdict == "marginal")
        n_oof = sum(1 for r in results if r.verdict == "out_of_focus")
        n_nobird = sum(1 for r in results if r.verdict == "no_bird")
        n_with_bird = n_sharp + n_marg + n_oof

        if n_with_bird > 0:
            rate = (n_sharp / n_with_bird) * 100.0
            self.lbl_rate.setText(f"合焦成功率：{rate:.1f}%")
        else:
            self.lbl_rate.setText("合焦成功率：--")

        self.lbl_counts.setText(
            f"已检 {len(results)} / {len(self._all_paths)} 张  ·  "
            f"🟢 合焦 {n_sharp}  ·  🟡 临界 {n_marg}  ·  🔴 脱焦 {n_oof}  ·  ⚪ 无鸟 {n_nobird}"
        )

        af_bird = [r for r in results if r.primary_bird is not None and r.af_status != "no_af"]
        if af_bird:
            n_hit = sum(1 for r in af_bird if r.af_status == "hit_mask")
            n_stolen = sum(1 for r in af_bird if r.focus_stolen)
            hit_pct = n_hit / len(af_bird) * 100.0
            self.lbl_af_stats.setText(
                f"对焦点命中鸟体：{n_hit}/{len(af_bird)} ({hit_pct:.0f}%)"
                + (f" · 树枝/背景抢焦 {n_stolen} 张" if n_stolen else "")
            )
        else:
            self.lbl_af_stats.setText("对焦点命中率：--")

    def _rebuild_list(self, *, preserve_selection: bool = False) -> None:
        sel_path = self._current_path if preserve_selection else ""
        sort_mode = str(self.combo_sort.currentData() or "name")

        items: list[tuple[Path, FocusEvalResult | None]] = []
        for p in self._all_paths:
            res = self._results_by_path.get(str(p))
            if self._active_filter != "all":
                if res is None or res.verdict != self._active_filter:
                    continue
            items.append((p, res))

        if sort_mode == "sharp_desc":
            items.sort(key=lambda t: (t[1].bird_sharpness if t[1] else -1.0), reverse=True)
        elif sort_mode == "sharp_asc":
            items.sort(key=lambda t: (t[1].bird_sharpness if t[1] and t[1].primary_bird else 999.0))
        else:
            items.sort(key=lambda t: t[0].name.lower())

        self.photo_list.blockSignals(True)
        self.photo_list.clear()
        restore_row = -1
        for idx, (p, res) in enumerate(items):
            if res is None:
                txt = f"⋯  {p.name}   (待检测)"
                col = QColor("#7E8E9E")
            else:
                dot = VERDICT_EMOJI.get(res.verdict, "●")
                af_tag = " 🎯" if res.af_status == "hit_mask" else (" ⚡抢焦" if res.focus_stolen else "")
                sc_str = f"{res.bird_sharpness:4.1f}" if res.primary_bird else "  -- "
                txt = f"{dot} {p.name}   [{sc_str}] {res.verdict_label}{af_tag}"
                col = QColor(VERDICT_COLORS.get(res.verdict, "#CBD5E1"))
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, str(p))
            it.setForeground(col)
            self.photo_list.addItem(it)
            if str(p) == sel_path:
                restore_row = idx
        if restore_row >= 0:
            self.photo_list.setCurrentRow(restore_row)
        self.photo_list.blockSignals(False)

    def _on_list_selection_changed(self, cur: QListWidgetItem | None, _prev) -> None:
        if cur is None:
            return
        path_str = cur.data(Qt.ItemDataRole.UserRole)
        if path_str:
            self._show_photo(Path(path_str))

    def _sync_overlay_flags(self) -> None:
        self.canvas.set_overlays(
            mask=self.chk_mask.isChecked(),
            bbox=self.chk_bbox.isChecked(),
            af=self.chk_af.isChecked(),
            peak=self.chk_peak.isChecked(),
        )

    def _on_loupe_mode_changed(self, btn_id: int) -> None:
        self._loupe_mode = "bird" if btn_id == 0 else "af"
        res = self._results_by_path.get(self._current_path)
        self._refresh_loupe(res)

    def _show_photo(self, path: Path) -> None:
        res = self._results_by_path.get(str(path))
        if str(path) != self._current_path or self._current_rgb is None:
            self._current_path = str(path)
            try:
                orient = res.af_info.orientation if (res and res.af_info) else 1
                rmode = str(self.combo_raw_mode.currentData() or "fast")
                rgb, _ = _load_rgb_for_eval(path, raw_mode=rmode, orientation_hint=orient)
                self._current_rgb = rgb
            except Exception:
                self._current_rgb = None
        pm = _rgb_to_qpixmap(self._current_rgb) if self._current_rgb is not None else None
        self.canvas.set_photo(pm, res)
        self._update_inspector(res)
        self._refresh_loupe(res)

    def _refresh_loupe(self, res: FocusEvalResult | None) -> None:
        if self._current_rgb is None or res is None:
            self.loupe.set_crop(None, "1:1 实拍细节放大窗")
            return
        h, w = self._current_rgb.shape[:2]
        cx, cy = w // 2, h // 2
        caption = "1:1 实拍细节"

        if self._loupe_mode == "af" and res.af_info and res.af_info.boxes:
            af_b = res.af_info.boxes[0]
            cx = int(round(af_b.nx * w))
            cy = int(round(af_b.ny * h))
            s_af = f" · 焦点处锐度 {res.af_point_sharpness:.1f}" if res.af_point_sharpness is not None else ""
            caption = f"1:1 相机对焦点处 ({af_b.nx:.2f}, {af_b.ny:.2f}){s_af}"
        elif res.primary_bird is not None:
            b = res.primary_bird
            if b.peak_patch_norm is not None:
                px1, py1, px2, py2 = b.peak_patch_norm
                cx = int(round((px1 + px2) * 0.5 * w))
                cy = int(round((py1 + py2) * 0.5 * h))
                caption = f"1:1 鸟体最锐区域 · 综合锐度 {b.sharpness_score:.1f} ({res.pixel_source})"
            else:
                x1, y1, x2, y2 = b.bbox_norm
                cx = int(round((x1 + x2) * 0.5 * w))
                cy = int(round((y1 + y2) * 0.5 * h))
                caption = f"1:1 鸟体中心 · 综合锐度 {b.sharpness_score:.1f}"

        half_w = max(180, self.loupe.width() // 2)
        half_h = max(120, self.loupe.height() // 2)
        x1 = max(0, min(w - 1, cx - half_w))
        y1 = max(0, min(h - 1, cy - half_h))
        x2 = max(x1 + 1, min(w, x1 + half_w * 2))
        y2 = max(y1 + 1, min(h, y1 + half_h * 2))
        crop = self._current_rgb[y1:y2, x1:x2].copy()
        self.loupe.set_crop(_rgb_to_qpixmap(crop), caption)

    def _update_inspector(self, res: FocusEvalResult | None) -> None:
        if res is None:
            self.lbl_verdict_badge.setText("尚未检测")
            self.lbl_verdict_badge.setStyleSheet("color: #94A3B8;")
            self.lbl_verdict_reason.setText("点击「开始对焦检测」查看双依据评估结果。")
            self.lbl_ev_bird.setText("依据 1 · 鸟体 1:1 锐度：--")
            self.lbl_ev_af.setText("依据 2 · 相机对焦点：--")
            self.lbl_ev_exif.setText("拍摄参数：--")
            return

        col = VERDICT_COLORS.get(res.verdict, "#E6EDF3")
        self.lbl_verdict_badge.setText(f"{VERDICT_EMOJI.get(res.verdict, '')}  {res.verdict_label}   ({res.bird_sharpness:.1f} 分)")
        self.lbl_verdict_badge.setStyleSheet(f"color: {col};")
        self.lbl_verdict_reason.setText(res.reason)

        b = res.primary_bird
        if b is not None:
            mot_note = "（检测到方向运动模糊）" if b.motion_ratio < 0.42 else "（各向均衡）"
            self.lbl_ev_bird.setText(
                f"<b>依据 1 · 鸟体 1:1 锐度：{b.sharpness_score:.1f} / 100</b><br>"
                f"• 边缘陡度 Slope：{b.acutance_score:.1f} ｜ 相干微细节 Mag：{b.energy_score:.1f}<br>"
                f"• 鸟体检测置信度：{b.detect_conf*100:.0f}% ｜ 鸟体像素：{b.crop_px_size[0]}×{b.crop_px_size[1]}<br>"
                f"• 噪底 σ：{b.noise_sigma:.2f} ｜ 方向均衡度：{b.motion_ratio:.2f} {mot_note}"
            )
        else:
            self.lbl_ev_bird.setText("<b>依据 1 · 鸟体检测：</b>未检测到明确鸟主体")

        af_map = {
            "hit_mask": "🎯 精准命中鸟体轮廓内",
            "hit_bbox": "◎ 落在鸟体框边缘（未压中轮廓内部）",
            "stolen": "⚡ 未命中鸟体 · 焦点处明显更锐（抢焦实锤）",
            "missed": "○ 落在鸟体外",
            "no_af": "— 照片无相机对焦点 EXIF",
        }
        af_line = af_map.get(res.af_status, res.af_status)
        if res.af_info:
            extra = (
                f"<br>• 焦点处锐度 S_af：{res.af_point_sharpness:.1f} vs 鸟体：{res.bird_sharpness:.1f}"
                if res.af_point_sharpness is not None
                else ""
            )
            self.lbl_ev_af.setText(
                f"<b>依据 2 · 相机对焦点：</b>{af_line}<br>"
                f"• 来源：{res.af_info.brand} {res.af_info.model} ({res.af_info.source_tag}){extra}"
            )
        else:
            self.lbl_ev_af.setText(f"<b>依据 2 · 相机对焦点：</b>{af_line}")

        ex = res.exif
        parts = []
        if ex.camera_model:
            parts.append(ex.camera_model)
        if ex.focal_length_mm:
            parts.append(f"{ex.focal_length_mm:.0f}mm")
        if ex.aperture:
            parts.append(f"f/{ex.aperture:.1f}")
        if ex.shutter_speed:
            parts.append(f"{ex.shutter_speed}s")
        if ex.iso:
            parts.append(f"ISO {ex.iso}")
        parts.append(f"像素源 {res.pixel_source}")
        parts.append(f"耗时 {res.elapsed_ms:.0f}ms")
        self.lbl_ev_exif.setText("参数：" + " · ".join(parts))

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_batch()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_QSS)
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    win = FocusDemoWindow(initial_target=target)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
