"""Local BirdTrace-FastViT-MA36-10K batch species verification for Clay Bird Models.

Features:
- Self-contained ONNX runner (zero rawpy/cv2 dependency) compatible with
  `warden123/BirdTrace-FastViT-MA36-10K` (`model.onnx` + `classes.json`).
- Transparent RGBA clay models are composited onto a soft studio backdrop before
  384x384 NCHW float32 `[0, 1]` inference so alpha backgrounds never turn harsh black.
- Maps all 10,480 BirdTrace English class labels to Chinese & Scientific names via
  `taxonomy_cn.csv`, `sticker_aliases.json`, and `sci_to_cn.json`.
- Provides `BirdTraceAuditDialog`: non-blocking QThread batch runner, live thumbnail
  table listing every model's Top-1/Top-2/Top-3 predictions, mismatch filtering
  (Top-1 / Top-3 / Top-5 criteria), CSV export (all or mismatches only), clipboard copy
  of mismatched species, and 1-click "load mismatches onto wooden shelf" preview.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from PIL import Image, ImageOps
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

BIRDTRACE_MODEL_SUBDIR = "birdtrace_fastvit_ma36"
BIRDTRACE_MODEL_FILE = "model.onnx"
BIRDTRACE_CLASSES_FILE = "classes.json"
BIRDTRACE_INPUT_SIZE = 384

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_FILE_PREFIX_RE = re.compile(r"^\s*\d+[\s_\-\.]+")

# Recent AviList / IOC genus-split Chinese names
EXTRA_SCI_TO_CN: Dict[str, str] = {
    "anas_carolinensis": "美洲绿翅鸭",
    "anthus_japonicus": "西伯利亚鹨",
    "cinnyris_ornatus": "黑胸花蜜鸟",
    "ketupa_blakistoni": "毛腿渔鸮",
    "psilopogon_cyanotis": "蓝耳拟啄木鸟",
    "suthora_brunnea": "褐翅鸦雀",
    "suthora_conspicillata": "白眶鸦雀",
}


def _has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


def _norm_en_key(text: str) -> str:
    s = (text or "").strip().lower().replace("grey", "gray")
    return _NON_ALNUM_RE.sub("", s)


def _norm_sci(text: str) -> str:
    return re.sub(r"[\s\-]+", "_", (text or "").strip().lower())


def _norm_cn(text: str) -> str:
    return re.sub(r"[\s_\-\.\(\)（）【】\[\]'\"]+", "", (text or "").strip()).lower()


def _resolve_resource_candidates(filename: str) -> List[Path]:
    cands: List[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        mp = Path(getattr(sys, "_MEIPASS"))
        cands.extend([mp / "clay_shelf_assets" / filename, mp / "data" / filename])
    here = Path(__file__).resolve().parent
    cands.extend(
        [
            here / "clay_shelf_assets" / filename,
            here.parent / "data" / filename,
            here.parent.parent / "clay-bird-shelf-web" / "data" / filename,
        ]
    )
    return cands


def _find_first_file(filename: str) -> Optional[Path]:
    for p in _resolve_resource_candidates(filename):
        if p.is_file():
            return p
    return None


def auto_find_birdtrace_dir(saved_dir: str = "") -> Optional[Path]:
    """Locate locally installed `birdtrace_fastvit_ma36` (`model.onnx` + `classes.json`)."""
    candidates: List[Path] = []
    if saved_dir:
        p = Path(saved_dir)
        candidates.extend([p, p / BIRDTRACE_MODEL_SUBDIR])

    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    repo_root = Path(__file__).resolve().parent.parent

    search_roots = [
        exe_dir,
        exe_dir.parent,
        exe_dir.parent / "BirdGalleryStudio",
        repo_root,
        repo_root / "dist" / "BirdGalleryStudio",
        Path.home() / ".gemini" / "antigravity" / "scratch" / "bird-gallery-engine" / "dist" / "BirdGalleryStudio",
    ]
    for root in search_roots:
        candidates.append(root / ".bird_gallery_cache" / "models" / BIRDTRACE_MODEL_SUBDIR)
        candidates.append(root / "models" / BIRDTRACE_MODEL_SUBDIR)
        candidates.append(root / BIRDTRACE_MODEL_SUBDIR)

    seen: Set[str] = set()
    for d in candidates:
        try:
            key = str(d.resolve())
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        if (d / BIRDTRACE_MODEL_FILE).is_file() and (d / BIRDTRACE_CLASSES_FILE).is_file():
            return d
    return None


@dataclass
class TaxonRecord:
    scientific_name: str
    common_name_cn: str
    common_name_en: str
    in_china: bool


class TaxonomyIndex:
    """Lightweight offline taxonomy index aligning BirdTrace EN classes & model filenames."""

    def __init__(self) -> None:
        self.by_en_norm: Dict[str, TaxonRecord] = {}
        self.by_sci: Dict[str, TaxonRecord] = {}
        self.sci_to_cn: Dict[str, str] = {}
        self.cn_to_sci: Dict[str, Set[str]] = {}
        self._load()

    def _register_pair(self, sci: str, cn: str) -> None:
        ns = _norm_sci(sci)
        if not ns or not cn:
            return
        self.sci_to_cn.setdefault(ns, cn)
        self.cn_to_sci.setdefault(_norm_cn(cn), set()).add(ns)

    def _load(self) -> None:
        # 1. taxonomy_cn.csv (10k+ world birds with CN, EN, scientific_name, in_china)
        csv_path = _find_first_file("taxonomy_cn.csv")
        if csv_path is not None:
            try:
                with open(csv_path, encoding="utf-8-sig", newline="") as f:
                    for row in csv.DictReader(f):
                        sci = (row.get("scientific_name") or "").strip()
                        cn = (row.get("common_name_cn") or "").strip()
                        en = (row.get("common_name_en") or "").strip()
                        in_cn = str(row.get("in_china") or "").strip() in ("1", "true", "True")
                        if not sci:
                            continue
                        rec = TaxonRecord(sci, cn, en, in_cn)
                        ns = _norm_sci(sci)
                        self.by_sci[ns] = rec
                        if cn:
                            self.sci_to_cn[ns] = cn
                            self.cn_to_sci.setdefault(_norm_cn(cn), set()).add(ns)
                        if en:
                            ek = _norm_en_key(en)
                            if ek not in self.by_en_norm or (in_cn and not self.by_en_norm[ek].in_china):
                                self.by_en_norm[ek] = rec
            except Exception:
                pass

        # 2. sticker_aliases.json (Zheng4 / AviList / common synonym bridge)
        alias_path = _find_first_file("sticker_aliases.json")
        if alias_path is not None:
            try:
                raw = json.loads(alias_path.read_text(encoding="utf-8"))
                by_cn = raw.get("by_cn", {}) if isinstance(raw, dict) else {}
                for cn, sci in by_cn.items():
                    if isinstance(cn, str) and isinstance(sci, str) and _has_cjk(cn):
                        self._register_pair(sci, cn.strip())
            except Exception:
                pass

        # 3. sci_to_cn.json + extra AviList splits
        s2c_path = _find_first_file("sci_to_cn.json")
        if s2c_path is not None:
            try:
                raw = json.loads(s2c_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for sci, cn in raw.items():
                        if isinstance(sci, str) and isinstance(cn, str):
                            self._register_pair(sci, cn.strip())
            except Exception:
                pass

        for sci, cn in EXTRA_SCI_TO_CN.items():
            self._register_pair(sci, cn)

    def resolve_expected(self, name_or_stem: str) -> Tuple[str, str]:
        """Return (expected_cn, expected_sci_norm) for a model filename stem or Chinese name."""
        stem = _FILE_PREFIX_RE.sub("", (name_or_stem or "").strip()).strip()
        if not stem:
            return "", ""
        if _has_cjk(stem):
            scis = self.cn_to_sci.get(_norm_cn(stem), set())
            sci_norm = next(iter(scis)) if scis else ""
            return stem, sci_norm
        ns = _norm_sci(stem)
        cn = self.sci_to_cn.get(ns, "")
        if not cn and ns in self.by_sci:
            cn = self.by_sci[ns].common_name_cn
        return cn or stem, ns

    def matches(self, expected_cn: str, expected_sci_norm: str, pred_cn: str, pred_sci: str) -> bool:
        """Check whether a BirdTrace prediction matches the expected bird species."""
        p_sci = _norm_sci(pred_sci)
        if expected_sci_norm and p_sci and expected_sci_norm == p_sci:
            return True

        e_cn = _norm_cn(expected_cn)
        p_cn = _norm_cn(pred_cn)
        if e_cn and p_cn and e_cn == p_cn:
            return True

        # Cross-check via synonym sets (handles Zheng4 vs AviList scientific/Chinese splits)
        exp_scis: Set[str] = set()
        if expected_sci_norm:
            exp_scis.add(expected_sci_norm)
        if e_cn and e_cn in self.cn_to_sci:
            exp_scis.update(self.cn_to_sci[e_cn])

        pred_scis: Set[str] = set()
        if p_sci:
            pred_scis.add(p_sci)
        if p_cn and p_cn in self.cn_to_sci:
            pred_scis.update(self.cn_to_sci[p_cn])

        if exp_scis and pred_scis and (exp_scis & pred_scis):
            return True
        return False


@dataclass
class AuditPrediction:
    rank: int
    cn_name: str
    sci_name: str
    en_name: str
    confidence: float


@dataclass
class AuditRowResult:
    file_path: str
    file_name: str
    expected_cn: str
    expected_sci: str
    predictions: List[AuditPrediction]
    matched_rank: int  # 1..5 if matched in Top-K, else 0
    elapsed_ms: float
    error: str = ""

    @property
    def top1(self) -> Optional[AuditPrediction]:
        return self.predictions[0] if self.predictions else None

    def is_match_under(self, max_rank: int) -> bool:
        return 1 <= self.matched_rank <= max_rank


class LocalBirdTraceEngine:
    """Fast local ONNX BirdTrace classifier tuned for transparent clay bird PNG/WebP models."""

    def __init__(self, model_dir: Path, taxonomy: TaxonomyIndex) -> None:
        self.model_dir = Path(model_dir).resolve()
        self.model_path = self.model_dir / BIRDTRACE_MODEL_FILE
        self.classes_path = self.model_dir / BIRDTRACE_CLASSES_FILE
        self.taxonomy = taxonomy

        self._session = None
        self._input_name = "image"
        self._provider = "CPUExecutionProvider"
        self._class_names: List[str] = []
        self._class_taxa: List[Optional[TaxonRecord]] = []
        self._china_mask: Optional[np.ndarray] = None

    def ensure_loaded(self) -> None:
        if self._session is not None:
            return
        if not self.model_path.is_file() or not self.classes_path.is_file():
            raise FileNotFoundError(f"未在目录中找到 model.onnx 与 classes.json：{self.model_dir}")

        raw_classes = json.loads(self.classes_path.read_text(encoding="utf-8"))
        ordered = sorted(raw_classes, key=lambda item: int(item.get("index", 0)))

        names: List[str] = []
        taxa: List[Optional[TaxonRecord]] = []
        china_flags = np.zeros(len(ordered), dtype=np.bool_)

        for idx, item in enumerate(ordered):
            raw_name = str(item.get("species_name") or "").strip()
            clean_en = raw_name.replace("_", " ").strip()
            names.append(clean_en)

            nk = _norm_en_key(clean_en)
            rec = self.taxonomy.by_en_norm.get(nk)
            if rec is None and nk.startswith("eurasian"):
                rec = self.taxonomy.by_en_norm.get(nk[len("eurasian") :])
            if rec is None and nk.startswith("common"):
                rec = self.taxonomy.by_en_norm.get(nk[len("common") :])
            taxa.append(rec)
            if rec is not None and rec.in_china:
                china_flags[idx] = True

        self._class_names = names
        self._class_taxa = taxa
        self._china_mask = china_flags

        import onnxruntime as ort

        avail = set(ort.get_available_providers())
        providers = [
            p
            for p in ("DmlExecutionProvider", "CUDAExecutionProvider", "CoreMLExecutionProvider", "CPUExecutionProvider")
            if p in avail
        ] or ["CPUExecutionProvider"]

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(6, os.cpu_count() or 4))
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self._session = ort.InferenceSession(str(self.model_path), sess_options=opts, providers=providers)
        self._input_name = self._session.get_inputs()[0].name
        active = self._session.get_providers()
        self._provider = active[0] if active else "CPUExecutionProvider"

    @staticmethod
    def _prepare_clay_tensor(path: str) -> np.ndarray:
        """Composite transparent clay RGBA onto a neutral warm-light studio backdrop -> 384x384 NCHW."""
        with Image.open(path) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGBA")
            # Warm neutral parchment backdrop matching the shelf plaster wall (prevents harsh black alpha!)
            bg = Image.new("RGBA", im.size, (236, 232, 224, 255))
            bg.alpha_composite(im)
            rgb = bg.convert("RGB")

        cw, ch = rgb.size
        if cw != ch:
            rgb = ImageOps.pad(
                rgb,
                (BIRDTRACE_INPUT_SIZE, BIRDTRACE_INPUT_SIZE),
                method=Image.Resampling.BICUBIC,
                color=(236, 232, 224),
            )
        elif cw != BIRDTRACE_INPUT_SIZE:
            rgb = rgb.resize((BIRDTRACE_INPUT_SIZE, BIRDTRACE_INPUT_SIZE), Image.Resampling.BICUBIC)

        arr = np.asarray(rgb, dtype=np.float32) * (1.0 / 255.0)
        return np.ascontiguousarray(np.transpose(arr, (2, 0, 1))[None, :, :, :], dtype=np.float32)

    def predict_file(
        self,
        path: str,
        *,
        top_k: int = 5,
        prefer_china: bool = True,
    ) -> Tuple[List[AuditPrediction], float]:
        self.ensure_loaded()
        assert self._session is not None
        t0 = time.perf_counter()

        tensor = self._prepare_clay_tensor(path)
        logits = np.asarray(self._session.run(None, {self._input_name: tensor})[0], dtype=np.float32).reshape(-1)

        adj = logits.copy()
        if prefer_china and self._china_mask is not None and len(self._china_mask) == len(adj):
            adj[self._china_mask] += 1.8

        adj -= float(np.max(adj))
        exp_v = np.exp(adj)
        probs = exp_v / float(np.sum(exp_v))

        k = max(1, min(int(top_k), len(probs)))
        top_idx = np.argpartition(probs, -k)[-k:]
        top_idx = top_idx[np.argsort(probs[top_idx])[::-1]]

        preds: List[AuditPrediction] = []
        for rank_i, cls_np in enumerate(top_idx, start=1):
            cls_i = int(cls_np)
            en = self._class_names[cls_i] if cls_i < len(self._class_names) else f"Class #{cls_i}"
            rec = self._class_taxa[cls_i] if cls_i < len(self._class_taxa) else None
            cn = rec.common_name_cn if (rec and rec.common_name_cn) else en
            sci = rec.scientific_name if rec else ""
            preds.append(
                AuditPrediction(
                    rank=rank_i,
                    cn_name=cn,
                    sci_name=sci,
                    en_name=en,
                    confidence=float(probs[cls_i]),
                )
            )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return preds, elapsed_ms


class _AuditWorkerThread(QThread):
    """Background batch inference thread that streams per-image AuditRowResult safely to UI."""

    model_loaded = Signal(str, int)        # (provider, class_count)
    row_completed = Signal(int, int, object)  # (done_idx, total, AuditRowResult)
    failed = Signal(str)
    finished_all = Signal(bool)            # (was_cancelled)

    def __init__(
        self,
        model_dir: Path,
        taxonomy: TaxonomyIndex,
        targets: Sequence[Tuple[str, str]],  # [(file_path, display_name)]
        prefer_china: bool = True,
    ) -> None:
        super().__init__()
        self._model_dir = model_dir
        self._taxonomy = taxonomy
        self._targets = list(targets)
        self._prefer_china = prefer_china
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            engine = LocalBirdTraceEngine(self._model_dir, self._taxonomy)
            engine.ensure_loaded()
            self.model_loaded.emit(engine._provider, len(engine._class_names))
        except Exception as exc:
            self.failed.emit(f"加载 BirdTrace 模型失败：{exc}")
            return

        total = len(self._targets)
        for idx, (fpath, display_name) in enumerate(self._targets, start=1):
            if self._cancelled:
                self.finished_all.emit(True)
                return

            p = Path(fpath)
            exp_cn, exp_sci = self._taxonomy.resolve_expected(display_name or p.stem)
            if not exp_sci and p.stem != display_name:
                _, stem_sci = self._taxonomy.resolve_expected(p.stem)
                if stem_sci:
                    exp_sci = stem_sci

            try:
                preds, ms = engine.predict_file(fpath, top_k=5, prefer_china=self._prefer_china)
                matched_rank = 0
                for pr in preds:
                    if self._taxonomy.matches(exp_cn, exp_sci, pr.cn_name, pr.sci_name):
                        matched_rank = pr.rank
                        break
                res = AuditRowResult(
                    file_path=fpath,
                    file_name=p.name,
                    expected_cn=exp_cn,
                    expected_sci=exp_sci.replace("_", " ").capitalize() if exp_sci else "",
                    predictions=preds,
                    matched_rank=matched_rank,
                    elapsed_ms=ms,
                )
            except Exception as exc:
                res = AuditRowResult(
                    file_path=fpath,
                    file_name=p.name,
                    expected_cn=exp_cn,
                    expected_sci=exp_sci,
                    predictions=[],
                    matched_rank=0,
                    elapsed_ms=0.0,
                    error=str(exc),
                )
            self.row_completed.emit(idx, total, res)

        self.finished_all.emit(False)


def _make_tiny_thumb_icon(path: str, size: int = 44) -> QIcon:
    try:
        with Image.open(path) as raw:
            im = raw.convert("RGBA")
            im.thumbnail((size, size), Image.Resampling.BILINEAR)
            bg = Image.new("RGBA", (size, size), (244, 240, 232, 255))
            ox = (size - im.width) // 2
            oy = (size - im.height) // 2
            bg.alpha_composite(im, (ox, oy))
            data = bg.tobytes("raw", "RGBA")
            qimg = QImage(data, size, size, size * 4, QImage.Format.Format_RGBA8888).copy()
            return QIcon(QPixmap.fromImage(qimg))
    except Exception:
        return QIcon()


class BirdTraceAuditDialog(QDialog):
    """Interactive BirdTrace batch detection & mismatch audit studio."""

    model_dir_changed = Signal(str)
    preview_mismatches_requested = Signal(list)  # list of (file_path, expected_cn, top1_note)

    def __init__(
        self,
        targets: Sequence[Tuple[str, str]],
        taxonomy: TaxonomyIndex,
        initial_model_dir: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._targets = list(targets)
        self._taxonomy = taxonomy
        self._model_dir: Optional[Path] = initial_model_dir
        self._worker: Optional[_AuditWorkerThread] = None
        self._results: List[AuditRowResult] = []
        self._start_ts: float = 0.0
        self._thumb_cache: Dict[str, QIcon] = {}

        self.setWindowTitle(f"BirdTrace 粘土模型鸟种核验（待检 {len(self._targets)} 张）")
        self.resize(1120, 740)
        self.setStyleSheet(
            """
            QDialog { background-color: #FAF7F2; color: #2A221A; }
            QFrame#Bar {
                background-color: #F4EFE6;
                border: 1px solid #E1D6C6;
                border-radius: 10px;
            }
            QLabel { font-size: 12px; color: #3D3227; }
            QLabel#StatPill {
                background-color: #FFFFFF;
                border: 1px solid #DCD0BE;
                border-radius: 10px;
                padding: 4px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 12px;
                color: #2A221A;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 7px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
                color: #3A2F24;
            }
            QPushButton:hover:enabled { background-color: #F2EBE0; }
            QPushButton:disabled { color: #A89C8E; background-color: #F6F2EC; }
            QPushButton#StartBtn { background-color: #2E5F4D; color: #FFFFFF; border: none; }
            QPushButton#StartBtn:hover:enabled { background-color: #244D3E; }
            QPushButton#StopBtn { background-color: #C74A3B; color: #FFFFFF; border: none; }
            QPushButton#StopBtn:hover:enabled { background-color: #A83A2D; }
            QPushButton#AccentBtn { background-color: #2E4D6B; color: #FFFFFF; border: none; }
            QPushButton#AccentBtn:hover:enabled { background-color: #233D56; }
            QTableWidget {
                background-color: #FFFFFF;
                border: 1px solid #DDD2C2;
                border-radius: 8px;
                gridline-color: #EFE9DF;
                font-size: 12px;
                selection-background-color: #E4F2EC;
                selection-color: #1D3E32;
            }
            QHeaderView::section {
                background-color: #F3EDE3;
                color: #46392C;
                font-weight: 700;
                border: none;
                border-bottom: 1px solid #DDD2C2;
                padding: 6px 8px;
            }
            QProgressBar {
                border: 1px solid #D5C8B7;
                border-radius: 6px;
                background-color: #FFFFFF;
                text-align: center;
                height: 18px;
                font-size: 11px;
                color: #2E261E;
            }
            QProgressBar::chunk {
                background-color: #2E5F4D;
                border-radius: 5px;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # 1. Model directory + controls bar
        bar = QFrame()
        bar.setObjectName("Bar")
        bv = QVBoxLayout(bar)
        bv.setContentsMargins(12, 10, 12, 10)
        bv.setSpacing(8)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self._model_lbl = QLabel()
        self._model_lbl.setWordWrap(True)
        self._btn_pick_model = QPushButton("选择 BirdTrace 模型目录")
        self._btn_pick_model.clicked.connect(self._pick_model_dir)

        self._region_combo = QComboBox()
        self._region_combo.addItem("区域加权：中国鸟种优先（推荐）", True)
        self._region_combo.addItem("区域加权：全球 10,480 种（无加权）", False)

        self._btn_start = QPushButton(f"开始批量检测（共 {len(self._targets)} 张）")
        self._btn_start.setObjectName("StartBtn")
        self._btn_start.clicked.connect(self._start_audit)

        self._btn_stop = QPushButton("停止检测")
        self._btn_stop.setObjectName("StopBtn")
        self._btn_stop.setEnabled(False)
        self._btn_stop.clicked.connect(self._stop_audit)

        r1.addWidget(self._model_lbl, 1)
        r1.addWidget(self._btn_pick_model)
        r1.addWidget(self._region_combo)
        r1.addWidget(self._btn_start)
        r1.addWidget(self._btn_stop)
        bv.addLayout(r1)

        # Row 2: Progress + Match Criterion + View Filter
        r2 = QHBoxLayout()
        r2.setSpacing(10)

        r2.addWidget(QLabel("符合判定标准："))
        self._criterion_combo = QComboBox()
        self._criterion_combo.addItem("严格：仅 Top-1 吻合算符合", 1)
        self._criterion_combo.addItem("标准：Top-3 内命中算符合（推荐）", 3)
        self._criterion_combo.addItem("宽松：Top-5 内命中算符合", 5)
        self._criterion_combo.setCurrentIndex(0)  # Strict Top-1 by default so every discrepancy is visible immediately
        self._criterion_combo.currentIndexChanged.connect(self._rebuild_table)
        r2.addWidget(self._criterion_combo)

        r2.addWidget(QLabel("列表筛选："))
        self._filter_combo = QComboBox()
        self._filter_combo.addItem("全部结果", "all")
        self._filter_combo.addItem("仅看与原鸟种不符", "mismatch")
        self._filter_combo.addItem("仅看吻合", "match")
        self._filter_combo.currentIndexChanged.connect(self._rebuild_table)
        r2.addWidget(self._filter_combo)

        self._stat_pill = QLabel("尚未开始检测")
        self._stat_pill.setObjectName("StatPill")
        r2.addWidget(self._stat_pill)
        r2.addStretch(1)
        bv.addLayout(r2)

        self._progress = QProgressBar()
        self._progress.setRange(0, max(1, len(self._targets)))
        self._progress.setValue(0)
        self._progress.setFormat("就绪 · 点击「开始批量检测」运行离线 BirdTrace 识别")
        bv.addWidget(self._progress)

        root.addWidget(bar)

        # 2. Results Table
        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels(
            ["预览", "模型原鸟种 / 文件名", "校验状态", "BirdTrace Top-1 识别结果", "Top-2 / Top-3 候选", "原鸟种排名"]
        )
        self._table.setIconSize(QSize(44, 44))
        self._table.verticalHeader().setDefaultSectionSize(50)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(False)

        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(0, 56)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self._table.setColumnWidth(1, 220)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(2, 118)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self._table.setColumnWidth(3, 250)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(5, 96)

        root.addWidget(self._table, 1)

        # 3. Bottom Action / Export Bar
        foot = QHBoxLayout()
        foot.setSpacing(8)

        self._btn_export_mismatch = QPushButton("导出不符结果 (CSV)")
        self._btn_export_mismatch.setObjectName("AccentBtn")
        self._btn_export_mismatch.setEnabled(False)
        self._btn_export_mismatch.clicked.connect(lambda: self._export_csv(only_mismatch=True))

        self._btn_export_all = QPushButton("导出全部结果 (CSV)")
        self._btn_export_all.setEnabled(False)
        self._btn_export_all.clicked.connect(lambda: self._export_csv(only_mismatch=False))

        self._btn_copy_mismatch = QPushButton("复制不符鸟种名单")
        self._btn_copy_mismatch.setEnabled(False)
        self._btn_copy_mismatch.clicked.connect(self._copy_mismatches)

        self._btn_preview_shelf = QPushButton("把不符模型摆上木架预览")
        self._btn_preview_shelf.setEnabled(False)
        self._btn_preview_shelf.clicked.connect(self._send_mismatches_to_shelf)

        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)

        foot.addWidget(self._btn_export_mismatch)
        foot.addWidget(self._btn_export_all)
        foot.addWidget(self._btn_copy_mismatch)
        foot.addWidget(self._btn_preview_shelf)
        foot.addStretch(1)
        foot.addWidget(btn_close)
        root.addLayout(foot)

        self._refresh_model_label()

    def _criterion_rank(self) -> int:
        return int(self._criterion_combo.currentData())

    def _refresh_model_label(self) -> None:
        if self._model_dir and (self._model_dir / BIRDTRACE_MODEL_FILE).is_file():
            self._model_lbl.setText(f"BirdTrace 模型就绪：<b>{self._model_dir}</b>")
            self._btn_start.setEnabled(len(self._targets) > 0 and self._worker is None)
        else:
            self._model_lbl.setText(
                "<span style='color:#B04832;'>未检测到本地 BirdTrace 模型</span>（请点击右侧选择含 model.onnx 与 classes.json 的目录）"
            )
            self._btn_start.setEnabled(False)

    def _pick_model_dir(self) -> None:
        start = str(self._model_dir) if self._model_dir else str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "选择 BirdTrace 模型目录（需包含 model.onnx 和 classes.json）", start)
        if not d:
            return
        p = Path(d)
        if not ((p / BIRDTRACE_MODEL_FILE).is_file() and (p / BIRDTRACE_CLASSES_FILE).is_file()):
            QMessageBox.warning(self, "模型文件缺失", f"目录中未找到 {BIRDTRACE_MODEL_FILE} 和 {BIRDTRACE_CLASSES_FILE}。")
            return
        self._model_dir = p
        self.model_dir_changed.emit(str(p))
        self._refresh_model_label()

    def _start_audit(self) -> None:
        if not self._model_dir or not self._targets:
            return
        self._results.clear()
        self._table.setRowCount(0)
        self._start_ts = time.perf_counter()
        self._progress.setRange(0, len(self._targets))
        self._progress.setValue(0)
        self._progress.setFormat("正在加载 BirdTrace-FastViT-MA36-10K ONNX 模型…")

        self._btn_start.setEnabled(False)
        self._btn_pick_model.setEnabled(False)
        self._region_combo.setEnabled(False)
        self._btn_stop.setEnabled(True)
        self._update_export_buttons()

        prefer_cn = bool(self._region_combo.currentData())
        self._worker = _AuditWorkerThread(self._model_dir, self._taxonomy, self._targets, prefer_china=prefer_cn)
        worker_ref = self._worker
        worker_ref.model_loaded.connect(self._on_model_loaded)
        worker_ref.row_completed.connect(self._on_row_completed)
        worker_ref.failed.connect(self._on_worker_failed)
        worker_ref.finished_all.connect(self._on_worker_finished)
        worker_ref.finished.connect(lambda w=worker_ref: self._on_thread_exited(w))
        worker_ref.start()

    def _stop_audit(self) -> None:
        if self._worker is not None:
            self._btn_stop.setEnabled(False)
            self._progress.setFormat("正在停止，等待当前张推理完成…")
            self._worker.cancel()

    def _on_model_loaded(self, provider: str, cls_count: int) -> None:
        self._start_ts = time.perf_counter()
        self._progress.setFormat(f"模型已加载（{provider} · {cls_count} 鸟种），开始检测 0/{len(self._targets)}…")

    def _on_row_completed(self, done: int, total: int, res: AuditRowResult) -> None:
        self._results.append(res)
        self._progress.setValue(done)

        elapsed = max(0.01, time.perf_counter() - self._start_ts)
        avg_s = elapsed / done
        rem_s = int(round(avg_s * (total - done)))
        rem_str = f"{rem_s // 60}分{rem_s % 60:02d}秒" if rem_s >= 60 else f"{rem_s}秒"
        self._progress.setFormat(f"正在检测 {done}/{total}（{avg_s * 1000:.0f} ms/张 · 预计剩余 {rem_str}）")

        if self._passes_filter(res):
            self._append_table_row(res)
        self._update_stats()
        self._update_export_buttons()

    def _on_thread_exited(self, worker: _AuditWorkerThread) -> None:
        if self._worker is worker:
            self._worker = None
        worker.deleteLater()
        self._refresh_model_label()

    def _on_worker_failed(self, msg: str) -> None:
        self._btn_stop.setEnabled(False)
        self._btn_pick_model.setEnabled(True)
        self._region_combo.setEnabled(True)
        self._progress.setFormat("加载失败")
        QMessageBox.critical(self, "BirdTrace 检测失败", msg)

    def _on_worker_finished(self, cancelled: bool) -> None:
        self._btn_stop.setEnabled(False)
        self._btn_pick_model.setEnabled(True)
        self._region_combo.setEnabled(True)
        self._btn_start.setEnabled(len(self._targets) > 0)
        self._update_stats()
        self._update_export_buttons()

        total_done = len(self._results)
        mismatch_n = sum(1 for r in self._results if not r.is_match_under(self._criterion_rank()))
        tag = "已手动停止" if cancelled else "全部检测完成"
        self._progress.setFormat(f"{tag} · 共检测 {total_done} 张 · 不符 {mismatch_n} 张")

    def _passes_filter(self, res: AuditRowResult) -> bool:
        mode = str(self._filter_combo.currentData())
        matched = res.is_match_under(self._criterion_rank())
        if mode == "mismatch":
            return not matched
        if mode == "match":
            return matched
        return True

    def _append_table_row(self, res: AuditRowResult) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)

        icon = self._thumb_cache.get(res.file_path)
        if icon is None:
            icon = _make_tiny_thumb_icon(res.file_path, size=44)
            self._thumb_cache[res.file_path] = icon

        it_thumb = QTableWidgetItem()
        it_thumb.setIcon(icon)
        it_thumb.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        exp_label = res.expected_cn
        if res.expected_sci and res.expected_sci.lower() != res.expected_cn.lower():
            exp_label = f"{res.expected_cn}\n{res.file_name}"
        it_exp = QTableWidgetItem(exp_label)

        max_r = self._criterion_rank()
        if res.error:
            status_text = "读取失败"
            row_bg = QColor("#FFF2F0")
            st_fg = QColor("#B43A2C")
        elif res.matched_rank == 1:
            status_text = "✓ Top-1 吻合"
            row_bg = QColor("#F4FBF7")
            st_fg = QColor("#1F6E51")
        elif 1 < res.matched_rank <= max_r:
            status_text = f"≈ Top-{res.matched_rank} 命中"
            row_bg = QColor("#FFFBF0")
            st_fg = QColor("#9C6B1E")
        else:
            status_text = "✕ 与原鸟种不符"
            row_bg = QColor("#FFF1EE")
            st_fg = QColor("#BC3B2C")

        it_status = QTableWidgetItem(status_text)
        it_status.setForeground(QBrush(st_fg))
        it_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        if res.error:
            top1_text = res.error
            other_text = "—"
            rank_text = "异常"
        else:
            t1 = res.top1
            top1_text = f"{t1.cn_name} ({t1.confidence * 100:.1f}%)" if t1 else "—"
            if t1 and t1.sci_name:
                top1_text += f"\n{t1.sci_name}"
            others = res.predictions[1:3]
            other_text = "  |  ".join(f"#{p.rank} {p.cn_name} {p.confidence * 100:.1f}%" for p in others) or "—"
            rank_text = f"第 {res.matched_rank} 名" if res.matched_rank > 0 else "未进 Top-5"

        it_top1 = QTableWidgetItem(top1_text)
        it_other = QTableWidgetItem(other_text)
        it_rank = QTableWidgetItem(rank_text)
        it_rank.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        for col_i, item in enumerate((it_thumb, it_exp, it_status, it_top1, it_other, it_rank)):
            item.setBackground(QBrush(row_bg))
            self._table.setItem(row, col_i, item)

    def _rebuild_table(self) -> None:
        self._table.setRowCount(0)
        for res in self._results:
            if self._passes_filter(res):
                self._append_table_row(res)
        self._update_stats()
        self._update_export_buttons()

    def _update_stats(self) -> None:
        total = len(self._results)
        if total == 0:
            self._stat_pill.setText("尚未开始检测")
            return
        max_r = self._criterion_rank()
        match_n = sum(1 for r in self._results if r.is_match_under(max_r))
        mismatch_n = total - match_n
        rate = (match_n / total) * 100.0
        self._stat_pill.setText(f"已检 {total} 张 · 吻合 {match_n} ({rate:.1f}%) · 不符 {mismatch_n} 张")

    def _update_export_buttons(self) -> None:
        has_any = len(self._results) > 0
        has_mis = any(not r.is_match_under(self._criterion_rank()) for r in self._results)
        self._btn_export_all.setEnabled(has_any)
        self._btn_export_mismatch.setEnabled(has_mis)
        self._btn_copy_mismatch.setEnabled(has_mis)
        self._btn_preview_shelf.setEnabled(has_mis)

    def _export_csv(self, *, only_mismatch: bool) -> None:
        max_r = self._criterion_rank()
        rows = [r for r in self._results if (not only_mismatch or not r.is_match_under(max_r))]
        if not rows:
            QMessageBox.information(self, "无数据可导出", "当前没有符合导出条件的检测记录。")
            return

        tag = "不符清单" if only_mismatch else "全部检测结果"
        default_name = f"BirdTrace_{tag}_{len(rows)}张.csv"
        save_path, _ = QFileDialog.getSaveFileName(self, f"导出 BirdTrace {tag}", default_name, "CSV 表格 (*.csv)")
        if not save_path:
            return

        with open(save_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "文件名",
                    "预期中文名",
                    "预期学名",
                    "校验状态",
                    "预期鸟种排名",
                    "Top-1 识别结果",
                    "Top-1 学名",
                    "Top-1 置信度(%)",
                    "Top-2 候选",
                    "Top-3 候选",
                    "文件路径",
                ]
            )
            for r in rows:
                t1 = r.predictions[0] if len(r.predictions) > 0 else None
                t2 = r.predictions[1] if len(r.predictions) > 1 else None
                t3 = r.predictions[2] if len(r.predictions) > 2 else None
                status = (
                    "读取失败"
                    if r.error
                    else ("吻合" if r.is_match_under(max_r) else "与原鸟种不符")
                )
                writer.writerow(
                    [
                        r.file_name,
                        r.expected_cn,
                        r.expected_sci,
                        status,
                        f"#{r.matched_rank}" if r.matched_rank > 0 else "未进Top-5",
                        t1.cn_name if t1 else r.error,
                        t1.sci_name if t1 else "",
                        f"{t1.confidence * 100:.1f}" if t1 else "",
                        f"{t2.cn_name} ({t2.confidence * 100:.1f}%)" if t2 else "",
                        f"{t3.cn_name} ({t3.confidence * 100:.1f}%)" if t3 else "",
                        r.file_path,
                    ]
                )

        QMessageBox.information(self, "导出成功", f"已保存 {len(rows)} 条记录至：\n{save_path}")

    def _copy_mismatches(self) -> None:
        max_r = self._criterion_rank()
        mismatches = [r for r in self._results if not r.is_match_under(max_r)]
        if not mismatches:
            return
        lines = []
        for r in mismatches:
            t1 = r.top1
            t1_str = f"{t1.cn_name}({t1.confidence * 100:.1f}%)" if t1 else (r.error or "无结果")
            lines.append(f"{r.expected_cn}\t{r.file_name}\tBirdTrace识别:{t1_str}")
        QApplication.clipboard().setText("\n".join(lines))
        QMessageBox.information(self, "已复制", f"已将 {len(mismatches)} 条不符鸟种及识别结果复制到剪贴板。")

    def _send_mismatches_to_shelf(self) -> None:
        max_r = self._criterion_rank()
        payload = []
        for r in self._results:
            if not r.is_match_under(max_r):
                t1 = r.top1
                note = f"AI识别:{t1.cn_name}({t1.confidence * 100:.0f}%)" if t1 else "AI识别失败"
                payload.append((r.file_path, r.expected_cn, note))
        if not payload:
            return
        self.preview_mismatches_requested.emit(payload)
        self.accept()

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(2500)
        super().closeEvent(event)
